"""The orchestrator (M6, DESIGN.md 5.5): one screen at a time, for a set time, unattended.

Each tick takes a screenshot, classifies it and does at most one thing, through the
guard. What it does per screen is Auto mode's (M5b), plus what an unattended hour needs:

- a time limit: once it passes, no new level starts, and the run ends between levels
  (or `grace_minutes` later, whatever the board shows);
- low coins: a stage the balance cannot pay for is closed, and it waits on home for
  the hourly COLLECT instead of stopping;
- dialogs it did not open (NEW ITEM!, NEW CARD!): their green PLAY, which only goes on
  with the level;
- unknown screens: saved for review, then back up to `MAX_BACKS` times, then stop;
- a watchdog: no screen change, board change or tap for `STALL` seconds stops the run,
  and so does the same button on the same screen more than `LOOP_MAX` times in
  `LOOP_WINDOW` (a popup that keeps coming back);
- a summary (`summary.json`) of levels, coins, collects and why it stopped, rewritten
  after every level so a crash still leaves one.

Stopping is always the safe side: every stop leaves the game as it is, for you to look at.
"""

import json
import random
import time
from collections import Counter, deque
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

import cv2

from dsbot.advisor import DEAD_NEAR, Advisor
from dsbot.device import AdbDevice, AdbError
from dsbot.game.rules import MoveKind
from dsbot.safety import Guard, Refused, Tap, dialog_play_button, scene_task_buttons, task_cost
from dsbot.solver import GreedySolver
from dsbot.vision.hud import MULTIPLIER_MINUS, MULTIPLIER_PLUS, SCENE_BUTTON
from dsbot.vision.screens import COOK_AT, Screen, claim_button, daily_gift_tile, plus_hint

WIN_TAP = (800, 800)
GIVE_UP_AT = (636, 676)
JITTER = 4  # px
PAUSE = (0.8, 2.2)  # seconds before a tap that needed a decision, like a person
QUICK = (0.3, 0.7)  # seconds between the cards of a planned run: obvious taps go quickly
CHAIN_RETRY = 0.5  # a chained card still under the last one: wait this long and try once more
SAME_BOARD_WAIT = 4.0  # after a move, wait this long for the board to change before acting again
DEAD_AFTER = 2  # card taps at one spot that leave the board unchanged before the spot is ruled out
UNKNOWN_BACK = 25.0  # seconds on an unknown screen before pressing back (scene cutscenes run ~10 s)
MAX_BACKS = 2  # backs on one unknown spell before stopping (back on a real home could leave the game)
UNKNOWN_SAVE = 30.0  # save an unknown frame at most this often
MAX_REFUSALS = 5  # refused taps in a row before it stops
REPEAT_WAIT = 6.0  # seconds before the same non-board button is tapped again
STALL = 240.0  # seconds with no screen change, board change or tap before it stops
NO_ADVICE = 120.0  # seconds on a board that gives no suggestion (unreadable) before it stops
LOOP_WINDOW, LOOP_MAX = 600.0, 8  # the same non-board button more often than this: a loop
LEVEL_STUCK = 4  # level taps on home in LOOP_WINDOW with no stage popup: the game is stuck, restart it
RESTART_WAIT = 30.0  # seconds to let the game load after a restart
RECONNECT_AFTER = 3  # failed screenshots in a row before adb connect is tried again
WAIT_POLL = 60.0  # seconds between looks at home while waiting for COLLECT
COLLECT_DELAY = (10.0, 90.0)  # extra seconds after the countdown ends, so it is not to the second
TICK = 0.3
# Home's level button and a pop-up's close X are tapped only once the screen has read the same,
# with the button in the same place, for this long. Live 2026-12-03 (runs/auto/20261203-022723)
# 20 of 25 refused taps were these, on a screen read in passing: home with a reward about to fly in
# or JOIN US! about to open (2-3 s after home showed), the stage popup or YOUR REWARDS! still sliding
# in, read as a popup. The guard caught each one, but each counts towards MAX_REFUSALS.
SETTLE_HOME = 2.5  # seconds
SETTLE_POPUP = 1.0  # seconds; the X must also stay put, so a popup still sliding in never settles
LOADING_LIMIT = 300.0  # seconds on the game's loading splash before it counts as stuck
# The stage popup once came up with its text unfilled ("Level", "cost {0}{1}"; live 2026-12-04
# 23:59) and its X brought it back filled in. Closed at most this often per level start.
MAX_UNREAD_STAGE_CLOSES = 3
SETTLE_PX = 12  # how far the button may move between reads and still count as the same place


class Stop(Exception):
    """Ends the run. The message says why."""


