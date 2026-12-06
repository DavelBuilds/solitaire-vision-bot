"""The safety layer: every tap and back press goes through `Guard` (DESIGN.md 3b, Rules 1-8).

`AdbDevice` refuses to tap unless the guard calls it, so nothing else in the
code can tap by accident. Before each tap the guard:

1. stops if the stop file exists (`runs/STOP`), or taps come too fast;
2. checks the device (Rule 8): taps only on the allowed instances, found by
   name in BlueStacks' config since a port can change. A protected instance
   (`protect` in dsbot.toml: here App Player 1, any of its ports, and 5565) allows only COLLECT on the home
   screen when the policy turns Collector mode on, and the close X on a pop-up or
   scene task list when it also turns on closing (`main_close`), and the floor of a
   tap-to-continue or rewards screen when it turns on `main_continue`;
3. takes a fresh screenshot and classifies it (Rule 6). The screen must be the
   one the caller expects, and the button must be on that screen's permitted
   list. Pop-ups, offers and unknown screens permit only the close X or back
   (Rules 1 and 3); home permits only COLLECT and the level button (Rule 7);
4. checks the tap lands on that button as it shows now: a free card on the
   board, the close X where it was found, the green PLAY, the purple COLLECT;
5. allows END LEVEL and GIVE UP only on the deliberate exit path (Rule 2);
6. never taps undo, and for anything with a coin cost reads the price and the
   balance from the same screenshot. It taps only if the balance covers it,
   leaves the reserve, and stays under the level and session caps (Rules 4, 5).
   Free uses (a red badge) cost nothing.

Every decision, allowed or refused, is logged with its screenshot.
"""

import json
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from dsbot import config
from dsbot.device import adb
from dsbot.vision.board import STOCK_BOX, BoardReader
from dsbot.vision.hud import DRAW_BADGE, END_LEVEL, MULTIPLIER_MINUS, MULTIPLIER_PLUS, SCENE_BUTTON, WILD_BUTTON, HudReader
from dsbot.vision.screens import ANCHORS, COOK_BUTTON, PERMITTED, Screen, ScreenClassifier, claim_button, daily_gift_tile, plus_hint

THROWAWAY = "127.0.0.1:5555"  # the throwaway's usual port ("BlueStacks App Player", instance Pie64)
# Pop-ups the main account may close: not the stage popup, which you open yourself.
MAIN_CLOSABLE = frozenset({Screen.POPUP, Screen.SCENE_TASKS})
MAIN = "127.0.0.1:5565"  # a sample protected serial for the tests; protection comes only from `protect`


def instance_serials(conf: Path | None = None) -> dict[str, set[str]]:
    """Each BlueStacks instance's ADB serials, set and current, from its config.

    BlueStacks moves ports between restarts (2026-11-11: the throwaway came up on
    5556 with 5555 offline), so Rule 8 goes by instance, not by a fixed port.
    """
    return {i.name: set(i.serials) for i in config.instances(conf or config.load().bluestacks_conf)}


def main_serials(conf: Path | None = None, settings: config.Settings | None = None) -> frozenset[str]:
    """The protected instances' serials (`protect` in dsbot.toml): the main account here."""
    settings = settings or config.load()
    return config.serials_of(settings.protect, conf or settings.bluestacks_conf)


def throwaway_serials(conf: Path | None = None, settings: config.Settings | None = None) -> frozenset[str]:
    """The serials Auto mode may play on (`throwaway` in dsbot.toml), never a protected one.
    With no throwaway set there are none, so Auto mode will not start."""
    settings = settings or config.load()
    if not settings.throwaway:
        return frozenset()
    conf = conf or settings.bluestacks_conf
    return config.serials_of([settings.throwaway], conf) - main_serials(conf, settings)


PRICED = {"wild", "buy_draws", "play_stage"}
EXIT_ONLY = {"end_level", "give_up"}  # Rule 2

# Where each button may be tapped, as y0, y1, x0, x1 at 1600x900.
LEVEL_BUTTON = ANCHORS["level"].box
DIALOG_GIVE_UP = (630, 725, 500, 775)  # ARE YOU SURE?: red GIVE UP, centre about (636, 676)
DIALOG_AREA = (550, 820, 400, 1200)  # y0, y1, x0, x1: where a board dialog's green PLAY sits
DIALOG_PLAY_SIZE = ((240, 330), (105, 155))  # width, height: 280-284 x 129-132 on NEW ITEM!, NEW CARD!, ARE YOU SURE?
WIN_FLOOR = (720, 880, 500, 1100)  # empty floor under the rewards on YOU DID IT!
NEAR = 40  # px a tap may be from a button centre found on screen

