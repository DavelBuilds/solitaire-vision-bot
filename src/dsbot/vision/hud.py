"""Read the HUD: the board (coins, prices, free uses, END LEVEL, streak),
the home screen (coins, stars, level, COLLECT or the Next Bonus countdown)
and the stage popup (cost, free ticket, multiplier, PLAY).

Positions are for a 1600x900 frame (DESIGN.md 3b), and each reader expects
the screen class from dsbot.vision.screens to match. Every field reads
as None when it cannot be read with confidence. Callers must treat a None
price or balance as "do not spend" (Rule 5), and should read a settled frame:
coins, prices and the streak dots all animate.
"""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from dsbot.vision.digits import DARK, LIGHT, DigitReader, NumberRead, text_mask

BADGE_WHITE = ((0, 0, 190), (180, 90, 255))  # white digits on red badges and on the +N card


@dataclass(frozen=True)
class NumberField:
    box: tuple[int, int, int, int]  # y0, y1, x0, x1
    band: tuple
    max_height: int = 40
    opening: int = 0  # kernel size to strip thin outlines touching the digits


NUMBER_FIELDS = {
    "coins": NumberField((40, 110, 250, 455), DARK),
    "undo_price": NumberField((820, 890, 1000, 1180), LIGHT),
    "wild_price": NumberField((820, 890, 1400, 1600), LIGHT),
    # Only while the +N card shows. Its thin white outline runs into the digits (live 01:14:
    # "16,000" did not read), so the mask is opened to strip it.
    "draw_price": NumberField((820, 895, 640, 840), LIGHT, opening=3),
    "undo_free": NumberField((685, 742, 1112, 1170), BADGE_WHITE, 45),
    "wild_free": NumberField((630, 685, 1518, 1575), BADGE_WHITE, 45),
    "draw_free": NumberField((667, 725, 758, 817), BADGE_WHITE, 45),  # free +N bundles (live 00:41)
    "draw_count": NumberField((715, 810, 735, 795), BADGE_WHITE, 70),  # right of the "+"
    # Home screen
    "home_coins": NumberField((40, 115, 120, 320), DARK),
    "home_stars": NumberField((40, 115, 1320, 1440), DARK),
    "home_level": NumberField((760, 850, 1390, 1560), BADGE_WHITE, 60),
    "home_centre": NumberField((790, 870, 700, 920), BADGE_WHITE),  # countdown or COLLECT amount
    # Stage popup: right of the coin icon, so "cost" is not read
    "stage_cost": NumberField((780, 860, 805, 960), LIGHT),
}

BOARD_FIELDS = ("coins", "undo_price", "wild_price", "draw_price", "undo_free", "wild_free", "draw_free", "draw_count")

# y0, y1, x0, x1 of the things checked by colour.
UNDO_BUTTON = (700, 810, 1030, 1150)
WILD_BUTTON = (640, 800, 1450, 1560)
END_LEVEL = (790, 850, 335, 620)
DRAW_BADGE = (705, 830, 700, 795)  # the blue +N card
BADGES = {"undo_free": (685, 742, 1112, 1170), "wild_free": (630, 685, 1518, 1575), "draw_free": (667, 725, 758, 817)}

GREEN = ((40, 120, 100), (80, 255, 255))
GOLD = ((15, 120, 180), (35, 255, 255))
BLUE = ((100, 150, 150), (115, 255, 255))
RED = [((0, 150, 150), (8, 255, 255)), ((172, 150, 150), (180, 255, 255))]
PRESENT = 0.35  # share of a button box in its colour

# Home screen
HOME_CENTRE = (770, 880, 680, 930)  # COLLECT button or Next Bonus pill
PURPLE = ((135, 120, 120), (160, 255, 255))
PILL_BROWN = ((5, 60, 30), (25, 200, 110))

# Stage popup
STAGE_BUTTONS = (400, 760, 500, 1100)  # where the green PLAY / TRY AGAIN button may be
PLAY_GREEN = ((40, 150, 120), (80, 255, 255))
PLAY_MIN_AREA = 15000
RETRY_WHITE = 0.22  # share of white text inside the button; PLAY is lower, TRY AGAIN higher
TICKET_TAG = (780, 860, 650, 950)  # the purple FREE tag: left of "N left", or alone and centred (2026-11-14)
MULTIPLIER_PLUS = (640, 710, 1020, 1095)  # the blue + button, from level 185
SCENE_BUTTON = (700, 860, 40, 210)  # home's orange SCENE N button, bottom left (scene tutorial, 2026-12-05)
MULTIPLIER_MINUS = (640, 710, 505, 580)  # the - button: grey at the base tier, blue above it (assumed, as +)

