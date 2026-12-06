"""Build and label the card dataset.

  labeler.py extract [--skip RUN ...]   crop settled cards from runs/ into dataset/
  labeler.py serve [--port 8765]        label them at http://localhost:8765

A card that stays put across frames is one track and is labelled once.
"""

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import cv2
import numpy as np

from dsbot.vision.cards import find_cards, straighten

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "runs"
DATASET = ROOT / "dataset"
CROPS = DATASET / "crops"
INDEX = DATASET / "index.json"
LABELS = DATASET / "labels.jsonl"

MAX_CENTER_MOVE = 4.0
MAX_CROP_DIFF = 10.0
GRID_SIZE = 40
# Below this distance a suggestion goes to the bulk review grid. A person still confirms it.
CONFIDENT = 0.002


def extract(skip: set[str]) -> int:
    CROPS.mkdir(parents=True, exist_ok=True)
    index = []
    for run in sorted(p for p in RUNS_DIR.iterdir() if p.name[0].isdigit() and p.is_dir()):
        if run.name in skip:
            print(f"{run.name}: skipped")
            continue
        tracks = []
        active = []
        for frame in sorted(run.glob("*.png")):
            image = cv2.imread(str(frame))
            current = []
            for detection in find_cards(image):
                crop = straighten(image, detection)
                track = next(
                    (
                        t
                        for t in active
                        if np.hypot(
                            t["center"][0] - detection.center[0],
                            t["center"][1] - detection.center[1],
                        )
                        <= MAX_CENTER_MOVE
                        and np.mean(cv2.absdiff(t["crop"], crop)) <= MAX_CROP_DIFF
                    ),
                    None,
                )
                if track is None:
                    track = {"first": frame.name, "count": 0}
                    tracks.append(track)
                track.update(center=detection.center, crop=crop, angle=detection.angle)
                track["count"] += 1
                current.append(track)
            active = current
        # A single-frame track is a card in flight or a mid-change runner.
        settled = [t for t in tracks if t["count"] >= 2]
        for number, track in enumerate(settled):
            item_id = f"{run.name}_{number:05d}"
            cv2.imwrite(str(CROPS / f"{item_id}.png"), track["crop"])
            index.append(
                {
                    "id": item_id,
                    "run": run.name,
                    "first_frame": track["first"],
                    "frames": track["count"],
                    "angle": round(track["angle"], 1),
                }
            )
        print(f"{run.name}: {len(settled)} cards from {len(tracks)} tracks")
    INDEX.write_text(json.dumps(index, indent=0))
    print(f"{len(index)} cards in {DATASET}")
    return 0


def features(crop: np.ndarray) -> np.ndarray:
    # The rank is printed top left and the suit top right, and the suit needs fine
    # detail because spades and clubs look alike.
    rank = cv2.resize(crop[2:44, 2:50], (24, 21), interpolation=cv2.INTER_AREA)
    suit = cv2.resize(crop[2:44, 62:109], (47, 42), interpolation=cv2.INTER_AREA)
    whole = cv2.resize(crop, (16, 24), interpolation=cv2.INTER_AREA)
    return np.concatenate([rank.ravel(), suit.ravel(), whole.ravel()]).astype(np.float32) / 255


