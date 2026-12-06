"""Collector mode (5.9) on recorded frames, with a scripted device and a fake clock."""

import json
import random
from pathlib import Path

import cv2
import pytest

from conftest import FRAMES
from dsbot.advisor import Advisor
from dsbot.collector import CLOSE_LIMIT, CLOSE_WINDOW, DELAY, GONE, POPUP_WAIT, Collector
from dsbot.device.adb import AdbDevice, AdbError
from dsbot.safety import MAIN, THROWAWAY, Guard, Policy, Refused, Tap
from dsbot.vision.screens import Screen

ROOT = Path(__file__).resolve().parent.parent

HOME_WAIT = "20261108-184837/000001"  # Next Bonus counting down
HOME_COLLECT = "20261108-194331/000130"  # COLLECT 1,800
OFFER = "20261108-201021/000103"
BOARD = "auto/20261123-013126/013604_069"  # throwaway: pile, a free wild, waste J♥


def frame(key: str):
    run, number = key.rsplit("/", 1)
    folder = FRAMES / run
    return cv2.imread(str(next(folder.glob(f"{number}_*.png"), folder / f"{number}.png")))


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(seconds, 0.0)


class ScriptedDevice(AdbDevice):
    def __init__(self, script, clock, serial=THROWAWAY):
        super().__init__(serial=serial, adb_path="adb")
        self.script, self.clock = script, clock
        self.commands, self.cache, self.times = [], {}, []

    @property
    def taps(self):
        return [c for c in self.commands if "input" in c]

    def screenshot(self):
        self.clock.now += 0.5
        key = self.script(self)
        if key is None:
            raise AdbError("device offline")
        if key not in self.cache:
            self.cache[key] = frame(key)
        return self.cache[key]

    def _run(self, *args, timeout=15):
        self.commands.append(args)
        self.times.append(self.clock.now)
        return b""


@pytest.fixture(scope="module")
def readers():
    return Advisor.load(ROOT)


def collector(readers, script, tmp_path, serial=THROWAWAY, hours=1.0, close_popups=False, tap_continue=False,
              scene_back=False, **policy):
    clock = Clock()
    device = ScriptedDevice(script, clock, serial)
    only = frozenset({"collect"} | ({"close"} if close_popups else set()) | ({"anywhere"} if tap_continue else set())
                     | ({"back"} if scene_back else set()))
    policy = Policy(serials=frozenset({THROWAWAY}), main=frozenset({MAIN}), stop_file=tmp_path / "STOP",
                    only=only, **policy)
    guard = Guard(device, readers.screens, readers.huds, readers.boards, policy, log_dir=tmp_path, clock=clock)
    c = Collector(device, readers.screens, readers.huds, guard, hours=hours, out=tmp_path,
                  clock=clock, sleep=clock.sleep, rng=random.Random(3), log=lambda m: None,
                  close_popups=close_popups, tap_continue=tap_continue, scene_back=scene_back)
    return c, device, clock


def test_collects_once_after_a_varied_delay(readers, tmp_path):
    seen = {}

    def script(d):
        seen.setdefault("first", d.clock.now)
        return HOME_COLLECT if not d.taps else HOME_WAIT

    c, device, clock = collector(readers, script, tmp_path)
    stats = c.run()
    assert stats.collects == 1 and stats.collected == 1800 and stats.stop == "1 hours up"
    (tap,) = device.taps
    assert abs(int(tap[-2]) - 805) <= 10 and abs(int(tap[-1]) - 813) <= 10
    (row,) = [json.loads(line) for line in (tmp_path / "collects.jsonl").read_text().splitlines()]
    assert row["amount"] == 1800 and (tmp_path / row["screenshot"]).exists()
    tapped_at = [json.loads(line) for line in (tmp_path / "guard.jsonl").read_text().splitlines()]
    assert [r["button"] for r in tapped_at if r["outcome"] == "tapped"] == ["collect"]


def test_waits_the_delay_before_tapping(readers, tmp_path):
    c, device, clock = collector(readers, lambda d: HOME_COLLECT, tmp_path, hours=DELAY[0] / 3600 * 0.9)
    c.run()
    assert device.taps == []  # stopped before the shortest delay was over


