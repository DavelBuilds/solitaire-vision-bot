"""Turn a settled board screenshot into a list of objects, the waste and the draw pile."""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from dsbot.vision.cards import CARD_HEIGHT, CARD_WIDTH, HUD_TOP, Detection, _order_corners, face_mask, find_cards, straighten
from dsbot.vision.reader import CardRead, CardReader

# All positions are for a 1600x900 frame.
BOARD_TOP = 100
BOARD_BOTTOM = 690
STOCK_BOX = (695, 880, 460, 835)  # y0, y1, x0, x1
STOCK_ROW = 790
WASTE_X = (835, 1020)
HUD_RIBBON = (150, 1340)  # bottom y, left x of the top-right reward ribbon
FULL_BACK_WIDTH = 60
FULL_BACK_AREA = 12000  # a whole card back on the table is about 12,700-13,600 px
TOUCH_MARGIN = 9
RIM_WIDTH = 9  # gold rim outside the coloured area of bonus and "?" cards
MIN_PIECE_AREA = 900
FULL_BONUS_AREA = 11000
FULL_QUESTION_AREA = 12000  # a whole "?" face is about 13,200 px; under a card or back, 4,000-10,700
MAX_BONUS_SIDE = 190  # a bonus face's purple is about 93 x 157 px
PUZZLE_SIDE = (250, 350)  # the square puzzle frame's border box, about 300 x 289 px
PUZZLE_BOX = (300, 289)  # w, h of the frame from its top-left corner ornament
MIN_PUZZLE_MATCH = 0.85  # the corner ornament on the frame-colour mask: 0.97-1.0 live, others 0.69 or less


