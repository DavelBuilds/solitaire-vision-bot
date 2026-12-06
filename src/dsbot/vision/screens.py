"""Tell which screen a 1600x900 frame shows, and which taps that screen permits.

The classifier looks only at icons, colours and layout, never at text
(DESIGN.md 3b). It works from a few fixed anchors:

- top left: a gear on boards, a "?" on event pop-ups, a coin elsewhere;
- bottom right: the green LEVEL arrow on home (the WILD button is measured
  for the HUD reader but not needed to classify);
- a red close X anywhere in the top half, which every pop-up has.

Pop-ups dim everything behind them, so each anchor also records how bright
it is next to its template. A dimmed anchor means something is on top.

Safety (Rule 6): every class lists the buttons it permits. Anything not
recognised, and every pop-up with a close X (offers included), permits only
the close X or back. When in doubt the classifier says UNKNOWN or POPUP,
never a class with more permitted taps.
"""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import cv2
import numpy as np


@dataclass(frozen=True)
class Anchor:
    box: tuple[int, int, int, int]  # y0, y1, x0, x1 where the template was cut
    slack: int  # how far the search may move from the box


ANCHORS = {
    "gear": Anchor((35, 110, 40, 115), 15),
    "help": Anchor((35, 110, 40, 115), 15),
    "coin": Anchor((35, 115, 52, 132), 15),
    "level": Anchor((690, 870, 1390, 1590), 20),
    "wild": Anchor((640, 800, 1450, 1560), 20),
    "rewards": Anchor((95, 255, 395, 700), 25),  # "YOUR" of the YOUR REWARDS! title
    "collect_text": Anchor((822, 860, 672, 926), 25),  # "TAP TO COLLECT" once the chests open
    "continue_text": Anchor((824, 858, 660, 940), 25),  # "TAP TO CONTINUE" on info screens (Trivia Time, 2026-11-24)
    "continue_text_small": Anchor((808, 850, 662, 938), 25),  # "Tap to Continue", mixed case (Archers Tournament)
    "mega_hint": Anchor((350, 410, 1060, 1540), 30),  # "Play on Mega Mode to": the + tutorial (2026-11-14)
    "epic_hint": Anchor((350, 410, 1060, 1540), 30),  # "Play on Epic Mode to": the same tutorial at level 150 (live 2026-12-05 00:17)
    "free_round_hint": Anchor((350, 410, 1040, 1540), 30),  # "Play this round for free": tutorial step 2 (2026-11-15)
    "boost": Anchor((110, 190, 450, 1150), 25),  # "BOOST YOUR REWA" (tap to continue; live 2026-11-13)
    "daily_gifts": Anchor((30, 120, 600, 1000), 25),  # "DAILY GIFTS" title (live 2026-11-13 10:54)
    "scene_progress": Anchor((232, 266, 685, 918), 40),  # "SCENE PROGRESS" on the scene's task popup
    "star": Anchor((39, 123, 1244, 1325), 20),  # the star counter, top right (scene view, 2026-11-24)
    "loading_text": Anchor((838, 882, 1125, 1495), 25),  # "© Disney. © Disney/Pixar." on the loading splash (2026-12-04)
    "chef_title": Anchor((150, 215, 450, 1150), 30),  # "CHEF'S KITCHEN IS OPEN": the cooking event's intro, COOK! and no X (2026-12-06)
    "scene_hint": Anchor((495, 550, 145, 450), 40),  # "Let's bring this" (scene to life!): home's scene tutorial (2026-12-05)
    "close": Anchor((35, 109, 1490, 1564), 0),  # searched over CLOSE_AREA instead
}
CLOSE_AREA = (0, 450, 0, 1600)  # y0, y1, x0, x1
CLOSE_SCALES = (0.8, 0.85, 0.9, 0.95, 1.0, 1.05, 1.1, 1.2)
CLOSE_SIZE = (45, 95)  # side of a red blob that may be a close X
CLOSE_RED = [((0, 100, 140), (12, 255, 255)), ((165, 100, 140), (180, 255, 255))]

MATCH = 0.75  # template score for an anchor to count as present
BRIGHT = 0.85  # brightness ratio above which an anchor is not dimmed
CLOSE_MATCH = 0.80

