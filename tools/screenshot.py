"""Take one screenshot from BlueStacks and save it under runs/screenshots/."""

import sys
import time
from datetime import datetime
from pathlib import Path

import cv2

from dsbot.device import AdbDevice, AdbError

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "runs" / "screenshots"


def main() -> int:
    device = AdbDevice()
    try:
        device.connect()
        start = time.perf_counter()
        image = device.screenshot()
        elapsed_ms = (time.perf_counter() - start) * 1000
    except AdbError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.png"
    cv2.imwrite(str(path), image)

    height, width = image.shape[:2]
    print(f"{path} ({width}x{height}, captured in {elapsed_ms:.0f} ms)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
