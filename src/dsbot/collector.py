"""Collector mode (DESIGN.md 5.9): collect the hourly reward on home, and tap nothing else.

About once a minute it looks at the screen. When the purple COLLECT shows on home, it
waits a varied 1-5 minutes, checks two fresh screenshots a moment apart, and taps
COLLECT through the guard (which checks a third). That is its only input unless
`close_popups` is on: it never navigates or opens the game, and presses back only with `scene_back`. If anything
covers home, it does nothing and saves one screenshot of it. A popup can cost collects,
never coins.

With `tap_continue`, a rewards or info screen ("TAP TO CONTINUE", "TAP TO COLLECT") that stays
up for 10-20 s has its floor tapped through the guard, the same way.

With `scene_back`, the scene view (coin bar and stars, no buttons; only back leaves it) that
stays up for 10-20 s gets one back press through the guard, which checks a fresh screenshot is
still the scene view. Back is never pressed on any other screen.

With `close_popups`, a pop-up or scene task list that stays up for 10-20 s has its close X tapped through the guard, after a fresh screenshot shows
the X in the same place. The stage popup is never closed, since you open it yourself. If
more than CLOSE_LIMIT closes in 10 minutes have not brought home back, it stops closing
until that window has passed.

It stops after the set hours, on the stop file (runs/STOP), after 3 refused taps in a row,
or when the instance has not answered for 10 minutes. Every collect goes to collects.jsonl
with its screenshot and the balance before and after.
"""

import json
import random
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import cv2

from dsbot.device import AdbDevice, AdbError
from dsbot.safety import Guard, Refused, Tap
from dsbot.vision.hud import HudReader
from dsbot.vision.screens import Screen, ScreenClassifier

CHECK = 60.0  # seconds between looks
DELAY = (60.0, 300.0)  # seconds from first seeing COLLECT to tapping it
CONFIRM_GAP = 2.0  # seconds between the two confirming screenshots
AFTER = 4.0  # seconds after the tap before reading the new balance
GONE = 600.0  # seconds of failed screenshots before it stops
MAX_REFUSALS = 3
POPUP_WAIT = (10.0, 20.0)  # seconds a pop-up must stay up before it is closed (the user, 2026-11-24: was 60-120)
CLOSE_LIMIT = 8  # closes in CLOSE_WINDOW before it leaves pop-ups alone for a while (ads come in chains)
CLOSE_WINDOW = 600.0
AFTER_CLOSE = 5.0  # seconds after a close before looking again
CLOSABLE = (Screen.POPUP, Screen.SCENE_TASKS)
SCENE_AT = (0, 0)  # back has no place; this only keeps close_popup's same-place check happy
CONTINUE_AT = (800, 842)  # on "TAP TO CONTINUE"/"TAP TO COLLECT", inside the guard's WIN_FLOOR
NEAR = 40  # px the X may move between the look and the tap


@dataclass
class CollectorStats:
    started: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    ended: str | None = None
    hours: float = 0.0
    collects: int = 0
    closes: int = 0  # pop-ups closed
    collected: int = 0  # coins, from the button's amount
    coins_first: int | None = None
    coins_last: int | None = None
    refused: int = 0
    covered: int = 0  # times something other than home was showing
    stop: str = ""


