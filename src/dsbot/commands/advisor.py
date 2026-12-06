"""Advisor mode: suggest the next move for the level on screen. Never taps.

  dsbot advise                watch BlueStacks: `device` from dsbot.toml, else the first
                              instance that answers
  --device NAME               the instance: window title, instance name or serial
                              (`dsbot devices` lists them). Watching never taps, so any
                              instance may be watched, protected or not
  --frames DIR                replay recorded frames instead, e.g. runs/20261109-023040
                              (the recorder saves only changed frames, so each one is trusted as settled)
  --entry COINS               the stage cost, if the stage popup was not seen this session
  --save                      keep each frame that gave a new suggestion, raw (.png) and annotated
                              (_advice.jpg), in runs/advisor/<timestamp>/

You make every tap yourself. Stop with Ctrl+C.
"""

import argparse
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2

from dsbot import config, devices
from dsbot.advisor import Advisor, annotate
from dsbot.device import AdbDevice, AdbError
from dsbot.solver import GreedySolver, RolloutSolver

ROOT = config.ROOT


def frames_from(directory: Path):
    for path in sorted(directory.glob("*.png")):
        yield path.stem, cv2.imread(str(path))


def frames_live(device: AdbDevice, interval: float):
    """Screenshots, newest first. The next one is taken in the background while the current one
    is read (a screenshot takes ~0.55 s, a read ~0.45 s), so a suggestion comes about a frame
    sooner than taking them in turn."""
    latest: queue.Queue = queue.Queue(maxsize=1)
    stop = threading.Event()

    def capture():
        errors = 0
        while not stop.is_set():
            start = time.monotonic()
            try:
                item = ("frame", datetime.now(), device.screenshot())
                errors = 0
            except AdbError as e:
                errors += 1
                item = ("error", errors, e)
            except Exception as e:  # anything else ends it, rather than leave the reader waiting
                errors = 5
                item = ("error", errors, e)
            try:
                latest.get_nowait()  # an unread older frame is dropped: only the newest matters
            except queue.Empty:
                pass
            latest.put(item)
            if item[0] == "error" and errors >= 5:
                return
            stop.wait(max(0.0, interval - (time.monotonic() - start)))

    threading.Thread(target=capture, daemon=True).start()
    try:
        while True:
            kind, a, b = latest.get()
            if kind == "error":
                print(f"error ({a}/5): {b}", file=sys.stderr)
                if a >= 5:
                    return
                continue
            yield f"{a:%H%M%S}_{a.microsecond // 1000:03d}", b
    finally:
        stop.set()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dsbot advise", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--device", help="BlueStacks instance: window title, instance name or serial")
    parser.add_argument("--frames", type=Path, help="replay recorded frames from this folder")
    parser.add_argument("--entry", type=int, help="stage cost in coins")
    parser.add_argument("--interval", type=float, default=0.5, help="seconds between live captures")
    parser.add_argument("--save", action="store_true", help="save annotated frames")
    parser.add_argument("--solver", choices=("greedy", "rollout"), default="greedy",
                        help="rollout: Solver V2 (M7), chosen by playouts (one move, no planned run)")
    args = parser.parse_args(argv)

    solver = RolloutSolver() if args.solver == "rollout" else GreedySolver()
    advisor = Advisor.load(ROOT, solver=solver, entry=args.entry, settle=args.frames is None)
    if args.frames:
        frames = frames_from(args.frames)
    else:
        settings = config.load()
        candidates = devices.watch_candidates(args.device, settings)
        if not candidates:
            print(f"no BlueStacks instance called {args.device or settings.device!r} (see `dsbot devices`)", file=sys.stderr)
            return 1
        device = devices.first_reachable(candidates, settings.adb)
        if device is None:
            what = f"{args.device!r}" if args.device else "any BlueStacks instance"
            print(f"could not reach {what} (tried {candidates}). Is BlueStacks running with "
                  "Settings > Advanced > Android Debug Bridge on? `dsbot devices` lists instances.", file=sys.stderr)
            return 1
        print(f"watching {device.serial} (read only, Ctrl+C to stop)")
        frames = frames_live(device, args.interval)

    out_dir = None
    if args.save:
        out_dir = ROOT / "runs" / "advisor" / f"{datetime.now():%Y%m%d-%H%M%S}"
        out_dir.mkdir(parents=True)
    last_text, last_screen = None, None
    try:
        for name, image in frames:
            screen, suggestion = advisor.step(image)
            if screen != last_screen and suggestion is None:
                print(f"[{name}] {screen.value}")
                last_screen = screen
                if screen.value != "board":
                    last_text = None
            if suggestion is None:
                continue
            # Key on the waste and pile as well as the text: two draws in a row can give the
            # same "draw" line, and each one should still be printed.
            waste = suggestion.state.waste
            key = (suggestion.text, waste.rank, waste.suit, len(suggestion.state.stock))
            if key == last_text:
                continue
            last_screen, last_text = screen, key
            print(f"[{name}] {suggestion.text}")
            for issue in suggestion.issues:
                print(f"          note: {issue}")
            if out_dir is not None:
                cv2.imwrite(str(out_dir / f"{name}.png"), image)  # the frame as read, for replays and tests
                cv2.imwrite(str(out_dir / f"{name}_advice.jpg"), annotate(image, suggestion))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