# HSV bands
CURTAIN_RED = ((165, 140, 90), (180, 255, 255))
TABLE = ((5, 120, 150), (22, 255, 255))  # the orange wooden table
TABLE_AREA = (100, 690, 300, 1300)  # y0, y1, x0, x1: where cards would lie


class Screen(str, Enum):
    BOARD = "board"  # a level in play, HUD visible and not dimmed
    BOARD_DIALOG = "board_dialog"  # a dialog over a board with no close X (NEW ITEM, ARE YOU SURE?)
    HOME = "home"
    STAGE_SELECT = "stage_select"  # level popup with PLAY, over home
    WIN = "win"  # YOU DID IT!
    REWARDS = "rewards"  # YOUR REWARDS!, "tap to collect"/"tap to continue" (chests, scene rewards, info screens)
    POPUP = "popup"  # anything with a close X: offers, events, JOIN US!
    DAILY_GIFTS = "daily_gifts"  # the daily calendar; today's tile has a green DAY header
    CLAIM = "claim"  # a free gift with one green CLAIM button and no price (WELCOME BACK!, CHRISTMAS SPARK)
    SCENE_TASKS = "scene_tasks"  # the scene's task popup (spend stars on tasks); has a close X
    SCENE_VIEW = "scene_view"  # the scene with only the coin bar and star counter: back returns home
    TRANSITION = "transition"  # curtain, empty table: wait
    LOADING = "loading"  # the game's splash while it starts: wait, never back
    SCENE_HINT = "scene_hint"  # home dimmed, "Let's bring this scene to life!", the hand on SCENE
    CHEF_INTRO = "chef_intro"  # "CHEF'S KITCHEN IS OPEN": one green COOK! button, no close X
    UNKNOWN = "unknown"


# Rule 6: the buttons each screen permits. The names are for the orchestrator;
# where a button is found is the job of the HUD reader.
PERMITTED: dict[Screen, frozenset[str]] = {
    Screen.BOARD: frozenset({"card", "draw", "wild", "end_level"}),
    Screen.BOARD_DIALOG: frozenset({"play"}),
    Screen.HOME: frozenset({"collect", "level"}),
    # The multiplier: + only while the tutorial points at it, - only to come back to the base tier.
    Screen.STAGE_SELECT: frozenset({"play", "close", "tier_up", "tier_down"}),
    Screen.WIN: frozenset({"anywhere"}),
    Screen.REWARDS: frozenset({"anywhere"}),
    Screen.DAILY_GIFTS: frozenset({"day"}),
    Screen.CLAIM: frozenset({"claim"}),
    Screen.POPUP: frozenset({"close", "back"}),
    # Stars only, which are earned by playing, never bought: live 04:48, the game would not
    # go on until a task was done. The guard checks the star cost and balance.
    Screen.SCENE_TASKS: frozenset({"close", "back", "scene_task"}),
    Screen.SCENE_VIEW: frozenset({"back"}),
    Screen.TRANSITION: frozenset(),
    Screen.LOADING: frozenset(),
    # The tutorial dims everything but the SCENE button and takes no other tap (back did nothing).
    Screen.SCENE_HINT: frozenset({"scene"}),
    # The cooking event's intro has no X and back does not close it; COOK! costs nothing.
    Screen.CHEF_INTRO: frozenset({"cook"}),
    Screen.UNKNOWN: frozenset({"back"}),
}


@dataclass
class AnchorHit:
    score: float
    brightness: float  # patch mean over template mean
    at: tuple[int, int]  # centre of the best match

    @property
    def present(self) -> bool:
        return self.score >= MATCH

    @property
    def bright(self) -> bool:
        return self.present and self.brightness >= BRIGHT


@dataclass
class Classification:
    screen: Screen
    anchors: dict[str, AnchorHit]
    close: AnchorHit | None  # best red X, if any matched
    curtain: float  # share of curtain-red pixels over the whole frame
    curtain_sides: float  # the same, in the left and right strips only
    table: float  # share of bare table in TABLE_AREA
    claim: tuple[int, int, int, int] | None = None  # a lone green CLAIM button, y0, y1, x0, x1
    reasons: list[str] = field(default_factory=list)

    @property
    def permitted(self) -> frozenset[str]:
        return PERMITTED[self.screen]