def _log(message: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


class Collector:
    def __init__(
        self,
        device: AdbDevice,
        screens: ScreenClassifier,
        huds: HudReader,
        guard: Guard,
        hours: float = 15.0,
        out: Path | None = None,
        clock=time.monotonic,
        sleep=time.sleep,
        rng: random.Random | None = None,
        log=_log,
        close_popups: bool = False,
        tap_continue: bool = False,
        scene_back: bool = False,
    ):
        allowed = {"collect"} | ({"close"} if close_popups else set()) | ({"anywhere"} if tap_continue else set())
        allowed |= {"back"} if scene_back else set()
        allowed = frozenset(allowed)
        if guard.policy.only != allowed:
            raise ValueError(f"Collector mode needs a guard whose policy allows only {sorted(allowed)}")
        self.close_popups = close_popups
        self.tap_continue = tap_continue
        self.scene_back = scene_back
        self.popup_due: float | None = None  # when to close the pop-up that is showing
        self.closes: list[float] = []  # recent close times
        self.close_paused = False
        self.device, self.screens, self.huds, self.guard = device, screens, huds, guard
        self.hours, self.out = hours, out
        self.clock, self._sleep, self.rng, self.log = clock, sleep, rng or random.Random(), log
        self.stats = CollectorStats()
        self.started = self.clock()
        self.due: float | None = None  # when to tap the COLLECT that is showing
        self.failing_since: float | None = None
        self.refusals = 0
        self.last_seen: Screen | None = None

    def run(self) -> CollectorStats:
        try:
            reason = None
            while reason is None:
                reason = self.step()
        except KeyboardInterrupt:
            reason = "stopped by you (Ctrl+C)"
        self.stats.stop = reason
        self.log(f"stopping: {reason}")
        self.write_summary(final=True)
        s = self.stats
        self.log(f"{s.collects} collects, {s.collected:,} coins in {s.hours:.1f} h; balance {s.coins_first} -> {s.coins_last}")
        return s

    def sleep(self, seconds: float) -> None:
        end = self.clock() + seconds
        while (left := end - self.clock()) > 0:
            if self.guard.policy.stop_file.exists():
                return
            self._sleep(min(left, 1.0))

    def step(self) -> str | None:
        """One look at the screen. Returns why to stop, or None to go on."""
        now = self.clock()
        if self.guard.policy.stop_file.exists():
            return "stop file found"
        if now - self.started >= self.hours * 3600:
            return f"{self.hours:g} hours up"
        if self.refusals >= MAX_REFUSALS:
            return f"{MAX_REFUSALS} refused taps in a row"
        image = self.screenshot()
        if image is None:
            if self.clock() - self.failing_since > GONE:
                return f"the instance has not answered for {GONE / 60:.0f} minutes"
            self.sleep(CHECK)
            return None
        screen, home, close = self.read(image)
        self.note(screen, image, home)
        if self.close_popups and screen in CLOSABLE and close is not None:
            self.due = None
            self.close_popup(screen, close, now)
            return None
        if self.tap_continue and screen is Screen.REWARDS:
            self.due = None
            self.close_popup(screen, CONTINUE_AT, now)
            return None
        if self.scene_back and screen is Screen.SCENE_VIEW:
            self.due = None
            self.close_popup(screen, SCENE_AT, now)
            return None
        self.popup_due = None
        if home is None or not home.collect_ready:
            self.due = None  # covered, or not ready (or collected by someone else)
            self.sleep(CHECK)
            return None
        if self.due is None:
            self.due = now + self.rng.uniform(*DELAY)
            amount = f"{home.collect_amount:,}" if home.collect_amount else "an unread amount"
            self.log(f"COLLECT ready ({amount}): collecting in {self.due - now:.0f} s")
        if now < self.due:
            self.sleep(min(CHECK, self.due - now))
            return None
        self.collect(home)
        return None

    def screenshot(self):
        try:
            image = self.device.screenshot()
        except AdbError as e:
            if self.failing_since is None:
                self.failing_since = self.clock()
                self.log(f"screenshot failed: {e}")
            return None
        if self.failing_since is not None:
            self.log("the instance answers again")
            self.failing_since = None
        return image

    def read(self, image):
        result = self.screens.classify(image)
        screen = result.screen
        close = result.close.at if result.close is not None else None
        return screen, (self.huds.read_home(image) if screen is Screen.HOME else None), close

    def close_popup(self, screen: Screen, close, now: float) -> None:
        """Close a pop-up that has stayed up for a while, unless closing keeps failing."""
        self.closes = [t for t in self.closes if now - t < CLOSE_WINDOW]
        if len(self.closes) >= CLOSE_LIMIT:
            if not self.close_paused:
                self.log(f"{CLOSE_LIMIT} pop-ups closed in {CLOSE_WINDOW / 60:.0f} min without home staying: leaving them for now")
                self.close_paused = True
            self.sleep(CHECK)
            return
        self.close_paused = False
        if self.popup_due is None:
            self.popup_due = now + self.rng.uniform(*POPUP_WAIT)
            what = {Screen.REWARDS: "tapping to continue", Screen.SCENE_VIEW: "pressing back on the scene view"}.get(
                screen, f"closing the {screen.value}")
            self.log(f"{what} in {self.popup_due - now:.0f} s if it stays up")
        if now < self.popup_due:
            self.sleep(min(CHECK, self.popup_due - now))
            return
        self.popup_due = None
        image = self.screenshot()
        if image is None:
            return
        again, _, at = self.read(image)
        if screen is Screen.REWARDS:
            at = CONTINUE_AT  # the floor, not an X
        elif screen is Screen.SCENE_VIEW:
            at = SCENE_AT
        if again is not screen or at is None or abs(at[0] - close[0]) > NEAR or abs(at[1] - close[1]) > NEAR:
            self.log(f"the {screen.value} changed before the close: looking again")
            self.sleep(AFTER_CLOSE)
            return
        try:
            if again is Screen.SCENE_VIEW:
                self.guard.back()  # the guard checks a fresh screenshot is still the scene view
                shot = image
            else:
                shot = self.guard.tap(Tap("anywhere" if again is Screen.REWARDS else "close", at, again))
        except Refused as refusal:
            self.refusals += 1
            self.stats.refused += 1
            self.log(f"refused close: {refusal} ({self.refusals}/{MAX_REFUSALS})")
            self.sleep(CHECK)
            return
        self.refusals = 0
        self.closes.append(self.clock())
        self.stats.closes += 1
        self.log({Screen.REWARDS: "tapped to continue", Screen.SCENE_VIEW: "pressed back on the scene view"}
                 .get(again, f"closed the {again.value}"))
        self.save(shot, f"closed_{again.value}")
        self.write_summary()
        self.sleep(AFTER_CLOSE)

    def note(self, screen: Screen, image, home) -> None:
        if home is not None and home.coins is not None:
            if self.stats.coins_first is None:
                self.stats.coins_first = home.coins
            self.stats.coins_last = home.coins
        if screen is not self.last_seen:
            if screen is not Screen.HOME:
                self.stats.covered += 1
                closing = ((self.close_popups and screen in CLOSABLE) or (self.tap_continue and screen is Screen.REWARDS)
                           or (self.scene_back and screen is Screen.SCENE_VIEW))
                self.log(f"{screen.value} is showing, not home{'' if closing else ': doing nothing'}")
                self.save(image, f"covered_{screen.value}")
            elif self.last_seen is not None:
                self.log("home again")
            self.last_seen = screen

    def collect(self, first) -> None:
        """Two fresh screenshots must both show COLLECT, then the guard checks a third."""
        self.sleep(CONFIRM_GAP)
        image = self.screenshot()
        if image is None:
            return
        screen, home, _ = self.read(image)
        if home is None or not home.collect_ready:
            self.log("COLLECT went before the tap: waiting")
            self.due = None
            return
        try:
            shot = self.guard.tap(Tap("collect", home.collect_at, Screen.HOME))
        except Refused as refusal:
            self.refusals += 1
            self.stats.refused += 1
            self.log(f"refused COLLECT: {refusal} ({self.refusals}/{MAX_REFUSALS})")
            self.due = None
            return
        self.refusals = 0
        self.due = None
        before = self.huds.read_home(shot).coins
        self.sleep(AFTER)
        after_image = self.screenshot()
        after = None
        if after_image is not None and self.screens.classify(after_image).screen is Screen.HOME:
            after = self.huds.read_home(after_image).coins
        self.stats.collects += 1
        self.stats.collected += home.collect_amount or 0
        if after is not None:
            self.stats.coins_last = after
        self.log(f"collected {home.collect_amount or '?'}: balance {before} -> {after}")
        row = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "serial": self.device.serial,
            "amount": home.collect_amount,
            "before": before,
            "after": after,
            "screenshot": self.save(shot, "collect"),
        }
        if self.out is not None:
            with open(self.out / "collects.jsonl", "a") as f:
                f.write(json.dumps(row) + "\n")
        self.write_summary()

    def save(self, image, what: str) -> str | None:
        if self.out is None:
            return None
        self.out.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now():%H%M%S}_{what}.png"
        cv2.imwrite(str(self.out / name), image)
        return name

    def write_summary(self, final: bool = False) -> None:
        self.stats.hours = round((self.clock() - self.started) / 3600, 2)
        if final:
            self.stats.ended = datetime.now().isoformat(timespec="seconds")
        if self.out is not None:
            self.out.mkdir(parents=True, exist_ok=True)
            (self.out / "summary.json").write_text(json.dumps(asdict(self.stats), indent=2) + "\n")