@dataclass
class RunConfig:
    minutes: float | None = 60.0  # None: no time limit
    levels: int | None = None  # stop after this many levels have ended, won or given up
    wins: int | None = None  # stop once this many are won
    cap: int = 0  # coins it may spend per level on wilds and +N draws
    session_cap: int | None = None  # in the whole run (None: the same as cap)
    reserve: int = 0
    grace_minutes: float = 20.0  # past `minutes`, time to finish the level in play
    max_restarts: int = 0  # game restarts when home stops taking the level tap (the guard's limit too)


@dataclass
class Stats:
    started: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    ended: str | None = None
    minutes: float = 0.0
    levels: int = 0
    wins: int = 0
    gave_up: int = 0
    taps: int = 0
    refused: int = 0
    backs: int = 0
    collects: int = 0
    collected: int = 0  # coins, from the COLLECT button's amount
    spent: int = 0  # on wilds and +N draws
    entries: int = 0  # coins paid to start levels
    coins_first: int | None = None
    coins_last: int | None = None
    dead_spots: int = 0  # cards ruled out because tapping them did nothing
    restarts: int = 0  # game restarts
    waited_minutes: float = 0.0  # waiting on home for COLLECT
    dialogs: int = 0  # dialogs over the board dismissed with PLAY
    popups: int = 0  # closed with their X
    scene_tasks: int = 0
    unknown_frames: int = 0  # saved to unknown/ for review
    screens: dict = field(default_factory=dict)  # ticks seen per screen class
    # One row per give-up: the board read when END LEVEL was tapped. "cards" counts the
    # cards it could see (face up and face down); cards under a portrait or the carpet
    # are not drawn yet, so the true number left can be higher.
    give_ups: list = field(default_factory=list)
    stop: str = ""