# Streak tracker
STREAK_DOTS = (30, 80, 1060, 1345)
DOT_GRAY = ((0, 0, 70), (30, 90, 170))
DOT_BLUE = ((95, 120, 120), (120, 255, 255))
DOT_WIDTH = (24, 34)
DOT_AREA = (550, 850)
DOT_ROW_CENTRE = 1204  # x: the dots are always centred in the panel
DOT_CENTRE_SLACK = 7  # a dot missing at either end moves the centre by about 20
STREAK_REWARD = (0, 105, 1350, 1490)
REWARD_KINDS = ("draw", "wild", "coins")
REWARD_MATCH = 0.7
REWARD_SLACK = 10
REWARD_SCALES = (0.85, 0.92, 1.0)  # the icon pulses while idle


def _crop(image: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    y0, y1, x0, x1 = box
    return image[y0:y1, x0:x1]


def _share(image: np.ndarray, box, band) -> float:
    hsv = cv2.cvtColor(_crop(image, box), cv2.COLOR_BGR2HSV)
    bands = band if isinstance(band, list) else [band]
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for b in bands:
        mask |= cv2.inRange(hsv, *b)
    return float((mask > 0).mean())


def number_mask(image: np.ndarray, name: str) -> np.ndarray:
    spec = NUMBER_FIELDS[name]
    mask = text_mask(_crop(image, spec.box), spec.band)
    if spec.opening:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((spec.opening, spec.opening), np.uint8))
    return mask


@dataclass
class Button:
    present: bool
    price: int | None = None  # coins, None if absent or unreadable
    free: int | None = None  # red badge count; None when no badge shows


@dataclass
class Streak:
    dots: int
    filled: int
    reward: str | None  # "draw", "wild", "coins", or None when unreadable


@dataclass
class BoardHud:
    coins: int | None
    undo: Button
    wild: Button
    draw_offer: Button  # the "+N" badge, only once the draw pile is empty
    draw_count: int | None  # N on that badge
    end_level: bool
    streak: Streak | None  # None while the tracker is animating
    reads: dict[str, NumberRead] = field(default_factory=dict, repr=False)


@dataclass
class HomeHud:
    coins: int | None
    stars: int | None
    level: int | None
    collect_ready: bool  # the purple COLLECT button is showing
    collect_amount: int | None
    collect_at: tuple[int, int] | None  # centre of the COLLECT button
    next_bonus: int | None  # seconds until COLLECT, from the mm:ss countdown


@dataclass
class StagePopup:
    cost: int | None  # coins; 0 with a free ticket
    free_ticket: bool  # "FREE, N left" replaces the cost; N is in a thinner font and not read
    multiplier: bool  # the -/+ buttons are showing
    retry: bool | None  # TRY AGAIN instead of PLAY (the last attempt was given up)
    play_at: tuple[int, int] | None  # centre of the green button
    above_base: bool = False  # the - button is lit: a tier above the base is chosen


def _blob(image: np.ndarray, box, band, min_area: int):
    """Bounding box (x, y, w, h) in frame pixels of the largest blob in a colour, if big enough."""
    y0, y1, x0, x1 = box
    mask = cv2.inRange(cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV), *band)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return None
    best = max(stats[1:count], key=lambda st: st[4])
    if best[4] < min_area:
        return None
    x, y, w, h = (int(v) for v in best[:4])
    return x0 + x, y0 + y, w, h


def _countdown(text: str) -> int | None:
    """Seconds from the digits of m:ss or mm:ss (the colon is not read)."""
    if not text or "?" in text or not 3 <= len(text) <= 4:
        return None
    minutes, seconds = int(text[:-2]), int(text[-2:])
    return minutes * 60 + seconds if seconds < 60 else None


def read_streak_dots(image: np.ndarray) -> tuple[int, int] | None:
    """(dots, filled), or None unless every dot is a settled gray or blue disk."""
    hsv = cv2.cvtColor(_crop(image, STREAK_DOTS), cv2.COLOR_BGR2HSV)
    dots = []
    for filled, band in ((False, DOT_GRAY), (True, DOT_BLUE)):
        count, _, stats, _ = cv2.connectedComponentsWithStats(cv2.inRange(hsv, *band))
        for x, _, w, h, area in stats[1:count]:
            if area < 150:
                continue
            if not (DOT_WIDTH[0] <= w <= DOT_WIDTH[1] and DOT_WIDTH[0] <= h <= DOT_WIDTH[1]):
                return None  # a ring, glow or coin passing over
            if not (DOT_AREA[0] <= area <= DOT_AREA[1]):
                return None
            dots.append((int(x), filled))
    if not 3 <= len(dots) <= 8:
        return None
    dots.sort()
    x0 = STREAK_DOTS[2]
    centre = x0 + (dots[0][0] + dots[-1][0] + 30) / 2
    if abs(centre - DOT_ROW_CENTRE) > DOT_CENTRE_SLACK:
        return None  # a dot at one end is fading in or out
    steps = np.diff([x for x, _ in dots])
    if steps.size and (steps.min() < 35 or steps.max() > 50):
        return None  # a dot is missing or doubled
    flags = [f for _, f in dots]
    filled = sum(flags)
    if flags != [True] * filled + [False] * (len(flags) - filled):
        return None  # filled dots always come first
    return len(dots), filled