def test_does_nothing_while_anything_covers_home(readers, tmp_path):
    for key in (OFFER, BOARD, HOME_WAIT):
        c, device, _ = collector(readers, lambda d, k=key: k, tmp_path / key.replace("/", "_"))
        stats = c.run()
        assert device.commands == [], key  # no tap, no back, nothing
        assert stats.collects == 0


def test_stops_when_the_instance_goes(readers, tmp_path):
    c, device, clock = collector(readers, lambda d: None, tmp_path, hours=5)
    stats = c.run()
    assert "has not answered" in stats.stop
    assert GONE <= (clock.now - 1000.0) <= GONE + 120


def test_main_account_only_with_its_go_ahead(readers, tmp_path):
    c, device, _ = collector(readers, lambda d: HOME_COLLECT, tmp_path / "no", serial=MAIN)
    stats = c.run()
    assert device.taps == [] and stats.stop == "3 refused taps in a row"
    c, device, _ = collector(readers, lambda d: HOME_COLLECT if not d.taps else HOME_WAIT, tmp_path / "yes",
                             serial=MAIN, main_collect=True)
    assert c.run().collects == 1 and len(device.taps) == 1


def test_guard_in_collector_mode_allows_collect_only(readers, tmp_path):
    c, device, _ = collector(readers, lambda d: HOME_COLLECT, tmp_path)
    for tap in (Tap("level", (1490, 780), Screen.HOME), Tap("close", (1249, 176), Screen.POPUP)):
        with pytest.raises(Refused, match="not allowed in this mode"):
            c.guard.tap(tap)
    with pytest.raises(Refused, match="not allowed in this mode"):
        c.guard.back()
    assert device.taps == []


def test_needs_a_collect_only_guard(readers, tmp_path):
    device = ScriptedDevice(lambda d: HOME_COLLECT, Clock())
    guard = Guard(device, readers.screens, readers.huds, readers.boards,
                  Policy(serials=frozenset({THROWAWAY}), main=frozenset({MAIN})))
    with pytest.raises(ValueError):
        Collector(device, readers.screens, readers.huds, guard)


def close_then_collect(d):
    return [OFFER, HOME_COLLECT][min(len(d.taps), 1)] if len(d.taps) < 2 else HOME_WAIT


def test_closes_a_popup_that_stays_up_then_collects(readers, tmp_path):
    seen = {}

    def script(d):
        seen.setdefault("first", d.clock.now)
        return close_then_collect(d)

    c, device, clock = collector(readers, script, tmp_path, close_popups=True)
    stats = c.run()
    assert stats.closes == 1 and stats.collects == 1
    close, collect = device.taps
    assert abs(int(close[-2]) - 1525) <= 10 and abs(int(close[-1]) - 72) <= 10  # the offer's X
    assert device.times[0] - seen["first"] >= POPUP_WAIT[0]  # left up long enough to be read
    assert not any("keyevent" in " ".join(map(str, c)) for c in device.commands)  # never back


def test_main_account_closes_only_with_its_own_go_ahead(readers, tmp_path):
    c, device, _ = collector(readers, close_then_collect, tmp_path / "no", serial=MAIN,
                             close_popups=True, main_collect=True)
    stats = c.run()
    assert device.taps == [] and stats.stop == "3 refused taps in a row"
    c, device, _ = collector(readers, close_then_collect, tmp_path / "yes", serial=MAIN,
                             close_popups=True, main_collect=True, main_close=True)
    stats = c.run()
    assert stats.closes == 1 and stats.collects == 1


def test_guard_never_closes_the_stage_popup_on_the_main_account(readers, tmp_path):
    c, device, _ = collector(readers, lambda d: HOME_COLLECT, tmp_path, serial=MAIN,
                             close_popups=True, main_collect=True, main_close=True)
    with pytest.raises(Refused, match="is protected"):
        c.guard.tap(Tap("close", (1249, 176), Screen.STAGE_SELECT))
    with pytest.raises(Refused, match="not allowed in this mode"):
        c.guard.back()
    assert device.taps == []


