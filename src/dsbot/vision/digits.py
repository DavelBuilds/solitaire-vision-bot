"""Read the game's rounded HUD numbers (coin balance, prices).

The coin balance is dark on a white bar and prices are white on the table,
but both use the same font, so both are turned into a mask of glyph shapes
and read with one set of 0-9 templates. Commas are dropped by height.
A glyph that matches no digit clearly makes the whole number unknown,
since a wrong price or balance is worse than none (Rule 5).
"""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

GLYPH_W, GLYPH_H = 24, 32
MIN_SCORE = 0.75
MIN_MARGIN = 0.04  # best score over the runner-up
MIN_HEIGHT = 14  # pixels, at 1600x900
MAX_HEIGHT = 40  # taller white shapes are card edges, not digits
DIGIT_SHARE = 0.75  # a component this much shorter than the tallest is a comma or noise

DARK = ((0, 0, 0), (180, 255, 130))  # coin balance: dark brown on white
LIGHT = ((0, 0, 200), (180, 70, 255))  # prices: white on the table


def text_mask(region: np.ndarray, band: tuple) -> np.ndarray:
    return cv2.inRange(cv2.cvtColor(region, cv2.COLOR_BGR2HSV), *band)


def glyph_boxes(mask: np.ndarray, max_height: int = MAX_HEIGHT) -> list[tuple[int, int, int, int]]:
    """Boxes (x, y, w, h) of the digits in a mask, left to right."""
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    boxes = [
        tuple(int(v) for v in s[:4])
        for s in stats[1:count]
        if MIN_HEIGHT <= s[3] <= max_height and s[2] <= s[3] and s[4] >= 30
    ]
    if not boxes:
        return []
    tallest = max(b[3] for b in boxes)
    boxes = [b for b in boxes if b[3] >= DIGIT_SHARE * tallest]
    # Keep only the row of the tallest glyph: digits share a baseline.
    top = max(boxes, key=lambda b: b[3])
    middle = top[1] + top[3] / 2
    boxes = [b for b in boxes if abs(b[1] + b[3] / 2 - middle) < tallest / 3]
    return sorted(boxes)


def normalise(mask: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """Scale a glyph to GLYPH_H high, keeping its width, centred in GLYPH_W."""
    x, y, w, h = box
    glyph = mask[y : y + h, x : x + w]
    width = max(1, min(GLYPH_W, round(w * GLYPH_H / h)))
    glyph = cv2.resize(glyph, (width, GLYPH_H), interpolation=cv2.INTER_AREA)
    out = np.zeros((GLYPH_H, GLYPH_W), np.float32)
    left = (GLYPH_W - width) // 2
    out[:, left : left + width] = glyph / 255.0
    return out


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    denominator = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum()) / denominator if denominator else 0.0


@dataclass
class NumberRead:
    text: str  # digits read, "?" where a glyph was refused
    scores: list[float]
    boxes: list[tuple[int, int, int, int]]

    @property
    def value(self) -> int | None:
        if not self.text or "?" in self.text:
            return None
        return int(self.text)


class DigitReader:
    def __init__(self, templates: dict[str, np.ndarray]):
        self.templates = templates

    @classmethod
    def load(cls, directory: Path) -> "DigitReader":
        return cls(
            {
                d: cv2.imread(str(directory / f"digit_{d}.png"), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255
                for d in "0123456789"
            }
        )

    def read_glyph(self, glyph: np.ndarray) -> tuple[str, float]:
        scores = sorted(((_correlation(glyph, t), d) for d, t in self.templates.items()), reverse=True)
        (best, digit), (second, _) = scores[0], scores[1]
        if best < MIN_SCORE or best - second < MIN_MARGIN:
            return "?", best
        return digit, best

    def read(self, mask: np.ndarray, max_height: int = MAX_HEIGHT) -> NumberRead:
        boxes = glyph_boxes(mask, max_height)
        text, scores = "", []
        for box in boxes:
            digit, score = self.read_glyph(normalise(mask, box))
            text += digit
            scores.append(score)
        return NumberRead(text, scores, boxes)


def build_templates(glyphs: list[np.ndarray], digits: list[str]) -> dict[str, np.ndarray]:
    """Average the normalised examples of each digit."""
    out = {}
    for d in "0123456789":
        examples = [g for g, label in zip(glyphs, digits) if label == d]
        if examples:
            out[d] = np.mean(examples, axis=0)
    return out