def _gray(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _match(
    gray: np.ndarray,
    template: np.ndarray,
    area: tuple[int, int, int, int],
    mask: np.ndarray | None = None,
) -> AnchorHit:
    y0, y1, x0, x1 = area
    y0, x0 = max(y0, 0), max(x0, 0)
    region = gray[y0:y1, x0:x1]
    th, tw = template.shape
    if region.shape[0] < th or region.shape[1] < tw:
        return AnchorHit(0.0, 0.0, (0, 0))
    result = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED, mask=mask)
    result[~np.isfinite(result)] = -1  # flat patches under a mask give NaN or inf
    _, score, _, (x, y) = cv2.minMaxLoc(result)
    patch = region[y : y + th, x : x + tw]
    brightness = float(cv2.mean(patch, mask)[0]) / max(float(cv2.mean(template, mask)[0]), 1.0)
    return AnchorHit(float(score), brightness, (int(x0 + x + tw // 2), int(y0 + y + th // 2)))


class ScreenClassifier:
    def __init__(self, templates: dict[str, np.ndarray], masks: dict[str, np.ndarray],
                 coin_disc: np.ndarray | None = None):
        self.templates = {k: _gray(v) if v.ndim == 3 else v for k, v in templates.items()}
        self.masks = masks
        self.coin_disc = coin_disc  # a mask of the coin alone, tried as well as the whole template
        close, mask = self.templates["close"], masks["close"]
        self.close_scaled = [
            (
                cv2.resize(close, None, fx=s, fy=s, interpolation=cv2.INTER_AREA),
                cv2.resize(mask, None, fx=s, fy=s, interpolation=cv2.INTER_NEAREST),
            )
            for s in CLOSE_SCALES
        ]

    @classmethod
    def load(cls, directory: Path) -> "ScreenClassifier":
        templates = {name: cv2.imread(str(directory / f"{name}.png")) for name in ANCHORS}
        masks = {
            name: cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            for name in ANCHORS
            if (path := directory / f"{name}_mask.png").exists()
        }
        disc = directory / "coin_disc_mask.png"
        return cls(templates, masks, cv2.imread(str(disc), cv2.IMREAD_GRAYSCALE) if disc.exists() else None)

    def _close(self, gray: np.ndarray, hsv: np.ndarray) -> AnchorHit | None:
        """Template-match the close X only around red blobs of the right size."""
        y0, y1, x0, x1 = CLOSE_AREA
        region = hsv[y0:y1, x0:x1]
        red = cv2.bitwise_or(*(cv2.inRange(region, *band) for band in CLOSE_RED))
        count, _, stats, _ = cv2.connectedComponentsWithStats(red)
        lo, hi = CLOSE_SIZE
        best = None
        for bx, by, bw, bh, _ in stats[1:count]:
            if not (lo <= bw <= hi and lo <= bh <= hi and 0.75 <= bw / bh <= 1.33):
                continue
            pad = 12
            area = (y0 + by - pad, y0 + by + bh + pad, x0 + bx - pad, x0 + bx + bw + pad)
            for template, mask in self.close_scaled:
                hit = _match(gray, template, area, mask)
                if best is None or hit.score > best.score:
                    best = hit
        return best if best is not None and best.score >= CLOSE_MATCH else None

    def classify(self, image: np.ndarray) -> Classification:
        if image.shape[:2] != (900, 1600):
            image = cv2.resize(image, (1600, 900), interpolation=cv2.INTER_AREA)
        gray = _gray(image)
        anchors = {}
        for name, anchor in ANCHORS.items():
            if name == "close":
                continue
            y0, y1, x0, x1 = anchor.box
            s = anchor.slack
            area = (y0 - s, y1 + s, x0 - s, x1 + s)
            anchors[name] = _match(gray, self.templates[name], area, self.masks.get(name))
            if name == "coin" and self.coin_disc is not None:
                # The coin template has sky round it, and a cloud drifting behind the coin on
                # home pulled it under MATCH (live 2026-12-04: 3 level taps refused on plain home,
                # coin 0.61-0.73). The coin alone scores 0.96-1.0 there, but less on stage select,
                # whose coin is drawn ~10% bigger (0.69 vs 0.79 whole), so the better of the two.
                disc = _match(gray, self.templates[name], area, self.coin_disc)
                if disc.score > anchors[name].score:
                    anchors[name] = disc
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        close = self._close(gray, hsv)
        red = cv2.inRange(hsv, *CURTAIN_RED) > 0
        curtain = float(red.mean())
        curtain_sides = float(np.concatenate([red[:, :250], red[:, -250:]], axis=1).mean())
        y0, y1, x0, x1 = TABLE_AREA
        table = float((cv2.inRange(hsv[y0:y1, x0:x1], *TABLE) > 0).mean())

        result = Classification(Screen.UNKNOWN, anchors, close, curtain, curtain_sides, table, claim_button(image))
        result.screen = self._decide(result)
        return result

    @staticmethod
    def _decide(c: Classification) -> Screen:
        a = c.anchors
        why = c.reasons
        if a["loading_text"].present and not a["coin"].present:
            # Live 2026-12-04 01:06: the run started on the splash and pressed back twice.
            why.append("loading splash")
            return Screen.LOADING
        if a["chef_title"].present and c.close is None:
            # Live 2026-12-06 01:35 (throwaway) and 2026-11-24 04:05 (main, 27 min untouched).
            why.append("CHEF'S KITCHEN IS OPEN")
            return Screen.CHEF_INTRO
        if a["scene_hint"].present and c.close is None:
            # Live 2026-12-05 01:48: back did not dismiss it, and the run stopped.
            why.append("scene tutorial")
            return Screen.SCENE_HINT
        if c.close is not None:
            # Stage select is the one pop-up with a close X whose coin bar stays lit.
            # Its PLAY is permitted, so it also needs the home or board behind it dimmed.
            if a["coin"].bright and not a["level"].bright and not a["gear"].present:
                why.append("close X with a lit coin bar")
                return Screen.STAGE_SELECT
            if a["scene_progress"].present:
                why.append("close X and SCENE PROGRESS")
                return Screen.SCENE_TASKS
            why.append("close X")
            return Screen.POPUP
        if a["gear"].bright:
            # WILD is not required: its free-use badge and animations hide it.
            why.append("lit gear")
            return Screen.BOARD
        if a["coin"].bright and a["level"].bright:
            why.append("lit coin and LEVEL")
            return Screen.HOME
        if a["gear"].present:
            why.append("dimmed gear, no close X")
            return Screen.BOARD_DIALOG
        if a["coin"].bright and a["star"].bright and not a["level"].present:
            # Live 2026-11-24 01:44: after a scene task list closed, the main account sat on the
            # scene itself (coin bar and stars, no buttons) and Collector mode could not leave it.
            why.append("lit coin and star, no LEVEL")
            return Screen.SCENE_VIEW
        if a["daily_gifts"].present:
            # Live 2026-11-13 10:54: a new day's gift calendar stopped auto mode as unknown.
            why.append("DAILY GIFTS")
            return Screen.DAILY_GIFTS
        if c.claim is not None:
            # Live 2026-11-23: WELCOME BACK! and CHRISTMAS SPARK's free gift each stopped auto
            # mode as unknown. Any screen whose one big green button reads CLAIM is taken.
            why.append("green CLAIM")
            return Screen.CLAIM
        if a["boost"].present:
            # BOOST YOUR REWARDS, a tap-to-continue info screen after Daily Gifts.
            why.append("BOOST YOUR REWARDS")
            return Screen.REWARDS
        if a["continue_text"].present or a["continue_text_small"].present:
            # Live 2026-11-24 01:50: a Trivia Time intro ("TAP TO CONTINUE") held up the collector.
            why.append("TAP TO CONTINUE")
            return Screen.REWARDS
        if a["rewards"].present or a["collect_text"].present:
            # Live 2026-11-11 03:31: auto mode stopped here, since it was unknown. The title
            # goes once the chests open, leaving "TAP TO COLLECT" (0.97-1.0; 0.55 or less elsewhere).
            why.append("YOUR REWARDS! or TAP TO COLLECT")
            return Screen.REWARDS
        if c.curtain > 0.85:
            why.append("curtain")
            return Screen.TRANSITION
        nothing = not any(h.present for h in a.values())
        if c.curtain_sides > 0.6 and nothing:
            why.append("curtain at both sides")
            return Screen.WIN
        if c.table > 0.9 and nothing:
            why.append("empty table")
            return Screen.TRANSITION
        why.append("no rule matched")
        return Screen.UNKNOWN


DAY_AREA = (300, 800, 300, 1300)  # y0, y1, x0, x1: the calendar's tiles
# Today's header is green on some days and purple on others (DAY 3 green 2026-11-13, DAY 4
# purple 2026-11-14). The purple gift boxes are split by their ribbon into 85 px halves.
DAY_COLOURS = [((40, 120, 100), (80, 255, 255)), ((120, 120, 100), (160, 255, 255))]
DAY_HEADER = ((150, 240), (35, 70), 5000)  # width, height, min area of the green DAY N header


def daily_gift_tile(image: np.ndarray) -> tuple[int, int, int, int] | None:
    """Today's tile on DAILY GIFTS, as y0, y1, x0, x1: the coloured "DAY N" header and the gift
    below it. The ticks on days already taken are green too, but far smaller."""
    y0, y1, x0, x1 = DAY_AREA
    hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    (w0, w1), (h0, h1), min_area = DAY_HEADER
    found = []
    for band in DAY_COLOURS:
        n, _, stats, _ = cv2.connectedComponentsWithStats(cv2.inRange(hsv, *band))
        found += [s for s in stats[1:n] if w0 <= s[2] <= w1 and h0 <= s[3] <= h1 and s[4] >= min_area]
    if len(found) != 1:
        return None
    x, y, w, h, _ = found[0]
    return (int(y0 + y), int(y0 + y + 3 * h), int(x0 + x), int(x0 + x + w))


COOK_BUTTON = (693, 822, 657, 942)  # y0, y1, x0, x1: the green COOK! on the cooking event's intro
COOK_AT = (700, 757)  # left of the white word, where the button is green
CLAIM_AREA = (600, 880, 450, 1150)  # y0, y1, x0, x1: the lower middle, where a gift's button sits
CLAIM_SIZE = ((250, 400), (80, 160))  # width, height: 322 x 97 (WELCOME BACK!), 300 x 131 (CHRISTMAS SPARK)
GREEN_BUTTON = ((40, 120, 100), (80, 255, 255))
WHITE_TEXT = ((0, 0, 200), (180, 60, 255))
CLAIM_SCALES = (0.85, 0.9, 0.95, 1.0, 1.05, 1.1, 1.15, 1.2)
CLAIM_MATCH = 0.8  # the word CLAIM scores 0.93-1.0; green PLAY buttons 0.56 at most
_claim_word: np.ndarray | None = None


def _claim_template() -> np.ndarray:
    global _claim_word
    if _claim_word is None:
        path = Path(__file__).resolve().parents[3] / "templates" / "screens" / "claim_word.png"
        _claim_word = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    return _claim_word


def claim_word_score(image: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """How well the white text on a button matches the word CLAIM, over a few sizes."""
    y0, y1, x0, x1 = box
    text = cv2.inRange(cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV), *WHITE_TEXT)
    best = 0.0
    for scale in CLAIM_SCALES:
        word = cv2.resize(_claim_template(), None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        if word.shape[0] > text.shape[0] or word.shape[1] > text.shape[1]:
            continue
        best = max(best, cv2.minMaxLoc(cv2.matchTemplate(text, word, cv2.TM_CCOEFF_NORMED))[1])
    return best


def plus_hint(result) -> bool:
    """The stage popup's + tutorial ("Play on Mega Mode to" or "Play on Epic Mode to"): the
    game ignores PLAY until + is tapped."""
    return result.anchors["mega_hint"].present or result.anchors["epic_hint"].present


def claim_button(image: np.ndarray) -> tuple[int, int, int, int] | None:
    """A lone big green button reading CLAIM, as y0, y1, x0, x1. None if there is not exactly
    one green button of that size, or its text is not CLAIM (PLAY, a price, anything else)."""
    y0, y1, x0, x1 = CLAIM_AREA
    hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    n, _, stats, _ = cv2.connectedComponentsWithStats(cv2.inRange(hsv, *GREEN_BUTTON))
    (w0, w1), (h0, h1) = CLAIM_SIZE
    found = [
        (int(y0 + y), int(y0 + y + h), int(x0 + x), int(x0 + x + w))
        for x, y, w, h, area in stats[1:n]
        if w0 <= w <= w1 and h0 <= h <= h1 and area >= 0.6 * w * h
    ]
    if len(found) != 1 or claim_word_score(image, found[0]) < CLAIM_MATCH:
        return None
    return found[0]