class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.ids = [item["id"] for item in json.loads(INDEX.read_text())]
        vectors = [features(cv2.imread(str(CROPS / f"{i}.png"))) for i in self.ids]
        self.vectors = np.stack(vectors)
        self.position = {item_id: n for n, item_id in enumerate(self.ids)}
        self.batches: dict[int, list[dict]] = {}
        self.needs_single: set[str] = set()
        if LABELS.exists():
            for line in LABELS.read_text().splitlines():
                entry = json.loads(line)
                if "undo_batch" in entry:
                    self.batches.pop(entry["undo_batch"], None)
                else:
                    self.batches.setdefault(entry["batch"], []).append(entry)

    def labels(self) -> dict[str, dict]:
        return {e["id"]: e for batch in sorted(self.batches) for e in self.batches[batch]}

    def _write(self, lines: list[dict]) -> None:
        with LABELS.open("a") as f:
            for line in lines:
                f.write(json.dumps(line) + "\n")

    def add(self, items: list[dict], wrong: list[str]) -> None:
        batch = max(self.batches, default=0) + 1
        fields = ("id", "rank", "suit", "kind")
        entries = [{"batch": batch, **{k: item[k] for k in fields}} for item in items]
        for entry in entries:
            self.needs_single.discard(entry["id"])
        self.needs_single.update(wrong)
        if entries:
            self.batches[batch] = entries
            self._write(entries)

    def undo(self) -> None:
        if self.batches:
            batch = max(self.batches)
            del self.batches[batch]
            self._write([{"undo_batch": batch}])

    def next(self) -> dict:
        labels = self.labels()
        todo = [n for n, item_id in enumerate(self.ids) if item_id not in labels]
        status = {"remaining": len(todo), "labeled": len(labels)}
        if not todo:
            return {"mode": "done", **status}
        done_ids = list(labels)
        if not done_ids:
            return {"mode": "single", "id": self.ids[todo[0]], "suggest": None, **status}

        known = self.vectors[[self.position[i] for i in done_ids]]
        chunk = self.vectors[todo]
        # Expanding (a-b)^2 avoids building a pixel-level array for every pair.
        squared = (
            (chunk**2).sum(axis=1, keepdims=True)
            + (known**2).sum(axis=1)
            - 2 * chunk @ known.T
        ) / self.vectors.shape[1]
        nearest = squared.argmin(axis=1)
        distance = squared.min(axis=1)

        def suggestion(n: int) -> dict:
            label = labels[done_ids[int(nearest[n])]]
            return {k: label[k] for k in ("rank", "suit", "kind")}

        flagged = [n for n, t in enumerate(todo) if self.ids[t] in self.needs_single]
        unsure = flagged or [n for n in range(len(todo)) if distance[n] > CONFIDENT]
        if unsure:
            # The most unlike anything labelled so far teaches the suggestions the most.
            pick = max(unsure, key=lambda n: distance[n])
            return {"mode": "single", "id": self.ids[todo[pick]], "suggest": suggestion(pick), **status}

        groups: dict[tuple, list[int]] = {}
        for n in range(len(todo)):
            groups.setdefault(tuple(suggestion(n).values()), []).append(n)
        members = max(groups.values(), key=len)
        members.sort(key=lambda n: distance[n])
        chosen = members[:GRID_SIZE]
        return {
            "mode": "grid",
            "ids": [self.ids[todo[n]] for n in chosen],
            "suggest": suggestion(chosen[0]),
            **status,
        }