RED = [((0, 150, 120), (8, 255, 255)), ((172, 150, 120), (180, 255, 255))]
GREEN = [((40, 120, 100), (80, 255, 255))]
PURPLE = [((125, 90, 70), (155, 255, 255))]
ORANGE = [((5, 150, 150), (26, 255, 255))]  # home's SCENE button
MIN_COLOUR = 0.5  # share of the 81 px square round the tap in the button's colour
COLOUR_PATCH = 40  # white text covers a button's centre: 0.63-0.74 here on the button, 0 off it


SCENE_TASK_AREA = (400, 780, 940, 1240)  # y0, y1, x0, x1: where the task rows' buttons sit
SCENE_TASK_SIZE = ((170, 240), (75, 115))  # width, height of a green star-cost button (about 206 x 95)


def scene_task_buttons(image: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Green star-cost buttons on the scene's task popup, as y0, y1, x0, x1, top first."""
    y0, y1, x0, x1 = SCENE_TASK_AREA
    hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for lo, hi in GREEN:
        mask |= cv2.inRange(hsv, np.array(lo), np.array(hi))
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    (wlo, whi), (hlo, hhi) = SCENE_TASK_SIZE
    found = []
    for x, y, w, h, area in stats[1:count]:
        if wlo <= w <= whi and hlo <= h <= hhi and area >= 0.6 * w * h:
            found.append((int(y0 + y), int(y0 + y + h), int(x0 + x), int(x0 + x + w)))
    return sorted(found)


def dialog_play_button(image: np.ndarray) -> tuple[int, int, int, int] | None:
    """The green PLAY on a dialog over the board, as y0, y1, x0, x1. It is centred on NEW ITEM!
    and NEW CARD! (about (800, 712)) and right of centre on ARE YOU SURE? (about (972, 682))."""
    y0, y1, x0, x1 = DIALOG_AREA
    hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for lo, hi in GREEN:
        mask |= cv2.inRange(hsv, np.array(lo), np.array(hi))
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    (wlo, whi), (hlo, hhi) = DIALOG_PLAY_SIZE
    found = [
        (int(y0 + y), int(y0 + y + h), int(x0 + x), int(x0 + x + w))
        for x, y, w, h, area in stats[1:count]
        if wlo <= w <= whi and hlo <= h <= hhi and area >= 0.6 * w * h
    ]
    return found[0] if len(found) == 1 else None  # two candidates: not a dialog it knows


def task_cost(huds: HudReader, image: np.ndarray, button: tuple[int, int, int, int]) -> int | None:
    """The star cost printed right of the star on a task button."""
    from dsbot.vision.digits import text_mask
    from dsbot.vision.hud import BADGE_WHITE

    y0, y1, x0, x1 = button
    crop = image[y0 + 16 : y1 - 16, x0 + (x1 - x0) // 2 : x1 - 10]
    return huds.digits.read(text_mask(crop, BADGE_WHITE), 60).value


class Refused(Exception):
    """A tap the guard would not make. The reason is the message."""


@dataclass(frozen=True)
class Tap:
    button: str  # a name from PERMITTED, or give_up, buy_draws, play_stage
    at: tuple[int, int]
    screen: Screen  # the screen the caller believes is showing
    price: int | None = None  # coins the caller expects it to cost, if it checked


@dataclass
class Policy:
    serials: frozenset[str] = field(default_factory=throwaway_serials)
    main: frozenset[str] = field(default_factory=main_serials)
    main_collect: bool = False  # Collector mode on the main account; needs your go-ahead (5.9)
    main_close: bool = False  # also the close X on pop-ups there (Collector --close-popups)
    main_continue: bool = False  # also the floor of a tap-to-continue screen there (Collector --tap-continue)
    main_back: bool = False  # also back on the scene view there, to return home (Collector --scene-back)
    only: frozenset[str] | None = None  # if set, the only buttons it may tap (Collector: {"collect"}); no back
    reserve: int = 0  # coins that must be left after any spend (5.7)
    max_spend_level: int | None = 0  # coins per level for wilds and draws; 0 buys nothing
    max_spend_session: int | None = 0
    min_interval: float = 0.4  # seconds between taps
    max_per_minute: int = 60
    max_restarts: int = 0  # game restarts allowed in a run, throwaway only (0: none)
    stop_file: Path = Path(__file__).resolve().parents[2] / "runs" / "STOP"


@dataclass
class Spend:
    level: int = 0
    session: int = 0
    log: list[dict] = field(default_factory=list)


def _share(image: np.ndarray, box: tuple[int, int, int, int], bands) -> float:
    y0, y1, x0, x1 = box
    hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for lo, hi in bands:
        mask |= cv2.inRange(hsv, np.array(lo), np.array(hi))
    return float(mask.mean()) / 255 if mask.size else 0.0


def _patch(at: tuple[int, int], r: int = COLOUR_PATCH) -> tuple[int, int, int, int]:
    x, y = at
    return (max(y - r, 0), y + r + 1, max(x - r, 0), x + r + 1)


def _inside(at: tuple[int, int], box: tuple[int, int, int, int]) -> bool:
    y0, y1, x0, x1 = box
    return y0 <= at[1] <= y1 and x0 <= at[0] <= x1


def _near(at: tuple[int, int], centre: tuple[float, float] | None) -> bool:
    return centre is not None and abs(at[0] - centre[0]) <= NEAR and abs(at[1] - centre[1]) <= NEAR


class Guard:
    def __init__(
        self,
        device: "adb.AdbDevice",
        screens: ScreenClassifier,
        huds: HudReader,
        boards: BoardReader,
        policy: Policy = Policy(),
        log_dir: Path | None = None,
        clock=time.monotonic,
    ):
        self.device, self.screens, self.huds, self.boards = device, screens, huds, boards
        self.policy = policy
        self.clock = clock
        self.spend = Spend()
        self.recent: deque[float] = deque()
        self.restarts = 0
        self.raised = False  # a + was tapped and no - since: PLAY is refused
        self.log_dir = log_dir
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)

    # ---- public -----------------------------------------------------------------------------

    def new_level(self) -> None:
        self.spend.level = 0

    def tap(self, tap: Tap, exit_path: bool = False) -> np.ndarray:
        """Check the tap against the rules and make it. Returns the screenshot it was checked
        on. Raises Refused, having tapped nothing, if any rule fails."""
        image = None
        try:
            self._device_rule(tap.button, tap.screen)
            self._pace()
            image = self.device.screenshot()
            cost = self._check(tap, image, exit_path)
        except Refused as refusal:
            self._log("refused", tap, image, str(refusal))
            raise
        self.device._guarded_tap(tap.at[0], tap.at[1], _TOKEN)
        self.recent.append(self.clock())
        if tap.button in ("tier_up", "tier_down", "play_stage"):
            # After a +, PLAY waits for a -, whatever the - button looks like (except the
            # tutorial's free round, after which the next popup gets its - first).
            self.raised = tap.button == "tier_up" or (tap.button == "play_stage" and self.raised)
        if cost:
            self.spend.level += cost
            self.spend.session += cost
        self._log("tapped", tap, image, f"cost {cost}" if cost else "")
        return image

    def back(self) -> None:
        """Press back, which only pop-ups and unknown screens permit (Rules 1, 3 and 6)."""
        tap = Tap("back", (0, 0), Screen.UNKNOWN)
        image = None
        try:
            self._device_rule("back", None, before_look=True)
            self._pace()
            image = self.device.screenshot()
            screen = self.screens.classify(image).screen
            self._device_rule("back", screen)
            if "back" not in PERMITTED[screen]:
                raise Refused(f"back is not permitted on {screen.value}")
        except Refused as refusal:
            self._log("refused", tap, image, str(refusal))
            raise
        self.device._guarded_back(_TOKEN)
        self.recent.append(self.clock())
        self._log("back", tap, image, "")

    def restart_app(self, why: str) -> None:
        """Force-stop and relaunch the game: for a game that has stopped taking taps (live
        2026-11-12 18:42, home ignored the level button until restarted). Throwaway only,
        never in a mode limited to some buttons, and at most `max_restarts` times."""
        tap = Tap("restart", (0, 0), Screen.UNKNOWN)
        try:
            if self.policy.stop_file.exists():
                raise Refused(f"stop file {self.policy.stop_file} exists")
            serial = self.device.serial
            if serial in self.policy.main:
                raise Refused(f"{serial} is protected: the game is never restarted there")
            if serial not in self.policy.serials:
                raise Refused(f"{serial} is not an allowed device")
            if self.policy.only is not None:
                raise Refused("restart is not allowed in this mode")
            if self.restarts >= self.policy.max_restarts:
                raise Refused(f"{self.policy.max_restarts} restarts allowed, all used")
        except Refused as refusal:
            self._log("refused", tap, None, str(refusal))
            raise
        self.device._guarded_restart(_TOKEN)
        self.restarts += 1
        self.recent.append(self.clock())
        self._log("restarted", tap, None, why)

    # ---- the rules --------------------------------------------------------------------------

    def _device_rule(self, button: str, screen: Screen | None, before_look: bool = False) -> None:
        """`before_look`: a first check before the screenshot; on the main account a back then
        waits for the screen to be known (only the scene view may allow it)."""
        if self.policy.stop_file.exists():
            raise Refused(f"stop file {self.policy.stop_file} exists")
        if self.policy.only is not None and button not in self.policy.only:
            raise Refused(f"{button} is not allowed in this mode (only {', '.join(sorted(self.policy.only))})")
        serial = self.device.serial
        if serial in self.policy.main:
            # Rule 8: the main account is record-only, apart from Collector's COLLECT tap and,
            # if turned on, its close X on pop-ups (where the X is checked as anywhere else).
            if self.policy.main_collect and button == "collect" and screen is Screen.HOME:
                return
            if self.policy.main_close and button == "close" and screen in MAIN_CLOSABLE:
                return
            if self.policy.main_continue and button == "anywhere" and screen is Screen.REWARDS:
                return
            if self.policy.main_back and button == "back" and (before_look or screen is Screen.SCENE_VIEW):
                return
            raise Refused(f"{serial} is protected (dsbot.toml): only COLLECT (and the pop-up X, tap to continue or scene back, if allowed) in Collector mode")
        if serial not in self.policy.serials:
            raise Refused(f"{serial} is not an allowed device")

    def _pace(self) -> None:
        now = self.clock()
        while self.recent and now - self.recent[0] > 60:
            self.recent.popleft()
        if self.recent and now - self.recent[-1] < self.policy.min_interval:
            raise Refused("taps too close together")
        if len(self.recent) >= self.policy.max_per_minute:
            raise Refused(f"more than {self.policy.max_per_minute} taps in a minute")

    def _check(self, tap: Tap, image: np.ndarray, exit_path: bool) -> int:
        """Rules 2 and 4-7 on a fresh screenshot. Returns the coins the tap will spend."""
        result = self.screens.classify(image)
        screen = result.screen
        if screen is not tap.screen:
            raise Refused(f"expected {tap.screen.value}, the screen is {screen.value}")
        permitted = set(PERMITTED[screen])
        if screen is Screen.BOARD:
            permitted.add("buy_draws")
        if screen is Screen.BOARD_DIALOG and exit_path:
            permitted.add("give_up")
        if screen is Screen.STAGE_SELECT:
            permitted.add("play_stage")
            permitted.discard("play")
        if tap.button == "undo":
            raise Refused("undo is never used (Rule 4)")
        if tap.button not in permitted:
            raise Refused(f"{tap.button} is not permitted on {screen.value}")
        if tap.button in EXIT_ONLY and not exit_path:
            raise Refused(f"{tap.button} only on the exit path (Rule 2)")
        if not (0 <= tap.at[0] < image.shape[1] and 0 <= tap.at[1] < image.shape[0]):
            raise Refused(f"{tap.at} is off the screen")

        if screen is Screen.BOARD:
            return self._board(tap, image)
        if tap.button == "close":
            if result.close is None or not _near(tap.at, result.close.at):
                raise Refused(f"no close X at {tap.at}")
            return 0
        if tap.button == "collect":
            home = self.huds.read_home(image)
            if not home.collect_ready or not _near(tap.at, home.collect_at):
                raise Refused(f"no COLLECT button at {tap.at}")
            if _share(image, _patch(tap.at), PURPLE) < MIN_COLOUR:
                raise Refused("the COLLECT tap point is not on the purple button")
            return 0
        if tap.button == "day":
            tile = daily_gift_tile(image)
            if tile is None or not _inside(tap.at, tile):
                raise Refused(f"{tap.at} is not on today's daily gift")
            return 0
        if tap.button == "cook":
            if not _inside(tap.at, COOK_BUTTON) or _share(image, _patch(tap.at), GREEN) < MIN_COLOUR:
                raise Refused(f"{tap.at} is not on the green COOK!")
            return 0
        if tap.button == "claim":
            box = claim_button(image)
            if box is None or not _inside(tap.at, box) or _share(image, _patch(tap.at), GREEN) < MIN_COLOUR:
                raise Refused(f"{tap.at} is not on the green CLAIM")
            return 0
        if tap.button == "level":
            if not _inside(tap.at, LEVEL_BUTTON):
                raise Refused(f"{tap.at} is not on the level button")
            return 0
        if tap.button == "play_stage":
            return self._stage(tap, image, result)
        if tap.button in ("tier_up", "tier_down"):
            return self._tier(tap, image, result)
        if tap.button in ("play", "give_up"):
            if tap.button == "play":
                box, colour = dialog_play_button(image), GREEN
            else:
                box, colour = DIALOG_GIVE_UP, RED
            if box is None or not _inside(tap.at, box) or _share(image, _patch(tap.at), colour) < MIN_COLOUR:
                raise Refused(f"{tap.at} is not on the dialog's {tap.button.upper().replace('_', ' ')}")
            return 0
        if tap.button == "scene":
            if not _inside(tap.at, SCENE_BUTTON) or _share(image, _patch(tap.at), ORANGE) < MIN_COLOUR:
                raise Refused(f"{tap.at} is not on the SCENE button")
            return 0
        if tap.button == "scene_task":
            return self._scene_task(tap, image)
        if tap.button == "anywhere":
            if not _inside(tap.at, WIN_FLOOR):
                raise Refused(f"{tap.at} is outside the empty floor of the win screen")
            return 0
        raise Refused(f"no check for {tap.button}")  # never tap something unchecked

    def _board(self, tap: Tap, image: np.ndarray) -> int:
        hud = self.huds.read(image)
        if tap.button == "card":
            board = self.boards.read(image)
            for obj in board.objects:
                if obj.kind not in ("card", "bonus", "wild", "question") or obj.covered_by:
                    continue
                if cv2.pointPolygonTest(obj.contour, (float(tap.at[0]), float(tap.at[1])), False) >= 0:
                    return 0
            raise Refused(f"no free card at {tap.at}")
        if tap.button == "draw":
            if hud.draw_offer.present or hud.end_level:
                raise Refused("the pile is empty: the +N card there is a buy")
            if not _inside(tap.at, STOCK_BOX) or not self.boards.read(image).stock_count:
                raise Refused(f"no draw pile at {tap.at}")
            return 0
        if tap.button == "end_level":
            if not hud.end_level or not _inside(tap.at, END_LEVEL):
                raise Refused(f"no END LEVEL at {tap.at}")
            return 0
        if tap.button == "wild":
            if not hud.wild.present or not _inside(tap.at, WILD_BUTTON):
                raise Refused(f"no wild button at {tap.at}")
            return self._afford(0 if hud.wild.free else hud.wild.price, hud.coins, tap.price, "wild")
        if tap.button == "buy_draws":
            if not hud.draw_offer.present or not _inside(tap.at, DRAW_BADGE):
                raise Refused(f"no +N offer at {tap.at}")
            price = 0 if hud.draw_offer.free else hud.draw_offer.price
            return self._afford(price, hud.coins, tap.price, "+N draws")
        raise Refused(f"no check for {tap.button}")

    def _stage(self, tap: Tap, image: np.ndarray, result) -> int:
        stage = self.huds.read_stage(image)
        if stage.retry is None or not _near(tap.at, stage.play_at):
            raise Refused(f"no PLAY button at {tap.at}")
        if result.anchors["free_round_hint"].present:
            # The Mega Mode tutorial's second step: "Play this round for free with higher
            # rewards", hand on PLAY; the game ignores - until then and the cost line shows
            # placeholders (live 2026-11-15 09:02). The game's own word that it is free.
            if tap.price not in (None, 0):
                raise Refused(f"the tutorial round is free, not {tap.price:,}")
            return 0
        if stage.cost is None:
            raise Refused("stage cost unreadable")
        if stage.above_base or self.raised:
            raise Refused("a tier above the base is chosen: only the base tier is played")
        coins = self.huds.read_home(image).coins
        # The entry is not in-level spending, so only the balance limits it (Rule 5).
        if stage.cost and (coins is None or coins < stage.cost):
            raise Refused(f"the stage costs {stage.cost:,} and the balance is {coins}")
        if tap.price is not None and tap.price != stage.cost:
            raise Refused(f"the stage costs {stage.cost:,}, not the {tap.price:,} expected")
        return 0

    def _tier(self, tap: Tap, image: np.ndarray, result) -> int:
        """The multiplier buttons cost nothing by themselves; PLAY above the base is refused.
        + only while the game's tutorial hand points at it (it ignores PLAY until then, live
        2026-11-14 18:31); - only when a tier above the base is chosen."""
        stage = self.huds.read_stage(image)
        if tap.button == "tier_up":
            if not plus_hint(result):
                raise Refused("+ only while the Mega or Epic Mode tutorial points at it")
            box, lit = MULTIPLIER_PLUS, stage.multiplier
        else:
            if not (stage.above_base or self.raised):
                raise Refused("- only when a tier above the base is chosen")
            box, lit = MULTIPLIER_MINUS, True
        if not lit or not _inside(tap.at, box):
            raise Refused(f"{tap.at} is not on the {'+' if tap.button == 'tier_up' else '-'} button")
        return 0

    def _scene_task(self, tap: Tap, image: np.ndarray) -> int:
        """A green star-cost button on the scene's task popup, paid in stars (never coins)."""
        button = next((b for b in scene_task_buttons(image) if _inside(tap.at, b)), None)
        if button is None:
            raise Refused(f"no green scene-task button at {tap.at}")
        cost = self._task_cost(image, button)
        stars = self.huds.read_home(image).stars
        if cost is None or stars is None:
            raise Refused("the task's star cost or the star balance is unreadable")
        if cost > stars:
            raise Refused(f"the task costs {cost} stars and there are {stars}")
        if tap.price is not None and tap.price != cost:
            raise Refused(f"the task costs {cost} stars, not the {tap.price} expected")
        return 0  # no coins

    def _task_cost(self, image: np.ndarray, button: tuple[int, int, int, int]) -> int | None:
        return task_cost(self.huds, image, button)

    def _afford(self, price: int | None, coins: int | None, expected: int | None, what: str) -> int:
        """Rules 4 and 5 for a coin-priced button. Returns what it will cost."""
        if price is None:
            raise Refused(f"the {what} price is unreadable")
        if price == 0:
            return 0
        if expected is not None and expected != price:
            raise Refused(f"the {what} costs {price:,}, not the {expected:,} expected")
        if coins is None:
            raise Refused("the coin balance is unreadable")
        if coins - price < self.policy.reserve:
            raise Refused(f"the {what} ({price:,}) would leave {coins - price:,}, under the {self.policy.reserve:,} reserve")
        cap = self.policy.max_spend_level
        if cap is not None and self.spend.level + price > cap:
            raise Refused(f"the {what} ({price:,}) would pass the {cap:,} level cap")
        cap = self.policy.max_spend_session
        if cap is not None and self.spend.session + price > cap:
            raise Refused(f"the {what} ({price:,}) would pass the {cap:,} session cap")
        return price

    # ---- logging ----------------------------------------------------------------------------

    def _log(self, outcome: str, tap: Tap, image: np.ndarray | None, reason: str) -> None:
        if self.log_dir is None:
            return
        stamp = datetime.now().strftime("%H%M%S_%f")[:-3]
        shot = None
        if image is not None:
            shot = f"{stamp}_{outcome}_{tap.button}.png"
            cv2.imwrite(str(self.log_dir / shot), image)
        row = {
            "time": stamp,
            "serial": self.device.serial,
            "outcome": outcome,
            "button": tap.button,
            "at": list(tap.at),
            "screen": tap.screen.value,
            "price": tap.price,
            "reason": reason,
            "spent_level": self.spend.level,
            "spent_session": self.spend.session,
            "screenshot": shot,
        }
        with open(self.log_dir / "guard.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")


_TOKEN = object()  # only this module holds it, so only the guard can make the device tap
adb._GUARD_TOKEN = _TOKEN
