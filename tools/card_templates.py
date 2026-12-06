"""Build card templates from the labelled dataset and measure the reader.

  card_templates.py build   write templates/cards/ from every labelled card
  card_templates.py eval    test each recording with templates from the others
"""

import argparse
import json
import sys
from pathlib import Path

import cv2

from dsbot.vision.reader import CardReader, build_templates

ROOT = Path(__file__).resolve().parent.parent
DATASET = ROOT / "dataset"
OUTPUT = ROOT / "templates" / "cards"


def load(keep=None) -> list[dict]:
    """Return the dataset with later label corrections applied; `keep(run)` picks recordings."""
    batches: dict[int, list[dict]] = {}
    for line in (DATASET / "labels.jsonl").read_text().splitlines():
        entry = json.loads(line)
        if "undo_batch" in entry:
            batches.pop(entry["undo_batch"], None)
        else:
            batches.setdefault(entry["batch"], []).append(entry)
    labels = {e["id"]: e for b in sorted(batches) for e in batches[b]}
    index = json.loads((DATASET / "index.json").read_text())
    return [
        {**labels[i["id"]], "run": i["run"], "crop": cv2.imread(str(DATASET / "crops" / f"{i['id']}.png"))}
        for i in index
        if (keep is None or keep(i["run"])) and (DATASET / "crops" / f"{i['id']}.png").exists()
    ]


def templates_from(items: list[dict]) -> dict:
    usable = [i for i in items if i["kind"] == "normal"]
    return build_templates([i["crop"] for i in usable], [(i["rank"], i["suit"]) for i in usable])


def build(items: list[dict]) -> int:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, image in templates_from(items).items():
        cv2.imwrite(str(OUTPUT / f"{name}.png"), image)
    print(f"wrote {len(list(OUTPUT.glob('*.png')))} templates to {OUTPUT}")
    return 0


def evaluate(items: list[dict]) -> int:
    right = wrong = unknown = rejected_ok = rejected_bad = 0
    for run in sorted({i["run"] for i in items}):
        reader = CardReader(templates_from([i for i in items if i["run"] != run]))
        for item in (i for i in items if i["run"] == run):
            read = reader.read(item["crop"])
            if item["kind"] == "reject":
                rejected_ok += not read.known
                rejected_bad += read.known
            elif not read.known:
                unknown += 1
                print(f"unknown {item['id']} {item['rank']}{item['suit']} {read}")
            elif (read.rank, read.suit) == (item["rank"], item["suit"]):
                right += 1
            else:
                wrong += 1
                print(f"WRONG   {item['id']} {item['rank']}{item['suit']} {read}")
    total = right + wrong + unknown
    print(f"cards {total}: right {right}, wrong {wrong}, unknown {unknown}")
    print(f"correct when answering: {right / (right + wrong):.2%}; answered: {(right + wrong) / total:.2%}")
    print(f"rejects correctly unknown: {rejected_ok} of {rejected_ok + rejected_bad}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "eval"))
    args = parser.parse_args()
    items = load()
    return build(items) if args.command == "build" else evaluate(items)


if __name__ == "__main__":
    sys.exit(main())
