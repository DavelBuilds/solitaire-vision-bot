"""Save BlueStacks screenshots to runs/<timestamp>/ while you play. Never taps.

Frames almost identical to the last saved one are skipped. Stop with Ctrl+C.
"""

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from dsbot.device import AdbDevice, AdbError

RUNS_DIR = Path(__file__).resolve().parent.parent / "runs"
MAX_CONSECUTIVE_ERRORS = 5
PIXEL_DIFF = 25
# Idle animations on the board, as (x0, y0, x1, y1) fractions of the screen.
IGNORE_REGIONS = (
    (0.00, 0.66, 0.20, 1.00),  # Tinker Bell and chest
    (0.09, 0.03, 0.16, 0.14),  # coin icon
    (0.84, 0.00, 1.00, 0.16),  # streak reward banner
    (0.89, 0.69, 1.00, 1.00),  # wild button
)


def changed_fraction(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 1.0
    diff = cv2.absdiff(a, b).max(axis=2)
    height, width = diff.shape
    for x0, y0, x1, y1 in IGNORE_REGIONS:
        diff[int(y0 * height) : int(y1 * height), int(x0 * width) : int(x1 * width)] = 0
    return float(np.mean(diff > PIXEL_DIFF))


def record(device: AdbDevice, out_dir: Path, interval: float, min_change: float) -> tuple[int, int]:
    saved = skipped = errors = 0
    last = None
    try:
        while True:
            start = time.monotonic()
            try:
                image = device.screenshot()
            except AdbError as e:
                errors += 1
                print(f"error ({errors}/{MAX_CONSECUTIVE_ERRORS}): {e}", file=sys.stderr)
                if errors >= MAX_CONSECUTIVE_ERRORS:
                    print("stopping: too many consecutive errors", file=sys.stderr)
                    break
            else:
                errors = 0
                if last is None or changed_fraction(image, last) >= min_change:
                    saved += 1
                    path = out_dir / f"{saved:06d}_{datetime.now():%H%M%S}.png"
                    cv2.imwrite(str(path), image)
                    last = image
                    print(f"saved {path.name}")
                else:
                    skipped += 1
            time.sleep(max(0.0, interval - (time.monotonic() - start)))
    except KeyboardInterrupt:
        pass
    return saved, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=float, default=2.0, help="seconds between captures")
    parser.add_argument(
        "--min-change",
        type=float,
        default=0.0005,
        help="fraction of pixels that must differ from the last saved frame",
    )
    args = parser.parse_args()

    device = AdbDevice()
    try:
        device.connect()
    except AdbError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    out_dir = RUNS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}"
    out_dir.mkdir(parents=True)
    print(f"recording to {out_dir} (Ctrl+C to stop)")
    saved, skipped = record(device, out_dir, args.interval, args.min_change)
    print(f"done: {saved} saved, {skipped} skipped as duplicates")
    return 0


if __name__ == "__main__":
    sys.exit(main())