def _find_puzzles(hsv: np.ndarray, corner: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Square puzzle frames, found by their top-left ornament (live 02:22: the frame's
    border ran into other brown things, so the box test missed it)."""
    mask = cv2.inRange(hsv, np.array(FRAME[0]), np.array(FRAME[1]))
    scores = cv2.matchTemplate(mask, corner, cv2.TM_CCOEFF_NORMED)
    found: list[tuple[int, int, int, int]] = []
    for y, x in zip(*np.where(scores >= MIN_PUZZLE_MATCH)):
        if all(abs(x - fx) > 40 or abs(y - fy) > 40 for fx, fy, _, _ in found):
            found.append((int(x), int(y), *PUZZLE_BOX))
    return found
BONUS_BOX = (50, 125, 15, 96)  # y0, y1, x0, x1 on a straightened card
MIN_BONUS_SCORE = 0.85
# Runner detection, measured on straightened cards.
MIN_RUNNER_STRENGTH = 8.0
# A runner's moving chevrons tint the top of its face, so the white mask can stop
# below the corner index (live, 2026-11-10: 134 px tall instead of about 164).
# Such a short face is stretched upward to full height and read again.
FULL_ASPECT = 1.6
SHORT_ASPECT = 1.5
TALL_ASPECT = 1.68
RESCUE_OPEN = 25
# 8,000 (was 9,000): a red runner's pink chevrons join its red rank and cut a deep U into the
# mask, leaving 8,200-8,600 px (live 2026-11-12 20:42: 2♥ and 8♦ unseen, so a +3 under the 2♥
# looked free). On all recordings this adds 21 cards, all whole red runners read right.
RESCUE_AREA = (8000, 30000)
RESCUE_WIDTH = (95, 125)
RESCUE_ASPECT = (1.25, 1.75)
MIN_HULL_FILL = 0.9  # a whole face's hull nearly fills its box (rounded corners cost a little)
# A face tilted about 45 degrees (the ring layout, live 2026-11-15) loses its whole index corner
# to the mask cleanup, so its hull is five-sided: 0.80-0.82. Only on the harder-opened mask,
# and the face must still read as a card.
MIN_CUT_FILL = 0.78
MIN_SOLIDITY = 0.55  # the blob may have holes and notches, but not be mostly missing
PALE_MIN_V = 170
PALE_MAX_S = 45

BLUE = ((95, 120, 140), (118, 255, 255))
PURPLE = ((125, 90, 70), (155, 255, 255))
GREEN = ((50, 90, 50), (90, 255, 220))
GOLD = ((20, 130, 215), (33, 255, 255))
FRAME = ((8, 140, 100), (17, 235, 235))
ORANGE_TILE = ((6, 190, 225), (14, 255, 255))
YELLOW_TILE = ((17, 175, 220), (22, 255, 255))
# Puzzle-piece tiles for the tie-break (live 2026-12-04): the orange face, and the yellow face
# or bevel lit to V 246+. The table's glare is H 16-19 at V 227-239, so the yellow band needs
# full light; orange glare does not occur, so its band can take the shaded side.
TILE_ORANGE = ((4, 200, 190), (12, 255, 255))
TILE_YELLOW = ((13, 195, 246), (23, 255, 255))
TILE_X = (100, 1500)  # leaves out the wild button and Tinker Bell's hair
MIN_TILE_AREA = 600
# A wild's face is pure yellow (H 24+) around its orange hat and "WILD"; a tile has none of
# it (at most 0.3% across 158 tile reads). A wild with a card over its corner is not found as
# a `wild` object, so it is not masked out: live 2026-12-05 01:25 (level 157) the wild under
# the 10♣ read as a tile, 21% pure yellow.
WILD_YELLOW = ((24, 130, 215), (33, 255, 255))
MAX_WILD_YELLOW = 0.1


@dataclass
class BoardObject:
    kind: str  # card, back, bonus, question, wild, portrait, piece
    contour: np.ndarray
    center: tuple[float, float]
    area: float
    read: CardRead | None = None
    bonus: int | None = None
    runner_step: int = 0  # +1 or -1 for a runner
    covered_by: list[int] = field(default_factory=list)


@dataclass
class PieceTile:
    """A puzzle piece stuck on a face-down card. The game collects it when that card turns
    over (live 2026-12-04 04:02: the 10♣ played, the back under it turned to K♠ and its
    orange tile flew into the portrait), so it goes once the cards lying on it are gone.
    `covered_by` is those cards, face-up or special (never backs: a back over a tile turns
    face-up first and then covers it as a card)."""

    contour: np.ndarray
    center: tuple[float, float]
    area: float
    covered_by: list[int] = field(default_factory=list)


@dataclass
class Board:
    objects: list[BoardObject]
    waste: CardRead | None
    waste_is_wild: bool
    stock_count: int
    stock_wild_depths: list[int]  # draws away, 0 is the next draw
    tiles: list["PieceTile"] = field(default_factory=list)
    carpet_rolled: bool = False  # the red carpet still ends in its roll: cards are hidden under it

    @property
    def playable(self) -> list[int]:
        return [
            n
            for n, o in enumerate(self.objects)
            if o.kind in ("card", "wild", "bonus", "question") and not o.covered_by
        ]


def _contours(hsv: np.ndarray, band: tuple, min_area: float, closing: int = 0) -> list[np.ndarray]:
    mask = cv2.morphologyEx(cv2.inRange(hsv, *band), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    if closing:
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((closing, closing), np.uint8))
    mask[:BOARD_TOP] = 0
    mask[BOARD_BOTTOM:] = 0
    mask[:HUD_RIBBON[0], HUD_RIBBON[1]:] = 0
    found, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return [c for c in found if cv2.contourArea(c) >= min_area]


def _is_portrait_shape(contour: np.ndarray, min_aspect: float) -> bool:
    short, long = sorted(cv2.minAreaRect(contour)[1])
    area = cv2.contourArea(contour)
    return (
        area <= 90000
        and min_aspect <= long / max(short, 1) <= 2.4
        and area / max(short * long, 1) >= 0.85
    )


def _center(contour: np.ndarray) -> tuple[float, float]:
    return tuple(float(v) for v in cv2.minAreaRect(contour)[0])


def _straighten_rect(image: np.ndarray, contour: np.ndarray) -> np.ndarray:
    corners = _order_corners(cv2.boxPoints(cv2.minAreaRect(contour))).astype(np.float32)
    w, h = CARD_WIDTH, CARD_HEIGHT
    target = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    return cv2.warpPerspective(image, cv2.getPerspectiveTransform(corners, target), (w, h))


def runner_step(crop: np.ndarray) -> int:
    """Return +1 or -1 from a card's pale chevrons, or 0 if it has none."""
    ink = (255 - crop.min(axis=2)).astype(np.float32)
    # Ignore the printed rank and the rounded card edge.
    printed = cv2.dilate((ink > 120).astype(np.uint8), np.ones((11, 11), np.uint8)) > 0
    blurred = cv2.GaussianBlur(ink, (5, 5), 0)
    dx = cv2.Sobel(blurred, cv2.CV_32F, 1, 0)
    dy = cv2.Sobel(blurred, cv2.CV_32F, 0, 1)
    twist = dx * dy
    twist[printed] = 0
    y0, y1, x0, x1 = 46, 164, 8, CARD_WIDTH - 8
    middle = (x0 + x1) // 2
    # A ^ has a / left arm and a \ right arm, which give opposite signs here.
    strength = float(twist[y0:y1, x0:middle].sum() - twist[y0:y1, middle:x1].sum())
    strength /= (y1 - y0) * (x1 - x0)
    if abs(strength) < MIN_RUNNER_STRENGTH:
        return 0
    return 1 if strength > 0 else -1


def _refit(corners: np.ndarray, anchor: str) -> Detection | None:
    """A card-shaped box (height FULL_ASPECT x width) keeping the bottom or the top edge of `corners`."""
    tl, tr, br, bl = corners.astype(np.float64)
    width = np.linalg.norm(tr - tl)
    height = np.linalg.norm(bl - tl)
    if width == 0 or height == 0:
        return None
    up = (tl - bl) / height
    target = width * FULL_ASPECT
    if anchor == "bottom":
        top_l, top_r = bl + up * target, br + up * target
        new = np.array([top_l, top_r, br, bl], dtype=np.float32)
    else:
        new = np.array([tl, tr, tr - up * target, tl - up * target], dtype=np.float32)
    if new[:, 1].min() < 0:
        return None
    top = new[1] - new[0]
    angle = float(np.degrees(np.arctan2(top[1], top[0])))
    return Detection(new, tuple(float(v) for v in new.mean(axis=0)), angle, width * target)


def _narrowed(detection: Detection) -> list[Detection]:
    """Boxes of card width (height / FULL_ASPECT) against the left and the right edge, for
    a face box made too wide by something joined on at one side: live 2026-11-15, the
    rest of a +3 glyph beside a 7♥ tilted about 45 degrees shifted its box off the index."""
    tl, tr, br, bl = detection.corners.astype(np.float64)
    width, height = np.linalg.norm(tr - tl), np.linalg.norm(bl - tl)
    target = height / FULL_ASPECT
    if width == 0 or width - target < 6:
        return []
    across = (tr - tl) / width
    boxes = []
    for left in (tl, tr - across * target):
        new = np.array([left, left + across * target, left + across * target + (bl - tl), bl + (left - tl)], dtype=np.float32)
        top = new[1] - new[0]
        boxes.append(Detection(new, tuple(float(v) for v in new.mean(axis=0)), float(np.degrees(np.arctan2(top[1], top[0]))), detection.area))
    return boxes


def _widened(detection: Detection) -> list[Detection]:
    """Boxes of card width keeping the left or the right edge, for a face box made too narrow
    by shade: live 2026-12-06 05:13 (level 172), an A♦ beside the carpet roll lost its shaded
    right strip from even the pale mask, so its suit was cut off, it did not read, and an
    open A on a K was missed (the 4♣ under it read as a 4♠ the same way)."""
    tl, tr, br, bl = detection.corners.astype(np.float64)
    width, height = np.linalg.norm(tr - tl), np.linalg.norm(bl - tl)
    target = height / FULL_ASPECT
    if width == 0 or target - width < 6:
        return []
    across = (tr - tl) / width
    boxes = []
    for left in (tl, tr - across * target):
        new = np.array([left, left + across * target, left + across * target + (bl - tl), bl + (left - tl)], dtype=np.float32)
        top = new[1] - new[0]
        boxes.append(Detection(new, tuple(float(v) for v in new.mean(axis=0)), float(np.degrees(np.arctan2(top[1], top[0]))), detection.area))
    return boxes


def _refits(detection: Detection) -> list[Detection]:
    """Boxes to try when a card did not read because its outline is the wrong height.

    Too short (a runner's tinted top): stretch upward only, so a card whose bottom
    is covered is never stretched onto the card covering it. Too tall (a neighbour's
    rim or glyph joined on): trim from either end, which stays inside the outline.
    """
    tl, tr, br, bl = detection.corners
    aspect = np.linalg.norm(bl - tl) / max(np.linalg.norm(tr - tl), 1)
    if aspect < SHORT_ASPECT:
        anchors = ["bottom"]
    elif aspect > TALL_ASPECT:
        anchors = ["bottom", "top"]
    else:
        return []
    return [d for d in (_refit(detection.corners, a) for a in anchors) if d is not None]


def _pale_mask(image: np.ndarray) -> np.ndarray:
    """Like face_mask, but also takes faces in shade (the carpet roll darkens the cards beside it)."""
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (0, 0, PALE_MIN_V), (179, PALE_MAX_S, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((11, 11), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(mask)
    cv2.drawContours(filled, contours, -1, 255, cv2.FILLED)
    return filled


def _face_box(contour: np.ndarray, min_fill: float = MIN_HULL_FILL) -> np.ndarray | None:
    """Ordered corners of a whole card face from a blob, or None if it is not one.

    Only a whole face counts: card width, near card proportions, and solid once
    notches and glyph holes are closed by taking the convex hull (cards are convex).
    A face cut short or bitten into by a card lying on it is not played, so it is
    left out (13).
    """
    if not RESCUE_AREA[0] <= cv2.contourArea(contour) <= RESCUE_AREA[1]:
        return None
    hull = cv2.convexHull(contour)
    rect = cv2.minAreaRect(hull)
    short, long = sorted(rect[1])
    if not RESCUE_WIDTH[0] <= short <= RESCUE_WIDTH[1] or not RESCUE_ASPECT[0] <= long / short <= RESCUE_ASPECT[1]:
        return None
    if cv2.contourArea(hull) / (short * long) < min_fill or cv2.contourArea(contour) / cv2.contourArea(hull) < MIN_SOLIDITY:
        return None
    return _order_corners(cv2.boxPoints(rect))


def _rescued_faces(image: np.ndarray, known: list[Detection], others: list[Detection]) -> list[Detection]:
    """Card faces find_cards dropped because a neighbour, a glyph or shade made them ragged.

    On the red carpet, the cleanup of the face mask eats the thin cream strip around
    a red corner index, so the big red rank can open a hole into the face, and the
    "+" of a bonus card can join on. The outline then fails the solid-rectangle test
    (live 2026-11-10: a Q♥ over a +5 was not seen, so the +5 looked free; a tilted
    10♥ was not seen, so an obvious play was missed). Cards beside the carpet roll
    are in shade and not white enough at all. Each blob of the face mask, the face
    mask opened harder, and a paler mask is tried as a whole face.
    """
    plain = face_mask(image)
    masks = [plain, cv2.morphologyEx(plain, cv2.MORPH_OPEN, np.ones((RESCUE_OPEN, RESCUE_OPEN), np.uint8)), _pale_mask(image)]
    taken = np.zeros_like(plain)
    for d in others:
        cv2.fillPoly(taken, [d.corners.astype(np.int32)], 255)
    found = []
    for mask in masks:
        mask[:HUD_TOP] = 0
        mask[BOARD_BOTTOM:] = 0
        for d in known:
            cv2.fillPoly(mask, [d.corners.astype(np.int32)], 0)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            corners = _face_box(contour, MIN_CUT_FILL if mask is masks[1] else MIN_HULL_FILL)
            if corners is None:
                continue
            box = np.zeros_like(mask)
            cv2.fillPoly(box, [corners.astype(np.int32)], 255)
            box = cv2.erode(box, np.ones((9, 9), np.uint8))  # edges that merely touch are fine
            if (box & taken).any():
                continue  # it touches another card outline, which may lie on top
            top = corners[1] - corners[0]
            center = tuple(float(v) for v in corners.mean(axis=0))
            face = Detection(corners, center, float(np.degrees(np.arctan2(top[1], top[0]))), cv2.contourArea(contour))
            found += [face, *_refits(face), *_narrowed(face), *_widened(face)]
    return found


def _waste_faces(image: np.ndarray) -> list[Detection]:
    """The waste card when find_cards dropped it: live 2026-11-12 20:05, the mask cleanup cut
    into a 10♠ round its thick "10" (10,400 px against 12,000), so the waste was unread, no
    move was suggested, and Auto mode waited 30 minutes. Its blobs in the waste spot only,
    taken as whole faces by their hull, as `_rescued_faces` does on the board."""
    mask = face_mask(image)
    mask[:BOARD_BOTTOM] = 0
    mask[:, : WASTE_X[0] - 80] = 0
    mask[:, WASTE_X[1] + 80 :] = 0
    found = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        corners = _face_box(contour)
        if corners is None:
            continue
        center = tuple(float(v) for v in corners.mean(axis=0))
        if not WASTE_X[0] <= center[0] <= WASTE_X[1]:
            continue
        top = corners[1] - corners[0]
        found.append(Detection(corners, center, float(np.degrees(np.arctan2(top[1], top[0]))), cv2.contourArea(contour)))
    return found


def _read_bonus(crop: np.ndarray, templates: dict[int, np.ndarray]) -> int | None:
    y0, y1, x0, x1 = BONUS_BOX
    region = crop[y0:y1, x0:x1]
    scores = {
        n: float(cv2.matchTemplate(region, t, cv2.TM_CCOEFF_NORMED).max())
        for n, t in templates.items()
    }
    best = max(scores, key=scores.get, default=None)
    return best if best is not None and scores[best] >= MIN_BONUS_SCORE else None


def _read_stock(blue: np.ndarray, gold: np.ndarray) -> tuple[int, list[int]]:
    y0, y1, x0, x1 = STOCK_BOX
    row = STOCK_ROW - y0
    runs = []
    previous = 0
    start = 0
    values = np.zeros(x1 - x0, dtype=np.uint8)
    values[blue[row] > 0] = 1
    values[gold[row] > 0] = 2
    for x, value in enumerate([*values.tolist(), 0]):
        if value != previous:
            if previous == 2 and runs and runs[-1][0] == 2:
                # The art on a wild splits its gold into strips.
                runs[-1] = (2, runs[-1][1] + x - start)
            elif previous:
                runs.append((previous, x - start))
            start = x
            previous = value
    if not runs or (runs[-1][0] == 1 and runs[-1][1] < FULL_BACK_WIDTH):
        return 0, []
    wild_depths = [len(runs) - 1 - n for n, (colour, _) in enumerate(runs) if colour == 2]
    return len(runs), wild_depths


PIECE_ON_BONUS = 30  # px of a piece tile inside a bonus or "?" card's rim plus TOUCH_MARGIN
# A whole tile is 4,980-5,800 px; a bonus card's own gold corner brackets can pass as a "piece"
# of about 1,750 px (20261109-005034/000216, a free +2 you played next).
MIN_COVERING_PIECE = 3500


def _pieces_on(n: int, objects: list[BoardObject], masks: list["_BoxMask"], grown: "_BoxMask") -> list[int]:
    """Piece tiles (face-down piece cards) lying on a bonus or "?" card. As with all cards
    here, a lower row lies on the row above it, so a tile touching the card from below is
    on top, and one touching it from above is under it (the card's gold brackets are drawn
    over both). Live 2026-11-12 (runs/auto/20261112-175309): a +3 between two tiles above
    and two below, under the 10♣, was read as free and tapped 30 times with no effect."""
    cy = objects[n].center[1]
    return [
        m
        for m, other in enumerate(objects)
        if other.kind == "piece"
        and other.area >= MIN_COVERING_PIECE
        and other.center[1] > cy
        and grown.shared(masks[m]) >= PIECE_ON_BONUS
    ]


# White "+N" share inside a whole bonus face's hull: 0.124 or more on all 111 faces that read,
# 0.014 or less on the unfilled purple of half-filled portraits (13 frames).
MIN_GLYPH = 0.05
WHITE = ((0, 0, 200), (180, 70, 255))


def _glyph_share(hsv: np.ndarray, contour: np.ndarray) -> float:
    mask = np.zeros(hsv.shape[:2], np.uint8)
    cv2.fillPoly(mask, [cv2.convexHull(contour)], 1)
    white = cv2.inRange(hsv, np.array(WHITE[0]), np.array(WHITE[1])) > 0
    return float((white & (mask > 0)).sum()) / max(int(mask.sum()), 1)


class _BoxMask:
    """A filled shape as a mask over its bounding box only, at (y, x) on the frame.
    Overlaps are worked out on the boxes' intersection, so two cards far apart cost
    nothing. Same answers as full-frame masks (2026-11-24: _link_covers took about half
    of a board read when every object had its own 1600x900 mask)."""

    def __init__(self, mask: np.ndarray, y: int, x: int):
        self.mask, self.y, self.x = mask, y, x

    @classmethod
    def of(cls, contour: np.ndarray) -> "_BoxMask":
        x, y, w, h = cv2.boundingRect(contour)
        mask = np.zeros((h, w), np.uint8)
        cv2.drawContours(mask, [contour], -1, 1, cv2.FILLED, offset=(-x, -y))
        return cls(mask, y, x)

    def grown(self, r: int) -> "_BoxMask":
        """Dilated by a (2r+1) square, as cv2.dilate would on the full frame."""
        h, w = self.mask.shape
        padded = np.zeros((h + 2 * r, w + 2 * r), np.uint8)
        padded[r : r + h, r : r + w] = self.mask
        return _BoxMask(cv2.dilate(padded, np.ones((2 * r + 1, 2 * r + 1), np.uint8)), self.y - r, self.x - r)

    def _both(self, other: "_BoxMask") -> np.ndarray | None:
        y0, x0 = max(self.y, other.y), max(self.x, other.x)
        y1 = min(self.y + self.mask.shape[0], other.y + other.mask.shape[0])
        x1 = min(self.x + self.mask.shape[1], other.x + other.mask.shape[1])
        if y0 >= y1 or x0 >= x1:
            return None
        a = self.mask[y0 - self.y : y1 - self.y, x0 - self.x : x1 - self.x]
        b = other.mask[y0 - other.y : y1 - other.y, x0 - other.x : x1 - other.x]
        return a & b

    def touches(self, other: "_BoxMask") -> bool:
        both = self._both(other)
        return both is not None and bool(both.any())

    def shared(self, other: "_BoxMask") -> int:
        both = self._both(other)
        return 0 if both is None else int(both.sum())


def _find_tiles(hsv: np.ndarray, objects: list[BoardObject]) -> list[PieceTile]:
    mask = cv2.inRange(hsv, *TILE_ORANGE) | cv2.inRange(hsv, *TILE_YELLOW)
    mask[:BOARD_TOP] = 0
    mask[BOARD_BOTTOM:] = 0
    mask[:HUD_RIBBON[0], HUD_RIBBON[1]:] = 0
    mask[:, :TILE_X[0]] = 0
    mask[:, TILE_X[1]:] = 0
    # Not the "?" glyph, the gold brackets of bonus cards, a wild's face or a portrait's frame.
    for o in objects:
        if o.kind in ("bonus", "question", "wild", "portrait"):
            x, y, w, h = cv2.boundingRect(o.contour)
            r = RIM_WIDTH + 6
            mask[max(0, y - r):y + h + r, max(0, x - r):x + w + r] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    found, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    tiles = []
    masks = [_BoxMask.of(o.contour) for o in objects]
    for contour in found:
        area = cv2.contourArea(contour)
        if area < MIN_TILE_AREA or _yellow_share(hsv, contour) > MAX_WILD_YELLOW:
            continue
        grown = _BoxMask.of(contour).grown(TOUCH_MARGIN)
        covers = [n for n, o in enumerate(objects) if o.kind in ("card", "bonus", "question", "wild") and grown.touches(masks[n])]
        tiles.append(PieceTile(contour, _center(contour), area, covers))
    return tiles


# The red carpet (live 2026-12-06, level 172): it unrolls to the right as cards are cleared.
# While cards are still under it, its right end is the red roll, with the floor beyond; once
# unrolled, it ends in a gold edge with tassels. So on each row with enough carpet, look just
# past the last red pixel for gold.
CARPET_RED = (((0, 150, 110), (7, 255, 255)), ((172, 150, 110), (180, 255, 255)))
CARPET_EDGE_GOLD = ((15, 110, 170), (35, 255, 255))
CARPET_ROWS = range(180, 640, 10)
CARPET_MIN_RED = 150  # red pixels a row needs (x 700-1600) to count; cards cover the rest
CARPET_MIN_ROWS = 8
CARPET_EDGE_GOLD_SHARE = 0.3  # an unrolled edge is 0.9-1.0 gold; a roll's end 0.0


def carpet_rolled(hsv: np.ndarray) -> bool:
    red = (cv2.inRange(hsv, *CARPET_RED[0]) | cv2.inRange(hsv, *CARPET_RED[1])) > 0
    gold = cv2.inRange(hsv, *CARPET_EDGE_GOLD) > 0
    shares = []
    for y in CARPET_ROWS:
        xs = np.nonzero(red[y, 700:1600])[0]
        if len(xs) < CARPET_MIN_RED:
            continue
        end = 700 + int(xs.max())
        shares.append(float(gold[y, end + 2:end + 30].mean()) if end < 1570 else 0.0)
    return len(shares) >= CARPET_MIN_ROWS and float(np.median(shares)) < CARPET_EDGE_GOLD_SHARE


def _yellow_share(hsv: np.ndarray, contour: np.ndarray) -> float:
    x, y, w, h = cv2.boundingRect(contour)
    inside = np.zeros((h, w), np.uint8)
    cv2.drawContours(inside, [contour - (x, y)], -1, 255, -1)
    yellow = cv2.inRange(hsv[y:y + h, x:x + w], *WILD_YELLOW)
    return float(np.count_nonzero(yellow & inside)) / max(np.count_nonzero(inside), 1)


def _link_covers(objects: list[BoardObject], shape: tuple[int, int]) -> None:
    masks = []
    for item in objects:
        mask = _BoxMask.of(item.contour)
        if item.kind in ("bonus", "question"):
            mask = mask.grown(RIM_WIDTH)
        masks.append(mask)
    for n, item in enumerate(objects):
        if item.kind not in ("back", "bonus", "question", "wild"):
            continue
        if item.kind == "bonus" and item.area >= FULL_BONUS_AREA:
            # Nearly all of its face shows, so only a card overlapping its rim (not merely
            # near it) lies on top: live 2026-11-10, a Q♥ over a +5's corner on the carpet.
            item.covered_by = [
                m
                for m, other in enumerate(objects)
                if other.kind == "card" and other.read is not None and other.read.known and masks[n].touches(masks[m])
            ]
            item.covered_by += _pieces_on(n, objects, masks, masks[n].grown(TOUCH_MARGIN))
            continue
        grown = masks[n].grown(TOUCH_MARGIN)
        for m, other in enumerate(objects):
            if m == n or not grown.touches(masks[m]):
                continue
            # Among backs, whichever shows more of itself lies on top.
            if other.kind == "back" and (item.kind != "back" or other.area <= item.area * 1.08):
                continue
            if other.kind == "piece":
                continue
            item.covered_by.append(m)
        if item.kind in ("bonus", "question"):
            item.covered_by += [m for m in _pieces_on(n, objects, masks, grown) if m not in item.covered_by]
        # A card with nothing on top would be face-up, so an apparently free back
        # lies under one of the backs it touches.
        if item.kind == "back" and not item.covered_by:
            item.covered_by = [
                m
                for m, other in enumerate(objects)
                if m != n and other.kind == "back" and grown.touches(masks[m])
            ]
    # A bonus or "?" card showing less than its full face is under the backs it touches,
    # unless the back is the one cut short. A back on top shows its whole face; one
    # under the bonus loses part of it to the bonus. (20261109-023040: a +5 under two
    # backs; live 16:38: a +5 under four backs and a K♣, offered once the K♣ went;
    # throwaway 2026-11-23 02:42: a "?" with a back across its edge was taken as free.)
    for n, item in enumerate(objects):
        full = {"bonus": FULL_BONUS_AREA, "question": FULL_QUESTION_AREA}.get(item.kind)
        if full is None or item.area >= full:
            continue
        grown = masks[n].grown(TOUCH_MARGIN)
        for m, other in enumerate(objects):
            if other.kind != "back" or not grown.touches(masks[m]):
                continue
            cut_by_others = [k for k in other.covered_by if k != n]
            if other.area >= FULL_BACK_AREA or cut_by_others or not item.covered_by:
                if m not in item.covered_by:
                    item.covered_by.append(m)
                if n in other.covered_by:
                    other.covered_by.remove(n)


SEAM_SLACK = 3  # px the seam window may shift either way
SEAM_MARGIN = 0.05  # how much better one side must match to decide which card is on top
SEAM_GAP = 20  # max px between two bonus faces in a row that overlap at the rims


def _link_bonus_seams(objects: list[BoardObject], image: np.ndarray, left_on_top: np.ndarray,
                      arc_left_on_top: np.ndarray | None = None) -> None:
    """Order bonus cards laid in an overlapping row.

    Live 2026-11-10 19:51: eight +1 cards in a row, each under its neighbour nearer
    the 7♠ in the middle, and the outer ones were offered as free. At each seam only
    the top card's gold corner bracket shows in full, so the seam's top corner is
    matched against a left-on-top template and its mirror. If neither wins clearly,
    both cards are taken as covered.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    template = cv2.cvtColor(left_on_top, cv2.COLOR_BGR2GRAY).astype(np.float32)
    mirrored = np.ascontiguousarray(template[:, ::-1])
    th, tw = template.shape
    bonuses = [(n, cv2.boundingRect(o.contour)) for n, o in enumerate(objects) if o.kind == "bonus"]
    for a, ra in bonuses:
        for b, rb in bonuses:
            left, right = (a, ra), (b, rb)
            gap = rb[0] - (ra[0] + ra[2])
            if not (0 <= gap <= SEAM_GAP) or abs(ra[1] - rb[1]) > 10:
                continue
            mid = ra[0] + ra[2] + gap // 2
            top = min(ra[1], rb[1]) - 16
            y0, x0 = top - SEAM_SLACK, mid - tw // 2 - SEAM_SLACK
            window = gray[max(y0, 0) : y0 + th + 2 * SEAM_SLACK, max(x0, 0) : x0 + tw + 2 * SEAM_SLACK]
            if window.shape[0] < th or window.shape[1] < tw:
                continue
            on_left = float(cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED).max())
            on_right = float(cv2.matchTemplate(window, mirrored, cv2.TM_CCOEFF_NORMED).max())
            pairs = []
            if on_left >= on_right + SEAM_MARGIN:
                pairs = [(right[0], left[0])]
            elif on_right >= on_left + SEAM_MARGIN:
                pairs = [(left[0], right[0])]
            else:
                pairs = [(right[0], left[0]), (left[0], right[0])]
            for under, over in pairs:
                if over not in objects[under].covered_by:
                    objects[under].covered_by.append(over)
    if arc_left_on_top is not None:
        _link_tilted_seams(objects, gray, bonuses, arc_left_on_top)


ARC_TILT = 4.0  # degrees: a pair leaning more than this is checked as part of an arc
ARC_SLACK = 6  # px the arc seam window may shift either way
ARC_MIN_SCORE = 0.6  # below this neither side looks like a seam, so both count as covered


def _tilt(contour: np.ndarray) -> float:
    """Degrees a card leans from upright: 0 upright, positive with its bottom to the right."""
    box = cv2.boxPoints(cv2.minAreaRect(contour))
    side = max((box[(i + 1) % 4] - box[i] for i in range(4)), key=lambda e: float(np.hypot(*e)))
    if side[1] < 0:
        side = -side
    return float(np.degrees(np.arctan2(side[0], side[1])))


def _link_tilted_seams(objects: list[BoardObject], gray: np.ndarray, bonuses, template: np.ndarray) -> None:
    """Order bonus cards fanned in an arc, which the level-row check above skips.

    Live 2026-11-23 01:32 (throwaway): six +1 cards round a K♠ in an arc, tilted 10-30°
    and each under its neighbour nearer the K; their tops were up to 84 px apart, so no
    seam was checked and the outer ones read as free. Each tilted pair is turned upright
    about its middle. In an arc the cards overlap at the bottom, where the top card's gold
    bracket crosses the seam; that is matched against a left-on-top template and its
    mirror (cut from that frame's four seams). If neither wins clearly, both are covered.
    """
    th, tw = template.shape
    mirrored = np.ascontiguousarray(template[:, ::-1])
    for a, _ in bonuses:
        for b, _ in bonuses:
            oa, ob = objects[a], objects[b]
            if oa.center[0] >= ob.center[0]:
                continue
            ta, tb = _tilt(oa.contour), _tilt(ob.contour)
            if max(abs(ta), abs(tb)) <= ARC_TILT:
                continue  # level: the check above has it
            centre = (float(oa.center[0] + ob.center[0]) / 2, float(oa.center[1] + ob.center[1]) / 2)
            turn = cv2.getRotationMatrix2D(centre, -(ta + tb) / 2, 1.0)
            pa = cv2.transform(cv2.boxPoints(cv2.minAreaRect(oa.contour)).reshape(-1, 1, 2), turn).reshape(-1, 2)
            pb = cv2.transform(cv2.boxPoints(cv2.minAreaRect(ob.contour)).reshape(-1, 1, 2), turn).reshape(-1, 2)
            gap = pb[:, 0].min() - pa[:, 0].max()
            if not (0 <= gap <= SEAM_GAP) or abs(pa[:, 1].max() - pb[:, 1].max()) > 10:
                continue
            mid = int((pa[:, 0].max() + pb[:, 0].min()) / 2)
            bottom = int(max(pa[:, 1].max(), pb[:, 1].max()))
            y0 = bottom - th // 2 - 6 - ARC_SLACK
            x0 = mid - tw // 2 - ARC_SLACK
            h, w = th + 2 * ARC_SLACK, tw + 2 * ARC_SLACK
            shifted = turn.copy()  # turn the frame and keep only the window
            shifted[:, 2] -= (x0, y0)
            window = cv2.warpAffine(gray, shifted, (w, h))
            on_left = float(cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED).max())
            on_right = float(cv2.matchTemplate(window, mirrored, cv2.TM_CCOEFF_NORMED).max())
            if max(on_left, on_right) < ARC_MIN_SCORE or abs(on_left - on_right) < SEAM_MARGIN:
                pairs = [(a, b), (b, a)]
            elif on_left > on_right:
                pairs = [(b, a)]
            else:
                pairs = [(a, b)]
            for under, over in pairs:
                if over not in objects[under].covered_by:
                    objects[under].covered_by.append(over)


def _quality(read: CardRead) -> tuple:
    """Rank and suit read beats rank alone (a corner under the streak banner, read from the
    middle numeral) beats nothing; then the weaker score."""
    if read.known:
        return (2, min(read.rank_score, read.suit_score))
    return (1, read.rank_score) if read.rank is not None else (0, 0.0)


class BoardReader:
    def _best_refit(self, image, candidates, current):
        best = current
        for candidate in candidates:
            crop = straighten(image, candidate)
            read = self.cards.read(crop)
            if read.rank is not None and _quality(read) > _quality(best[2]):
                best = (candidate, crop, read)
        return best

    def __init__(self, cards: CardReader, bonus_dir: Path):
        self.cards = cards
        self.bonus = {
            int(p.stem.split("_")[1]): cv2.imread(str(p)) for p in Path(bonus_dir).glob("*.png")
        }
        self.seam = cv2.imread(str(Path(bonus_dir).parent / "seam" / "left_on_top.png"))
        arc = cv2.imread(str(Path(bonus_dir).parent / "seam" / "arc_left_on_top.png"), cv2.IMREAD_GRAYSCALE)
        self.arc_seam = None if arc is None else arc.astype(np.float32)
        corner = cv2.imread(str(Path(bonus_dir).parent / "puzzle" / "corner.png"))
        self.puzzle_corner = cv2.inRange(cv2.cvtColor(corner, cv2.COLOR_BGR2HSV), np.array(FRAME[0]), np.array(FRAME[1]))

    def read(self, image: np.ndarray) -> Board:
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        objects: list[BoardObject] = []
        waste = None
        for detection in find_cards(image):
            crop = straighten(image, detection)
            read = self.cards.read(crop)
            if not read.known:
                detection, crop, read = self._best_refit(image, _refits(detection), (detection, crop, read))
            if detection.center[1] >= BOARD_BOTTOM:
                if WASTE_X[0] <= detection.center[0] <= WASTE_X[1]:
                    waste = read
                continue
            contour = detection.corners.astype(np.int32).reshape(-1, 1, 2)
            objects.append(
                BoardObject("card", contour, detection.center, detection.area, read, None, runner_step(crop))
            )
        if waste is None or not waste.known:
            for face in _waste_faces(image):
                read = self.cards.read(straighten(image, face))
                if read.known:
                    waste = read
                    break
        read_cards = [o for o in objects if o.read is not None and o.read.known]
        known = [Detection(o.contour.reshape(4, 2).astype(np.float32), o.center, 0.0, o.area) for o in read_cards]
        rescued = []
        outlines = [Detection(o.contour.reshape(4, 2).astype(np.float32), o.center, 0.0, o.area) for o in objects]
        for candidate in _rescued_faces(image, known, outlines):
            crop = straighten(image, candidate)
            read = self.cards.read(crop)
            if read.known:
                rescued.append((candidate, crop, read))
        # The best read in each spot wins: a box cut short by shade can still read, with the
        # wrong suit (live 2026-12-06: a 4♣ beside the carpet roll as 4♠), next to a whole one.
        rescued.sort(key=lambda r: _quality(r[2]), reverse=True)
        for candidate, crop, read in rescued:
            x, y = candidate.center
            if any(np.hypot(x - o.center[0], y - o.center[1]) < 60 for o in objects if o.read and o.read.known):
                continue  # the other anchor of the same face already read
            # Replace an unread outline of the same card, if there was one.
            objects = [o for o in objects if not (o.read and not o.read.known and np.hypot(x - o.center[0], y - o.center[1]) < 60)]
            contour = candidate.corners.astype(np.int32).reshape(-1, 1, 2)
            objects.append(BoardObject("card", contour, candidate.center, candidate.area, read, None, runner_step(crop)))
        for contour in _contours(hsv, BLUE, MIN_PIECE_AREA):
            objects.append(BoardObject("back", contour, _center(contour), cv2.contourArea(contour)))
        puzzles = _find_puzzles(hsv, self.puzzle_corner) + [
            cv2.boundingRect(c)
            for c in _contours(hsv, FRAME, 20000, closing=9)
            if PUZZLE_SIDE[0] <= min(cv2.boundingRect(c)[2:]) and max(cv2.boundingRect(c)[2:]) <= PUZZLE_SIDE[1]
        ]
        for x, y, w, h in puzzles:
            # The square puzzle frame blocks the cards under it until it completes (3e).
            centre = (x + w / 2, y + h / 2)
            if all(np.hypot(centre[0] - o.center[0], centre[1] - o.center[1]) > 40 for o in objects if o.kind == "portrait"):
                contour = np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], np.int32).reshape(-1, 1, 2)
                objects.append(BoardObject("portrait", contour, centre, float(w * h)))
        for contour in _contours(hsv, PURPLE, 3000):
            rect = cv2.minAreaRect(contour)
            short, long = sorted(rect[1])
            area = cv2.contourArea(contour)
            cx, cy = rect[0]
            if long > MAX_BONUS_SIDE or any(x <= cx <= x + w and y <= cy <= y + h for x, y, w, h in puzzles):
                # Wider or taller than a bonus face, or inside the puzzle frame: live 00:22, the
                # purple strip left in a half-finished puzzle picture was read as a "+?" card.
                continue
            if area > 15500:
                # Bigger than any bonus face: the unfilled inside of a portrait (picked up
                # by its frame below), or a square puzzle frame (live 19:57, offered as "+?").
                continue
            if area >= FULL_BONUS_AREA and _glyph_share(hsv, contour) < MIN_GLYPH:
                # A whole face always shows its white "+N"; a half-filled portrait's purple
                # has none (live 2026-11-12 19:20: tapped twice as "+?" until ruled out).
                objects.append(BoardObject("portrait", contour, _center(contour), area))
                continue
            bonus = None
            if area >= FULL_BONUS_AREA:
                bonus = _read_bonus(_straighten_rect(image, contour), self.bonus)
            objects.append(BoardObject("bonus", contour, _center(contour), area, None, bonus))
        for contour in _contours(hsv, GREEN, 3000):
            objects.append(BoardObject("question", contour, _center(contour), cv2.contourArea(contour)))
        for contour in _contours(hsv, GOLD, 12000):
            area = cv2.contourArea(contour)
            short, long = sorted(cv2.minAreaRect(contour)[1])
            if area <= 24000 and area / max(short * long, 1) >= 0.75:
                objects.append(BoardObject("wild", contour, _center(contour), area))
        portraits = [c for c in _contours(hsv, PURPLE, 15500) if _is_portrait_shape(c, 1.3)]
        portraits += [c for c in _contours(hsv, FRAME, 20000, closing=9) if _is_portrait_shape(c, 1.2)]
        for contour in portraits:
            center = _center(contour)
            known = (o.center for o in objects if o.kind == "portrait")
            if all(np.hypot(center[0] - x, center[1] - y) > 40 for x, y in known):
                objects.append(BoardObject("portrait", contour, center, cv2.contourArea(contour)))
        for band in (ORANGE_TILE, YELLOW_TILE):
            for contour in _contours(hsv, band, 1500):
                area = cv2.contourArea(contour)
                hull = cv2.contourArea(cv2.convexHull(contour))
                if area <= 12000 and area / max(hull, 1) >= 0.8:
                    objects.append(BoardObject("piece", contour, _center(contour), area))
        _link_covers(objects, image.shape[:2])
        _link_bonus_seams(objects, image, self.seam, self.arc_seam)

        y0, y1, x0, x1 = STOCK_BOX
        region = hsv[y0:y1, x0:x1]
        count, wilds = _read_stock(cv2.inRange(region, *BLUE), cv2.inRange(region, *GOLD))
        gold, _ = cv2.findContours(cv2.inRange(hsv[y0:y1, WASTE_X[0]:WASTE_X[1]], *GOLD), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        waste_is_wild = waste is None and any(cv2.contourArea(c) >= 12000 for c in gold)
        return Board(objects, waste, waste_is_wild, count, wilds, _find_tiles(hsv, objects), carpet_rolled(hsv))