PAGE = """<!doctype html><meta charset=utf-8><title>Card Labeler</title>
<style>
body{font:16px system-ui;background:#1d2026;color:#eee;margin:0;padding:16px}
#status{color:#aaa;margin-bottom:12px}
#big{height:516px;display:block;image-rendering:auto;border-radius:8px}
#grid{display:flex;flex-wrap:wrap;gap:6px}
#grid img{width:111px;height:172px;border:3px solid transparent;border-radius:8px;cursor:pointer}
#grid img.wrong{border-color:#f33;opacity:.45}
#label{font-size:40px;font-weight:700;margin:12px 0;min-height:48px}
#keys{color:#aaa;line-height:1.7}
kbd{background:#333;border-radius:4px;padding:1px 6px;color:#fff}
</style>
<div id=status></div><div id=view></div><div id=label></div>
<div id=keys></div>
<script>
const SUIT={s:'\\u2660',h:'\\u2665',d:'\\u2666',c:'\\u2663'};
const RANK={a:'A','1':'A','0':'10',t:'10',j:'J',q:'Q',k:'K'};
for(let i=2;i<10;i++)RANK[i]=String(i);
let cur=null,rank=null,kind='normal';
const $=i=>document.getElementById(i);
const show=l=>l?(l.kind=='reject'?'not a card':l.rank+SUIT[l.suit]+(l.kind=='normal'?'':' '+l.kind)):'';
function draw(){
 const typed=rank?rank+(kind=='normal'?'':' '+kind)+' ...':'';
 $('label').textContent=cur.mode=='single'?(typed||(cur.suggest?'suggested: '+show(cur.suggest):'')+'')
   :(cur.mode=='grid'?'all of these are '+show(cur.suggest)+'?':'');
}
async function next(){
 cur=await (await fetch('/api/next')).json();rank=null;kind='normal';
 $('status').textContent=cur.labeled+' labelled, '+cur.remaining+' to go';
 if(cur.mode=='done'){$('view').textContent='All done.';$('keys').textContent='';draw();return}
 if(cur.mode=='single'){
  $('view').innerHTML='<img id=big src="/crops/'+cur.id+'.png">';
  $('keys').innerHTML='Rank <kbd>A</kbd><kbd>2</kbd>-<kbd>9</kbd><kbd>0</kbd><kbd>J</kbd><kbd>Q</kbd><kbd>K</kbd> then suit <kbd>S</kbd><kbd>H</kbd><kbd>D</kbd><kbd>C</kbd> &middot; runner: <kbd>&uarr;</kbd>/<kbd>&darr;</kbd> before the suit &middot; <kbd>Enter</kbd> accept suggestion &middot; <kbd>X</kbd> not a card &middot; <kbd>Z</kbd> undo';
 }else{
  $('view').innerHTML='<div id=grid>'+cur.ids.map(i=>'<img data-id="'+i+'" src="/crops/'+i+'.png">').join('')+'</div>';
  document.querySelectorAll('#grid img').forEach(m=>m.onclick=()=>m.classList.toggle('wrong'));
  $('keys').innerHTML='Click any card that does not match, then <kbd>Enter</kbd> to accept the rest &middot; <kbd>Z</kbd> undo';
 }
 draw();
}
async function send(items,wrong){
 await fetch('/api/label',{method:'POST',body:JSON.stringify({items,wrong:wrong||[]})});next();
}
function one(l){send([{id:cur.id,...l}])}
document.addEventListener('keydown',async e=>{
 if(!cur||e.ctrlKey||e.metaKey)return;
 const k=e.key.toLowerCase();
 if(k=='z'){await fetch('/api/undo',{method:'POST'});return next()}
 if(cur.mode=='grid'&&k=='enter'){
  const all=[...document.querySelectorAll('#grid img')];
  const wrong=all.filter(m=>m.classList.contains('wrong')).map(m=>m.dataset.id);
  return send(all.filter(m=>!m.classList.contains('wrong')).map(m=>({id:m.dataset.id,...cur.suggest})),wrong);
 }
 if(cur.mode!='single')return;
 if(k=='enter'){if(cur.suggest&&!rank)one(cur.suggest);return}
 if(k=='x')return one({rank:null,suit:null,kind:'reject'});
 if(k=='arrowup'||k=='arrowdown'){e.preventDefault();kind=k=='arrowup'?'runner_up':'runner_down';return draw()}
 if(rank&&SUIT[k])return one({rank,suit:k,kind});
 if(RANK[k]){rank=RANK[k];draw()}
});
next();
</script>"""


def serve(port: int) -> int:
    store = Store()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body: bytes, content_type: str, status: int = 200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, value):
            self._send(json.dumps(value).encode(), "application/json")

        def do_GET(self):
            if self.path == "/":
                self._send(PAGE.encode(), "text/html; charset=utf-8")
            elif self.path == "/api/next":
                with store.lock:
                    self._json(store.next())
            elif self.path.startswith("/crops/"):
                path = CROPS / Path(self.path).name
                if path.exists():
                    self._send(path.read_bytes(), "image/png")
                else:
                    self._send(b"not found", "text/plain", 404)
            else:
                self._send(b"not found", "text/plain", 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            with store.lock:
                if self.path == "/api/label":
                    store.add(body["items"], body["wrong"])
                elif self.path == "/api/undo":
                    store.undo()
            self._json({"ok": True})

    server = HTTPServer(("127.0.0.1", port), Handler)
    print(f"{len(store.ids)} cards loaded. Open http://localhost:{port} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    extract_parser = commands.add_parser("extract")
    extract_parser.add_argument("--skip", nargs="*", default=[], help="run folders to leave out")
    serve_parser = commands.add_parser("serve")
    serve_parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.command == "extract":
        return extract(set(args.skip))
    return serve(args.port)


if __name__ == "__main__":
    sys.exit(main())