def test_stops_closing_a_popup_that_keeps_coming_back(readers, tmp_path):
    c, device, _ = collector(readers, lambda d: OFFER, tmp_path, close_popups=True, hours=1.0)
    stats = c.run()
    assert stats.closes >= 1 and stats.collects == 0
    for t in device.times:
        assert sum(t <= u < t + CLOSE_WINDOW for u in device.times) <= CLOSE_LIMIT


TRIVIA = "auto/20261113-110415/unknown/110504_659"  # BOOST YOUR REWARDS: "TAP TO CONTINUE", no X


def continue_then_collect(d):
    return [TRIVIA, HOME_COLLECT][min(len(d.taps), 1)] if len(d.taps) < 2 else HOME_WAIT


def test_tap_to_continue_screen_is_read_as_rewards(readers):
    # The smaller mixed-case "Tap to Continue" (continue_text_small) was only seen on the main
    # account, so no test frame has it.
    assert readers.screens.classify(frame(TRIVIA)).screen is Screen.REWARDS


def test_taps_through_tap_to_continue_then_collects(readers, tmp_path):
    c, device, _ = collector(readers, continue_then_collect, tmp_path, tap_continue=True)
    stats = c.run()
    assert stats.closes == 1 and stats.collects == 1
    tap, _ = device.taps
    assert (int(tap[-2]), int(tap[-1])) == (800, 842)
    assert not any("keyevent" in " ".join(map(str, c)) for c in device.commands)  # never back


def test_main_account_taps_to_continue_only_with_its_own_go_ahead(readers, tmp_path):
    c, device, _ = collector(readers, continue_then_collect, tmp_path / "no", serial=MAIN,
                             tap_continue=True, main_collect=True)
    stats = c.run()
    assert device.taps == [] and stats.stop == "3 refused taps in a row"
    c, device, _ = collector(readers, continue_then_collect, tmp_path / "yes", serial=MAIN,
                             tap_continue=True, main_collect=True, main_continue=True)
    stats = c.run()
    assert stats.closes == 1 and stats.collects == 1
    # Still nothing else: not the floor of another screen, not back.
    with pytest.raises(Refused):
        c.guard.tap(Tap("anywhere", (800, 842), Screen.WIN))


SCENE_VIEW = "auto/20261115-090637/unknown/091303_700"  # the scene, coin bar and stars only, no buttons


def back_then_collect(d):
    backs = sum("keyevent" in " ".join(map(str, c)) for c in d.commands)
    taps = [c for c in d.taps if "keyevent" not in c]
    return SCENE_VIEW if not backs else (HOME_COLLECT if not taps else HOME_WAIT)


def test_scene_view_gets_one_back_then_collects(readers, tmp_path):
    assert readers.screens.classify(frame(SCENE_VIEW)).screen is Screen.SCENE_VIEW
    c, device, _ = collector(readers, back_then_collect, tmp_path, scene_back=True)
    stats = c.run()
    backs = [cmd for cmd in device.commands if "keyevent" in " ".join(map(str, cmd))]
    assert len(backs) == 1 and stats.collects == 1


def test_main_account_presses_back_only_on_the_scene_view_and_only_with_its_go_ahead(readers, tmp_path):
    c, device, _ = collector(readers, back_then_collect, tmp_path / "no", serial=MAIN, scene_back=True,
                             main_collect=True)
    stats = c.run()
    assert not any("keyevent" in " ".join(map(str, cmd)) for cmd in device.commands)
    assert stats.stop == "3 refused taps in a row"
    c, device, _ = collector(readers, back_then_collect, tmp_path / "yes", serial=MAIN, scene_back=True,
                             main_collect=True, main_back=True)
    stats = c.run()
    assert stats.collects == 1
    # Never back on anything else there: a pop-up, a tap-to-continue screen, home.
    for other in (OFFER, TRIVIA, HOME_COLLECT):
        c, device, _ = collector(readers, lambda d, o=other: o, tmp_path / "other", serial=MAIN,
                                 scene_back=True, main_collect=True, main_back=True)
        with pytest.raises(Refused):
            c.guard.back()
        assert not any("keyevent" in " ".join(map(str, cmd)) for cmd in device.commands)
