"""Read rank and suit from straightened cards by template matching."""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from dsbot.vision.cards import Detection, find_cards, straighten

RANKS = ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")
SUITS = ("s", "h", "d", "c")

# (y0, y1, x0, x1) on a straightened 111x172 card. Templates are searched
# within SEARCH_MARGIN pixels so small alignment errors do not matter.
RANK_BOX = (6, 40, 4, 48)
SUIT_BOX = (6, 40, 66, 106)
# The big numeral in the middle (y 69-150, x 12-98 over every rank). Read only when the corner
# rank does not: live 2026-12-04 04:07 a 4♥ at the top right had its corner under the streak
# banner (best corner score 0.64), so it was never played, though the middle "4" was in plain view.
CENTRE_BOX = (62, 156, 6, 105)
SEARCH_MARGIN = 4

MIN_SCORE = 0.80
MIN_MARGIN = 0.03


@dataclass(frozen=True)
class CardRead:
    rank: str | None
    suit: str | None
    rank_score: float
    suit_score: float

    @property
    def known(self) -> bool:
        return self.rank is not None and self.suit is not None


def _region(crop: np.ndarray, box: tuple[int, int, int, int], margin: int = 0) -> np.ndarray:
    y0, y1, x0, x1 = box
    height, width = crop.shape[:2]
    return crop[max(0, y0 - margin) : min(height, y1 + margin), max(0, x0 - margin) : min(width, x1 + margin)]


def _ink(region: np.ndarray) -> np.ndarray:
    """Printing as one bright channel, so red and navy ranks look the same."""
    return 255 - region.min(axis=2)


def build_templates(
    crops: list[np.ndarray], labels: list[tuple[str, str]]
) -> dict[str, np.ndarray]:
    """Return one median template per rank ("rank_K") and suit ("suit_s")."""
    groups: dict[str, list[np.ndarray]] = {}
    for crop, (rank, suit) in zip(crops, labels):
        groups.setdefault(f"rank_{rank}", []).append(_ink(_region(crop, RANK_BOX)))
        groups.setdefault(f"suit_{suit}", []).append(_region(crop, SUIT_BOX))
        groups.setdefault(f"centre_{rank}", []).append(_ink(_region(crop, CENTRE_BOX)))
    return {name: np.median(np.stack(g), axis=0).astype(np.uint8) for name, g in groups.items()}


def _best(search: np.ndarray, templates: dict[str, np.ndarray]) -> tuple[str | None, float]:
    scores = sorted(
        ((float(cv2.matchTemplate(search, t, cv2.TM_CCOEFF_NORMED).max()), n) for n, t in templates.items()),
        reverse=True,
    )
    score, name = scores[0]
    if score < MIN_SCORE or score - scores[1][0] < MIN_MARGIN:
        return None, score
    return name, score


class CardReader:
    def __init__(self, templates: dict[str, np.ndarray]):
        self.ranks = {k[5:]: v for k, v in templates.items() if k.startswith("rank_")}
        self.suits = {k[5:]: v for k, v in templates.items() if k.startswith("suit_")}
        self.centres = {k[7:]: v for k, v in templates.items() if k.startswith("centre_")}

    @classmethod
    def load(cls, directory: Path) -> "CardReader":
        flags = {"rank": cv2.IMREAD_GRAYSCALE, "suit": cv2.IMREAD_COLOR, "cent": cv2.IMREAD_GRAYSCALE}
        return cls(
            {p.stem: cv2.imread(str(p), flags[p.stem[:4]]) for p in Path(directory).glob("*.png")}
        )

    def read(self, crop: np.ndarray) -> CardRead:
        rank, rank_score = _best(_ink(_region(crop, RANK_BOX, SEARCH_MARGIN)), self.ranks)
        if rank is None and self.centres:
            rank, centre_score = _best(_ink(_region(crop, CENTRE_BOX, SEARCH_MARGIN)), self.centres)
            if rank is not None:
                rank_score = centre_score
        suit, suit_score = _best(_region(crop, SUIT_BOX, SEARCH_MARGIN), self.suits)
        return CardRead(rank, suit, rank_score, suit_score)


def read_cards(image: np.ndarray, reader: CardReader) -> list[tuple[Detection, CardRead]]:
    """Find and read every fully visible card in a settled 1600x900 frame."""
    return [(d, reader.read(straighten(image, d))) for d in find_cards(image)]