class HudReader:
    def __init__(self, digits: DigitReader, rewards: dict[str, np.ndarray]):
        self.digits = digits
        gray = {k: cv2.cvtColor(v, cv2.COLOR_BGR2GRAY) if v.ndim == 3 else v for k, v in rewards.items()}
        self.rewards = {
            k: [cv2.resize(t, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) for f in REWARD_SCALES]
            for k, t in gray.items()
        }

    @classmethod
    def load(cls, templates: Path) -> "HudReader":
        rewards = {k: cv2.imread(str(templates / "hud" / f"reward_{k}.png")) for k in REWARD_KINDS}
        return cls(DigitReader.load(templates / "digits"), rewards)

    def number(self, image: np.ndarray, name: str) -> NumberRead:
        return self.digits.read(number_mask(image, name), NUMBER_FIELDS[name].max_height)

    def streak_reward(self, image: np.ndarray) -> str | None:
        y0, y1, x0, x1 = STREAK_REWARD
        s = REWARD_SLACK
        region = cv2.cvtColor(image[max(0, y0 - s) : y1 + s, x0 - s : x1 + s], cv2.COLOR_BGR2GRAY)
        scores = {}
        for kind, templates in self.rewards.items():
            scores[kind] = max(float(cv2.matchTemplate(region, t, cv2.TM_CCOEFF_NORMED).max()) for t in templates)
        kind = max(scores, key=scores.get)
        return kind if scores[kind] >= REWARD_MATCH else None

    def read_home(self, image: np.ndarray) -> HomeHud:
        centre = self.number(image, "home_centre")
        collect = _blob(image, HOME_CENTRE, PURPLE, 6000)
        pill = _share(image, HOME_CENTRE, PILL_BROWN) > 0.3
        ready = collect is not None and not pill
        at = None
        if ready:
            x, y, w, h = collect
            at = (x + w // 2, y + h // 2)
        return HomeHud(
            coins=self.number(image, "home_coins").value,
            stars=self.number(image, "home_stars").value,
            level=self.number(image, "home_level").value,
            collect_ready=ready,
            collect_amount=centre.value if ready else None,
            collect_at=at,
            next_bonus=_countdown(centre.text) if pill and collect is None else None,
        )

    def read_stage(self, image: np.ndarray) -> StagePopup:
        ticket = _blob(image, TICKET_TAG, PURPLE, 600) is not None
        button = _blob(image, STAGE_BUTTONS, PLAY_GREEN, PLAY_MIN_AREA)
        retry, at = None, None
        if button is not None:
            x, y, w, h = button
            at = (x + w // 2, y + h // 2)
            inner = (y + 20, y + h - 20, x + 25, x + w - 25)
            retry = _share(image, inner, ((0, 0, 200), (180, 70, 255))) > RETRY_WHITE
        return StagePopup(
            cost=0 if ticket else self.number(image, "stage_cost").value,
            free_ticket=ticket,
            multiplier=_share(image, MULTIPLIER_PLUS, BLUE) > 0.5,
            above_base=_share(image, MULTIPLIER_MINUS, BLUE) > 0.5,
            retry=retry,
            play_at=at,
        )

    def read(self, image: np.ndarray) -> BoardHud:
        reads = {name: self.number(image, name) for name in BOARD_FIELDS}

        def badge(name: str) -> int | None:
            return reads[name].value if _share(image, BADGES[name], RED) > 0.25 else None

        undo = Button(_share(image, UNDO_BUTTON, GREEN) > PRESENT)
        if undo.present:
            undo.price, undo.free = reads["undo_price"].value, badge("undo_free")
        wild = Button(_share(image, WILD_BUTTON, GOLD) > PRESENT)
        if wild.present:
            wild.price, wild.free = reads["wild_price"].value, badge("wild_free")
        offer = Button(_share(image, DRAW_BADGE, BLUE) > 0.25 and reads["draw_count"].value is not None)
        count = None
        if offer.present:
            offer.price, offer.free, count = reads["draw_price"].value, badge("draw_free"), reads["draw_count"].value

        dots = read_streak_dots(image)
        streak = None if dots is None else Streak(*dots, self.streak_reward(image))
        return BoardHud(
            coins=reads["coins"].value,
            undo=undo,
            wild=wild,
            draw_offer=offer,
            draw_count=count,
            end_level=_share(image, END_LEVEL, RED) > PRESENT,
            streak=streak,
            reads=reads,
        )