def _centre(box: tuple[int, int, int, int]) -> tuple[int, int]:
    y0, y1, x0, x1 = box
    return ((x0 + x1) // 2, (y0 + y1) // 2)


def _log(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


def rest_of_run(suggestion) -> list[tuple[str, Tap]]:
    """The planned plays after the first, up to a "?" card (what it becomes is unknown)."""
    from dsbot.advisor import MAX_RUNNER_JUMP, card_name
    from dsbot.game.state import Kind

    rest = []
    for n, move in enumerate(suggestion.advice.line[1:], start=1):
        card = suggestion.state.board.get(move.card)
        if move.kind is not MoveKind.PLAY or card is None or card.kind is Kind.QUESTION:
            break
        rest.append((card_name(suggestion.state, move.card, n), Tap("card", suggestion.target(move), Screen.BOARD)))
    if any(c.kind is Kind.RUNNER for c in suggestion.state.board.values()):
        # The runner tracker accepts at most MAX_RUNNER_JUMP rank steps between the boards it
        # reads, so replan before a runner can move further than that.
        rest = rest[: MAX_RUNNER_JUMP - 1]
    return rest


def run_after_wild(suggestion, solver) -> list[tuple[str, Tap]]:
    """The run the solver would play once the wild is on the waste, as quick taps."""
    from dsbot.game.rules import BUY_WILD, Rules, apply
    from dsbot.solver.greedy import BlindOracle

    rules = Rules()
    after = apply(suggestion.state, BUY_WILD, BlindOracle(), rules)
    _, line = solver.best_line(after, rules)
    advice = replace(suggestion.advice, line=[None, *line])  # rest_of_run skips the first
    return rest_of_run(replace(suggestion, advice=advice, state=after))


class Orchestrator:
    def __init__(
        self,
        device: AdbDevice,
        advisor: Advisor,
        guard: Guard,
        solver: GreedySolver,
        config: RunConfig,
        out: Path | None = None,
        clock=time.monotonic,
        sleep=time.sleep,
        rng: random.Random | None = None,
        log=_log,
    ):
        self.device, self.advisor, self.guard, self.solver = device, advisor, guard, solver
        self.config, self.out = config, out
        self.clock, self._sleep, self.rng, self.log = clock, sleep, rng or random.Random(), log
        self.stats = Stats()
        self._screens: Counter = Counter()

        self.started = self.clock()
        self.progress_at = self.started
        self.in_level = False  # PLAY was tapped and the level has not ended yet
        self.exit_path = False
        self.chain: list[tuple[str, Tap]] = []
        self.refusals = 0
        self.acted_on, self.acted_at = None, 0.0
        self.last_screen: Screen | None = None
        self.loading_since: float | None = None
        self.unread_stage_closes = 0
        self.settle_key: tuple | None = None  # (screen, button point) being watched until it settles
        self.settle_since = 0.0
        self.last_board = None
        self.last_tap: tuple | None = None
        self.last_tap_at = 0.0
        self.recent: deque[tuple[float, tuple]] = deque()
        self.unknown_since: float | None = None
        self.unknown_saved_at = -1e9
        self.backs = 0
        self.adb_failures = 0
        self.broke_for: int | None = None  # the stage cost the balance could not pay
        self.waiting_since: float | None = None
        self.level: int | None = None  # the level number, from the last home screen
        self.level_losses: dict[int, int] = {}  # tries given up this session, by level (for buying)
        self.entry: int | None = None  # what the level in play cost to start
        self.leaving: dict | None = None  # the board as END LEVEL was tapped
        self.no_advice_since: float | None = None  # first board frame with no suggestion, in a row
        self.played: tuple | None = None  # (board signature, tap point) of the last decided card play
        self.dead_taps: list[tuple[int, int]] = []  # points of card taps that changed nothing this level

    # ---- the run -------------------------------------------------------------------------------

    def run(self) -> Stats:
        try:
            while True:
                reason = self.should_stop()
                if reason:
                    break
                self.tick()
        except Stop as stop:
            reason = str(stop)
        except KeyboardInterrupt:
            reason = "stopped by you (Ctrl+C)"
        self.stats.stop = reason
        self.log(f"stopping: {reason}")
        self.write_summary(final=True)
        s = self.stats
        self.log(f"{s.levels} levels ended ({s.wins} won, {s.gave_up} given up) in {s.minutes:.0f} min; "
                 f"coins {s.coins_first} -> {s.coins_last}, spent {s.spent:,} on buys, collected {s.collected:,}")
        return self.stats

    def should_stop(self) -> str | None:
        c, now = self.config, self.clock()
        if self.guard.policy.stop_file.exists():
            return "stop file found"
        if self.refusals >= MAX_REFUSALS:
            return f"{MAX_REFUSALS} refused taps in a row"
        between = not self.in_level and self.last_screen is not Screen.WIN and not self.chain
        if between:
            if c.levels is not None and self.stats.levels >= c.levels:
                return f"{self.stats.levels} levels played"
            if c.wins is not None and self.stats.wins >= c.wins:
                return f"{self.stats.wins} levels won"
        if c.minutes is not None:
            elapsed = (now - self.started) / 60
            if elapsed >= c.minutes and between:
                return f"{c.minutes:g} minutes up"
            if elapsed >= c.minutes + c.grace_minutes:
                return f"{c.minutes:g} minutes up, and the level in play did not end within {c.grace_minutes:g} more"
        if now - self.progress_at > STALL:
            where = self.last_screen.value if self.last_screen else "no screen"
            return f"stuck: nothing changed for {STALL:.0f} s ({where})"
        return None

    def sleep(self, seconds: float) -> None:
        """Sleep, but never past the stop file by more than a second."""
        end = self.clock() + seconds
        while (left := end - self.clock()) > 0:
            if self.guard.policy.stop_file.exists():
                return
            self._sleep(min(left, 1.0))

    def progress(self) -> None:
        self.progress_at = self.clock()

    def tick(self) -> None:
        if self.chain:
            self.chained()
            return
        image = self.screenshot()
        if image is None:
            return
        screen, suggestion = self.advisor.step(image)
        self.note(screen, image, suggestion)
        if self.should_stop():
            return  # this frame ended a level (or the time): do not start the next one on it
        handler = {
            Screen.HOME: self.on_home,
            Screen.STAGE_SELECT: self.on_stage,
            Screen.BOARD: self.on_board,
            Screen.BOARD_DIALOG: self.on_dialog,
            Screen.WIN: self.on_win,
            Screen.REWARDS: self.on_rewards,
            Screen.DAILY_GIFTS: self.on_daily_gifts,
            Screen.CLAIM: self.on_claim,
            Screen.CHEF_INTRO: self.on_chef_intro,
            Screen.SCENE_TASKS: self.on_scene_tasks,
            Screen.POPUP: self.on_popup,
            Screen.UNKNOWN: self.on_unknown,
            Screen.LOADING: self.on_loading,
            Screen.SCENE_HINT: self.on_scene_hint,
            Screen.SCENE_VIEW: self.on_unknown,  # was read as unknown before 2026-11-24: wait, then back
        }.get(screen)
        if handler is not None:
            if screen is Screen.BOARD:
                handler(image, suggestion)
            else:
                handler(image)
        self.sleep(TICK)

    def screenshot(self):
        try:
            image = self.device.screenshot()
        except AdbError as e:
            self.adb_failures += 1
            self.log(f"screenshot failed ({self.adb_failures}): {e}")
            if self.adb_failures % RECONNECT_AFTER == 0:
                try:
                    self.device.connect()
                    self.log("reconnected")
                except AdbError as e2:
                    self.log(f"reconnect failed: {e2}")
            self.sleep(2)
            return None
        self.adb_failures = 0
        return image

    def note(self, screen: Screen, image, suggestion) -> None:
        """Book-keeping for the frame just read: screen changes, wins, give-ups, coins."""
        self._screens[screen.value] += 1
        if screen is not self.last_screen:
            self.log(screen.value)
            self.progress()
            if screen is Screen.WIN and self.in_level:
                self.in_level = False
                self.stats.wins += 1
                self.level_ended(f"won ({self.stats.wins} won)")
            self.last_screen = screen
            self.settle_key = None
        if screen is Screen.BOARD and self.advisor._last != self.last_board:
            self.last_board = self.advisor._last
            self.progress()
        if screen is not Screen.UNKNOWN:
            self.unknown_since, self.backs = None, 0
        if screen is not Screen.LOADING:
            self.loading_since = None
        if screen is not Screen.BOARD:
            self.no_advice_since = None
        if screen is not Screen.HOME and self.waiting_since is not None:
            self.stop_waiting()
        if self.exit_path and screen in (Screen.STAGE_SELECT, Screen.HOME):
            # On the throwaway, END LEVEL ends the level with no ARE YOU SURE? dialog
            # (live 03:55: no chase run to lose), straight to the stage popup.
            self.gave_up("END LEVEL needed no confirming")
        coins = None
        if screen is Screen.BOARD and suggestion is not None:
            coins = suggestion.hud.coins
        elif screen in (Screen.HOME, Screen.STAGE_SELECT):
            home = self.advisor.huds.read_home(image)
            coins = home.coins
            if screen is Screen.HOME and home.level is not None:
                self.level = home.level
        if coins is not None:
            if self.stats.coins_first is None:
                self.stats.coins_first = coins
            self.stats.coins_last = coins

    def level_ended(self, how: str) -> None:
        self.stats.levels += 1
        self.chain.clear()
        self.dead_taps.clear()
        self.played = None
        self.log(f"{how}; {self.stats.levels} levels ended")
        self.write_summary()

    def gave_up(self, how: str) -> None:
        self.exit_path = False
        self.in_level = False
        self.stats.gave_up += 1
        row = dict(self.leaving or {}, how=how)
        level = row.get("level", self.level)
        if level is not None:
            self.level_losses[level] = self.level_losses.get(level, 0) + 1
        self.stats.give_ups.append(row)
        self.leaving = None
        left = f", {row['cards']} cards left" if "cards" in row else ""
        self.level_ended(f"gave up ({how}{left})")

    def board_left(self, suggestion) -> dict:
        """What was left when it chose to give up, for summary.json."""
        state = suggestion.state
        cards = list(state.board.values())
        e = state.economy
        return {
            "time": datetime.now().isoformat(timespec="seconds"),
            "level": self.level,
            "entry": self.entry,
            "cards": len(cards),
            "face_up": sum(1 for c in cards if c.face_up),
            "exposed": len(state.exposed()),  # nothing on top: playable on the right rank
            "pile": len(state.stock),
            "coins": suggestion.hud.coins,
            "wild_price": None if e.free_wilds else e.wild_price,
            "draw_offer": list(e.draw_offer) if e.draw_offer else None,
            "reason": suggestion.advice.reason,
        }

    # ---- taps ----------------------------------------------------------------------------------

    def do(self, tap: Tap, pause=PAUSE, count: bool = True, exit_path: bool = False) -> bool:
        key = (tap.button, tap.screen)
        now = self.clock()
        if tap.button not in ("card", "draw"):
            if key == self.last_tap and now - self.last_tap_at < REPEAT_WAIT:
                return False  # the screen has not caught up with the last tap yet (live 04:09: PLAY twice)
            while self.recent and now - self.recent[0][0] > LOOP_WINDOW:
                self.recent.popleft()
            repeats = sum(1 for _, k in self.recent if k == key)
            if key == ("level", Screen.HOME) and repeats >= LEVEL_STUCK and self.stats.restarts < self.config.max_restarts:
                self.restart(f"level tapped {repeats} times on home with no stage popup")
                return False
            if repeats >= LOOP_MAX:
                raise Stop(f"loop: {tap.button} on {tap.screen.value} {LOOP_MAX} times in {LOOP_WINDOW / 60:.0f} minutes")
        self.sleep(self.rng.uniform(*pause))
        x, y = tap.at
        jittered = Tap(tap.button, (x + self.rng.randint(-JITTER, JITTER), y + self.rng.randint(-JITTER, JITTER)),
                       tap.screen, tap.price)
        spent = self.guard.spend.session
        try:
            self.guard.tap(jittered, exit_path=exit_path)
        except Refused as refusal:
            self.stats.refused += 1
            if not count:
                self.log(f"chained {tap.button} at {tap.at} not ready: {refusal}")
                return False
            self.refusals += 1
            self.log(f"refused {tap.button} at {tap.at}: {refusal} ({self.refusals}/{MAX_REFUSALS})")
            return False
        self.stats.taps += 1
        self.stats.spent += self.guard.spend.session - spent
        self.refusals = 0
        self.last_tap, self.last_tap_at = key, self.clock()
        if tap.button not in ("card", "draw"):
            self.recent.append((self.last_tap_at, key))
        self.progress()
        return True

    def restart(self, why: str) -> None:
        """Live 2026-11-12 18:42: after a win and two pop-ups, home ignored the level button
        (the game in front, no ANR) until the game was restarted."""
        try:
            self.guard.restart_app(why)
        except Refused as refusal:
            raise Stop(f"{why}; restart refused: {refusal}")
        self.stats.restarts += 1
        self.log(f"restarted the game: {why}")
        self.recent = deque((t, k) for t, k in self.recent if k != ("level", Screen.HOME))
        self.last_tap = None
        self.chain.clear()
        self.advisor._last = None
        self.unknown_since, self.backs = None, 0
        self.sleep(RESTART_WAIT)
        self.progress()

    def left_to_spend(self) -> None:
        """Tell the solver what it may still spend: the level cap less this level's buys, and
        never more than the session has left. The board does not show what was spent."""
        left = self.config.cap - self.guard.spend.level
        if self.guard.policy.max_spend_session is not None:
            left = min(left, self.guard.policy.max_spend_session - self.guard.spend.session)
        losses = self.level_losses.get(self.level, 0) if self.level is not None else 0
        self.solver.config = replace(self.solver.config, max_spend=max(0, left), level_losses=losses)

    def chained(self) -> None:
        # The next card of the run is already known, so tap it quickly. The guard still
        # checks it on a fresh screenshot: a board, and a free card at that point.
        name, tap = self.chain.pop(0)
        ok = self.do(tap, pause=QUICK, count=False)
        if not ok:
            self.sleep(CHAIN_RETRY)
            ok = self.do(tap, pause=(0.0, 0.1), count=False)
        if ok:
            self.log(f"  then {name}")
            self.acted_on, self.acted_at = self.advisor._last, self.clock()
        else:
            self.chain.clear()  # replan from what the board shows now

    # ---- screens -------------------------------------------------------------------------------

    def settled(self, screen: Screen, at: tuple, wait: float) -> bool:
        """True once `screen` has read with its button at `at` (within SETTLE_PX) for `wait` s."""
        now = self.clock()
        key = self.settle_key
        if key is None or key[0] is not screen or max(abs(key[1][0] - at[0]), abs(key[1][1] - at[1])) > SETTLE_PX:
            self.settle_key, self.settle_since = (screen, tuple(at)), now
        return now - self.settle_since >= wait

    def on_home(self, image) -> None:
        level = self.advisor.screens.classify(image).anchors["level"].at
        if not self.settled(Screen.HOME, level, SETTLE_HOME):
            return
        home = self.advisor.huds.read_home(image)
        if home.collect_ready:
            if self.do(Tap("collect", home.collect_at, Screen.HOME)):
                self.stats.collects += 1
                self.stats.collected += home.collect_amount or 0
                self.log(f"collected {home.collect_amount:,}" if home.collect_amount else "collected")
            return
        if self.broke_for is not None and home.coins is not None and home.coins >= self.broke_for:
            self.log(f"balance {home.coins:,} covers the {self.broke_for:,} entry again")
            self.broke_for = None
        if self.broke_for is not None:
            self.wait_for_collect(home)
            return
        self.do(Tap("level", level, Screen.HOME))

    def wait_for_collect(self, home) -> None:
        """Not enough coins to play: sit on home until the hourly COLLECT shows."""
        now = self.clock()
        if self.waiting_since is None:
            self.waiting_since = now
            left = f"{home.next_bonus // 60}:{home.next_bonus % 60:02d}" if home.next_bonus is not None else "an unread time"
            self.log(f"balance {home.coins} is under the {self.broke_for:,} entry: waiting {left} for COLLECT")
        wait = WAIT_POLL
        if home.next_bonus is not None:
            wait = min(WAIT_POLL, home.next_bonus + self.rng.uniform(*COLLECT_DELAY))
        self.progress()  # waiting on purpose is not being stuck
        self.sleep(wait)
        self.progress()

    def stop_waiting(self) -> None:
        self.stats.waited_minutes += (self.clock() - self.waiting_since) / 60
        self.waiting_since = None

    def on_stage(self, image) -> None:
        stage = self.advisor.huds.read_stage(image)
        if stage.play_at is None:
            return
        coins = self.advisor.huds.read_home(image).coins
        if stage.cost and coins is not None and coins < stage.cost:
            # Cannot pay: close the popup and wait on home for COLLECT (5.7, Waiting).
            if self.broke_for is None:
                self.log(f"the stage costs {stage.cost:,} and the balance is {coins:,}: closing it to wait")
            self.broke_for = stage.cost
            close = self.advisor.screens.classify(image).close
            if close is not None:
                self.do(Tap("close", close.at, Screen.STAGE_SELECT))
            return
        if plus_hint(self.advisor.screens.classify(image)):
            # The Mega Mode tutorial: the game ignores PLAY until + is tapped (live 2026-11-14).
            if self.do(Tap("tier_up", _centre(MULTIPLIER_PLUS), Screen.STAGE_SELECT)):
                self.log("tapped + for the Mega Mode tutorial")
            return
        if self.advisor.screens.classify(image).anchors["free_round_hint"].present:
            # The tutorial's second step: a free round at Mega, hand on PLAY (live 2026-11-15).
            stage = replace(stage, cost=0)
        elif stage.cost is None and not stage.free_ticket and self.unread_stage_closes < MAX_UNREAD_STAGE_CLOSES:
            # The game's own glitch (live 2026-12-04 23:59: "Level" with no number, "cost {0}{1}"):
            # PLAY at an unread cost is refused, and its X brought the popup back filled in.
            close = self.advisor.screens.classify(image).close
            if close is not None and self.settled(Screen.STAGE_SELECT, close.at, SETTLE_POPUP):
                if self.do(Tap("close", close.at, Screen.STAGE_SELECT)):
                    self.unread_stage_closes += 1
                    self.log(f"closed the stage popup: its cost did not read ({self.unread_stage_closes}/{MAX_UNREAD_STAGE_CLOSES})")
            return
        elif stage.above_base or self.guard.raised:
            # Only the base tier is played: come back down before PLAY.
            if self.do(Tap("tier_down", _centre(MULTIPLIER_MINUS), Screen.STAGE_SELECT)):
                self.log("tapped - to come back to the base tier")
            return
        self.guard.new_level()
        self.left_to_spend()
        self.exit_path = False
        if self.do(Tap("play_stage", stage.play_at, Screen.STAGE_SELECT, stage.cost)):
            self.in_level = True
            self.unread_stage_closes = 0
            self.entry = stage.cost
            self.stats.entries += stage.cost or 0
            self.log(f"started a level for {stage.cost:,}" if stage.cost else "started a level")

    def on_board(self, image, suggestion) -> None:
        self.in_level = True  # also when the run starts mid-level
        if suggestion is None:
            # Not settled yet, or the board did not convert (live 20:05: the waste did not read,
            # the signature kept flickering so the stall watchdog never fired, 30 minutes lost).
            now = self.clock()
            if self.no_advice_since is None:
                self.no_advice_since = now
            elif now - self.no_advice_since > NO_ADVICE:
                self.save_unknown(image)
                raise Stop(f"stuck: the board gave no suggestion for {NO_ADVICE:.0f} s")
            return
        self.no_advice_since = None
        if self.advisor._last == self.acted_on and self.clock() - self.acted_at < SAME_BOARD_WAIT:
            return  # the last move has not shown yet
        if self.played is not None:
            if self.advisor._last == self.played[0]:
                self.tap_did_nothing(self.played[1])
                self.played = None
                return  # replan with that spot ruled out, if it now is
            self.played = None
        move = suggestion.advice.move
        if move is None:
            return
        self.log(suggestion.text)
        if move.kind is MoveKind.PLAY:
            tap = Tap("card", suggestion.target(), Screen.BOARD)
        elif move.kind is MoveKind.DRAW:
            tap = Tap("draw", suggestion.target(), Screen.BOARD)
        elif move.kind is MoveKind.BUY_WILD:
            e = suggestion.state.economy
            tap = Tap("wild", suggestion.target(), Screen.BOARD, None if e.free_wilds else e.wild_price)
        elif move.kind is MoveKind.BUY_DRAWS:
            offer = suggestion.state.economy.draw_offer
            tap = Tap("buy_draws", suggestion.target(), Screen.BOARD, offer[1] if offer and offer[1] else None)
        else:  # GIVE_UP: END LEVEL now, GIVE UP on the dialog that follows (Rule 2)
            self.exit_path = True
            tap = Tap("end_level", suggestion.target(), Screen.BOARD)
        # A draw when nothing plays needs no thought; nor does a draw straight after one.
        pause = QUICK if move.kind is MoveKind.DRAW else PAUSE
        if self.do(tap, pause=pause, exit_path=self.exit_path):
            self.acted_on, self.acted_at = self.advisor._last, self.clock()
            if move.kind is MoveKind.GIVE_UP:
                self.leaving = self.board_left(suggestion)
                self.save_give_up(image)
            self.left_to_spend()
            if move.kind is MoveKind.PLAY:
                self.played = (self.advisor._last, tap.at)
                self.chain = rest_of_run(suggestion)
            elif move.kind is MoveKind.BUY_WILD:
                # Any card plays on a wild, so the run after it needs no thought.
                self.chain = run_after_wild(suggestion, self.solver)
        elif self.exit_path and move.kind is MoveKind.GIVE_UP:
            self.exit_path = False

    def tap_did_nothing(self, at: tuple[int, int]) -> None:
        """A card play left the board as it was. Live 2026-11-12: a +3 under two piece tiles
        read as free was tapped 30 times. Twice at one spot, and the spot is ruled out for
        the rest of the level (a single miss may be the game not taking the tap)."""
        self.dead_taps.append(at)
        near = [p for p in self.dead_taps if abs(p[0] - at[0]) <= DEAD_NEAR and abs(p[1] - at[1]) <= DEAD_NEAR]
        self.log(f"the card at {at} did not play ({len(near)}/{DEAD_AFTER})")
        if len(near) >= DEAD_AFTER and not any(
            abs(d[0] - at[0]) <= DEAD_NEAR and abs(d[1] - at[1]) <= DEAD_NEAR for d in self.advisor.dead
        ):
            self.advisor.dead.append(at)
            self.stats.dead_spots += 1
            self.log(f"ruled out the card at {at} for this level: tapping it does nothing")

    def on_dialog(self, image) -> None:
        if self.exit_path:
            if self.do(Tap("give_up", GIVE_UP_AT, Screen.BOARD_DIALOG), exit_path=True):
                self.gave_up("GIVE UP")
            return
        # NEW ITEM!, NEW CARD!, or ARE YOU SURE? it did not open: PLAY only goes on with the level.
        button = dialog_play_button(image)
        if button is None:
            return  # still animating in; the watchdog stops it if it never settles
        y0, y1, x0, x1 = button
        if self.do(Tap("play", ((x0 + x1) // 2, (y0 + y1) // 2), Screen.BOARD_DIALOG)):
            self.stats.dialogs += 1
            self.log("dismissed a dialog with PLAY")

    def on_win(self, image) -> None:
        if self.do(Tap("anywhere", WIN_TAP, Screen.WIN)):
            self.sleep(3)  # the win screen stays a moment after the tap

    def on_rewards(self, image) -> None:
        if self.do(Tap("anywhere", WIN_TAP, Screen.REWARDS)):
            self.log("collected rewards")
            self.sleep(2)

    def on_daily_gifts(self, image) -> None:
        # Today's tile, under its green DAY header (the user, 2026-11-13). With none found
        # (still animating in), wait; the watchdog stops the run if it never shows.
        tile = daily_gift_tile(image)
        if tile is None:
            return
        y0, y1, x0, x1 = tile
        if self.do(Tap("day", ((x0 + x1) // 2, (y0 + y1) // 2), Screen.DAILY_GIFTS)):
            self.log("took today's daily gift")
            self.sleep(2)

    def on_chef_intro(self, image) -> None:
        # The cooking event's intro (the user cleared it by hand, 2026-12-06 01:35): COOK! is
        # its only button. A kitchen scene (~12 s, unknown) and a rewards screen follow.
        if not self.settled(Screen.CHEF_INTRO, COOK_AT, SETTLE_POPUP):
            return
        if self.do(Tap("cook", COOK_AT, Screen.CHEF_INTRO)):
            self.log("tapped COOK! on the Chef's Kitchen intro")

    def on_claim(self, image) -> None:
        # A free gift (the user, 2026-11-23: "click claim"); claim_button checks the word CLAIM. With no single
        # green CLAIM found (still animating in), wait; the watchdog stops it if none shows.
        button = claim_button(image)
        if button is None:
            return
        y0, y1, x0, x1 = button
        if self.do(Tap("claim", ((x0 + x1) // 2, (y0 + y1) // 2), Screen.CLAIM)):
            self.log("claimed a free gift")
            self.sleep(2)

    def on_scene_tasks(self, image) -> None:
        # The game will not go on until the scene moves, so do the first task the stars
        # cover (stars are earned, never bought); otherwise close the popup.
        huds = self.advisor.huds
        stars = huds.read_home(image).stars or 0
        tasks = [(b, task_cost(huds, image, b)) for b in scene_task_buttons(image)]
        task = next(((b, c) for b, c in tasks if c is not None and c <= stars), None)
        if task is not None:
            (y0, y1, x0, x1), cost = task
            if self.do(Tap("scene_task", ((x0 + x1) // 2, (y0 + y1) // 2), Screen.SCENE_TASKS, cost)):
                self.stats.scene_tasks += 1
                self.log(f"did a scene task for {cost} star{'s' if cost != 1 else ''} ({stars} before)")
        else:
            close = self.advisor.screens.classify(image).close
            if close is not None and self.do(Tap("close", close.at, Screen.SCENE_TASKS)):
                self.stats.popups += 1

    def on_loading(self, image) -> None:
        """The game's splash while it starts (live 2026-12-04 01:06: read as unknown, two backs
        and a stop). Wait, never back; past LOADING_LIMIT, restart it as a stuck game."""
        now = self.clock()
        if self.loading_since is None:
            self.loading_since = now
        self.progress()  # the watchdog would stop a long load; the limit here takes its place
        if now - self.loading_since > LOADING_LIMIT:
            self.loading_since = None
            self.restart(f"still loading after {LOADING_LIMIT:.0f} s")

    def on_scene_hint(self, image) -> None:
        """Home dimmed with "Let's bring this scene to life!" and the hand on SCENE (live
        2026-12-05 01:48): the one tap it takes. The scene view or its task popup follows."""
        if self.settled(Screen.SCENE_HINT, _centre(SCENE_BUTTON), SETTLE_POPUP):
            if self.do(Tap("scene", _centre(SCENE_BUTTON), Screen.SCENE_HINT)):
                self.log("tapped SCENE for the scene tutorial")

    def on_popup(self, image) -> None:
        close = self.advisor.screens.classify(image).close
        if close is None or not self.settled(Screen.POPUP, close.at, SETTLE_POPUP):
            return
        if self.do(Tap("close", close.at, Screen.POPUP)):
            self.stats.popups += 1

    def on_unknown(self, image) -> None:
        now = self.clock()
        if self.unknown_since is None:
            self.unknown_since = now
        if now - self.unknown_saved_at >= UNKNOWN_SAVE:
            self.unknown_saved_at = now
            self.save_unknown(image)
        self.progress()  # waiting out an unknown screen is handled here, not by the watchdog
        if now - self.unknown_since <= UNKNOWN_BACK * (self.backs + 1):
            return
        # Before each back: a crash or Android's launcher is not a screen back can fix.
        if self.device.game_in_front() is False:
            self.restart("the game is not in front (crashed, or another app has the screen)")
            return
        if self.backs >= MAX_BACKS:
            raise Stop(f"still on an unknown screen after {MAX_BACKS} backs")
        try:
            self.guard.back()
            self.stats.backs += 1
            self.log("pressed back on an unknown screen")
        except Refused as refusal:
            self.log(f"back refused: {refusal}")
        self.backs += 1

    def save_give_up(self, image) -> None:
        """The board it gave up on, next to the summary row, to check the count by eye."""
        if self.out is None:
            return
        folder = self.out / "give_ups"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now():%H%M%S}.png"
        cv2.imwrite(str(folder / name), image)
        self.leaving["frame"] = f"give_ups/{name}"

    def save_unknown(self, image) -> None:
        if self.out is None:
            return
        folder = self.out / "unknown"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = f"{datetime.now():%H%M%S_%f}"[:-3]
        cv2.imwrite(str(folder / f"{stamp}.png"), image)
        self.stats.unknown_frames += 1

    # ---- summary -------------------------------------------------------------------------------

    def write_summary(self, final: bool = False) -> None:
        s = self.stats
        s.minutes = round((self.clock() - self.started) / 60, 1)
        s.screens = dict(self._screens)
        if final:
            s.ended = datetime.now().isoformat(timespec="seconds")
            if self.waiting_since is not None:
                self.stop_waiting()
            s.waited_minutes = round(s.waited_minutes, 1)
        if self.out is not None:
            self.out.mkdir(parents=True, exist_ok=True)
            (self.out / "summary.json").write_text(json.dumps(asdict(s), indent=2) + "\n")
