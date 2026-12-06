"""Cut the screen-classifier anchor templates out of recorded frames.

  screen_templates.py build   write templates/screens/ and templates/hud/ from the frames below

Each anchor is cut from one known frame, so the templates can be rebuilt
exactly. Boxes are (y0, y1, x0, x1) on a 1600x900 frame and must match
ANCHORS in dsbot/vision/screens.py.
"""

import sys
from pathlib import Path

import cv2
import numpy as np

from dsbot.vision.screens import ANCHORS

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "templates" / "screens"
HUD_OUTPUT = ROOT / "templates" / "hud"

# Streak reward icons, cut from inside STREAK_REWARD so the search has slack.
REWARD_BOX = (10, 95, 1362, 1478)
REWARD_SOURCES = {
    "draw": ("20261108-185140", 1),
    "wild": ("20261108-185140", 17),
    "coins": ("20261108-185140", 51),
}

SOURCES = {
    "gear": ("20261109-023040", 226),  # board, main account
    "help": ("20261108-185140", 218),  # Daily Gifts
    "coin": ("20261109-023040", 82),  # home, main account
    "level": ("20261109-023040", 82),
    "wild": ("20261109-023040", 226),
    "close": ("20261109-003436", 187),  # Enchanted Offer
}


def frame(run: str, number: int):
    path = next((ROOT / "runs" / run).glob(f"{number:06d}_*.png"))
    return cv2.imread(str(path))


def circle_mask(shape, radius: int) -> np.ndarray:
    mask = np.zeros(shape[:2], np.uint8)
    cv2.circle(mask, (shape[1] // 2, shape[0] // 2), radius, 255, -1)
    return mask


def level_mask(crop: np.ndarray) -> np.ndarray:
    """The green arrow without its LEVEL and number text, which change."""
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (40, 120, 80), (80, 255, 255))
    mask = cv2.erode(mask, np.ones((5, 5), np.uint8))
    mask[40:140, 25:140] = 0
    return mask


MASKS = {
    "close": lambda crop: circle_mask(crop.shape, 31),  # the disk inside the rim
    "level": level_mask,
}


def build() -> int:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name, (run, number) in SOURCES.items():
        y0, y1, x0, x1 = ANCHORS[name].box
        crop = frame(run, number)[y0:y1, x0:x1]
        cv2.imwrite(str(OUTPUT / f"{name}.png"), crop)
        if name in MASKS:
            cv2.imwrite(str(OUTPUT / f"{name}_mask.png"), MASKS[name](crop))
        print(f"{name}: {run}/{number:06d}")
    HUD_OUTPUT.mkdir(parents=True, exist_ok=True)
    y0, y1, x0, x1 = REWARD_BOX
    for kind, (run, number) in REWARD_SOURCES.items():
        cv2.imwrite(str(HUD_OUTPUT / f"reward_{kind}.png"), frame(run, number)[y0:y1, x0:x1])
        print(f"reward {kind}: {run}/{number:06d}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] != ["build"]:
        print(__doc__)
        sys.exit(2)
    sys.exit(build())
