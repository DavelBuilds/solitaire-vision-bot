"""The orchestrator (M6) on recorded frames, with a scripted device and a fake clock."""

import random
from dataclasses import replace
from pathlib import Path

import cv2
import pytest

from conftest import FRAMES
from dsbot.advisor import Advisor
from dsbot.device.adb import AdbDevice
from dsbot.orchestrator import Orchestrator, RunConfig, loop
from dsbot.safety import MAIN, THROWAWAY, Guard, Policy
from dsbot.solver import GreedySolver

ROOT = Path(__file__).resolve().parent.parent

HOME_WAIT = "20261108-184837/000001"  # 14,880 coins, Next Bonus in 58:52
HOME_COLLECT = "20261108-194331/000130"
STAGE = "auto/20261115-090637/091441_807"  # 2,100 to play
NEW_ITEM = "20261108-191405/000003"
UNKNOWN = "20261108-185140/000048"
TRANSITION = "20261108-185140/000045"
OFFER = "20261108-201021/000103"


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
    """Shows whatever `script(device)` says: it sees the taps made so far and the clock."""

    def __init__(self, script, clock):
        super().__init__(serial=THROWAWAY, adb_path="adb")
        self.script, self.clock = script, clock
        self.commands = []
        self.cache = {}

    @property
    def taps(self):
        return [c for c in self.commands if "input" in c]

    def screenshot(self):
        self.clock.now += 0.5  # a screenshot takes time
        key = self.script(self)
        if key not in self.cache:
            self.cache[key] = frame(key)
        return self.cache[key]

    def connect(self):
        pass

    def game_in_front(self):
        return True

    def _run(self, *args, timeout=15):
        self.commands.append(args)
        return b""


@pytest.fixture(scope="module")
def advisor():
    return Advisor.load(ROOT, entry=2300)


class LowCoins:
    """The HUD reader, but home shows `coins` (no recorded frame has too few for its stage)."""

    def __init__(self, huds, coins):
        self.huds, self.coins = huds, coins

    def read_home(self, image):
        return replace(self.huds.read_home(image), coins=self.coins)

    def __getattr__(self, name):
        return getattr(self.huds, name)


def orchestrate(advisor, script, tmp_path, huds=None, **config):
    clock = Clock()
    device = ScriptedDevice(script, clock)
    huds = huds or advisor.huds
    policy = Policy(serials=frozenset({THROWAWAY}), main=frozenset({MAIN}), stop_file=tmp_path / "STOP",
                    max_spend_level=0, max_spend_session=0)
    guard = Guard(device, advisor.screens, huds, advisor.boards, policy, log_dir=tmp_path, clock=clock)
    solver = GreedySolver()
    adv = Advisor(advisor.screens, advisor.boards, huds, solver=solver, entry=2300)
    config.setdefault("minutes", None)
    orch = Orchestrator(device, adv, guard, solver, RunConfig(**config), out=tmp_path,
                        clock=clock, sleep=clock.sleep, rng=random.Random(1), log=lambda m: None)
    return orch, device, clock


@pytest.fixture
def short(monkeypatch):
    monkeypatch.setattr(loop, "STALL", 20.0)
    monkeypatch.setattr(loop, "UNKNOWN_BACK", 5.0)


def test_waits_on_home_for_collect_when_it_cannot_pay(advisor, tmp_path, short):
    def script(d):
        if not d.taps:
            return STAGE  # costs 2,100; the balance reads 1,000
        if len(d.taps) == 1:
            return HOME_WAIT if d.clock.now < 1600 else HOME_COLLECT
        return TRANSITION

    orch, device, clock = orchestrate(advisor, script, tmp_path, huds=LowCoins(advisor.huds, 1000))
    stats = orch.run()
    buttons = [orch_row["button"] for orch_row in _guard_rows(tmp_path) if orch_row["outcome"] == "tapped"]
    assert buttons == ["close", "collect"]  # never the level button while it cannot pay
    assert stats.collects == 1 and stats.waited_minutes >= 9
    assert stats.stop.startswith("stuck")  # the transition never ends here


def test_dismisses_a_dialog_it_did_not_open_with_play(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: NEW_ITEM if not d.taps else TRANSITION, tmp_path)
    stats = orch.run()
    assert stats.dialogs == 1
    (_, _, _, _, _, x, y), = device.taps
    assert abs(int(x) - 801) <= 5 and abs(int(y) - 712) <= 5


def test_unknown_screen_is_saved_then_backed_out_of_then_stops(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: UNKNOWN, tmp_path)
    stats = orch.run()
    assert stats.backs == 2 and "unknown screen after 2 backs" in stats.stop
    assert [c[-1] for c in device.taps] == ["KEYCODE_BACK", "KEYCODE_BACK"]
    assert stats.unknown_frames >= 1 and any((tmp_path / "unknown").glob("*.png"))


def test_a_popup_that_keeps_coming_back_is_a_loop(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: OFFER, tmp_path)
    stats = orch.run()
    assert stats.popups == loop.LOOP_MAX and stats.stop.startswith("loop: close on popup")


def test_time_up_between_levels_taps_nothing(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: HOME_COLLECT, tmp_path, minutes=0)
    stats = orch.run()
    assert stats.stop == "0 minutes up" and device.taps == []
    assert (tmp_path / "summary.json").exists()


def test_time_up_mid_level_gets_the_grace_time(advisor, tmp_path, monkeypatch):
    monkeypatch.setattr(loop, "STALL", 1e9)
    orch, device, clock = orchestrate(advisor, lambda d: TRANSITION, tmp_path, minutes=0, grace_minutes=0.5)
    orch.in_level = True
    stats = orch.run()
    assert "did not end within 0.5 more" in stats.stop
    assert 30 <= stats.minutes * 60 <= 40


def _guard_rows(folder):
    import json

    return [json.loads(line) for line in (folder / "guard.jsonl").read_text().splitlines()]


GIVE_UP_BOARD = "auto/20261115-090637/094044_448"  # pile empty, +5 for 3,400: given up live


def test_give_up_records_what_was_left(advisor, tmp_path, short):
    import json

    # END LEVEL goes straight to the stage popup on the throwaway (no ARE YOU SURE?).
    orch, device, _ = orchestrate(advisor, lambda d: GIVE_UP_BOARD if not d.taps else STAGE, tmp_path, levels=1)
    stats = orch.run()
    assert stats.gave_up == 1 and stats.stop == "1 levels played"
    (row,) = json.loads((tmp_path / "summary.json").read_text())["give_ups"]
    assert row["cards"] >= 1 and row["pile"] == 0 and row["face_up"] <= row["cards"]
    assert row["draw_offer"] == [5, 3400]
    assert (tmp_path / row["frame"]).exists()


def test_losses_on_a_level_reach_the_solver(advisor, tmp_path, short):
    # DESIGN step 9: each try given up on a level makes a give-up there dearer to the solver.
    orch, _, _ = orchestrate(advisor, lambda d: GIVE_UP_BOARD if not d.taps else STAGE, tmp_path, levels=1)
    orch.level = 165
    orch.level_losses[165] = 2
    orch.run()
    assert orch.level_losses == {165: 3}
    orch.left_to_spend()
    assert orch.solver.config.level_losses == 3
    orch.level = 166
    orch.left_to_spend()
    assert orch.solver.config.level_losses == 0


PIECE_BOARD = "auto/20261112-175309/175614"  # a +3 under two piece tiles, tapped 30 times live
PLAY_BOARD = "auto/20261123-013126/013604_069"  # throwaway: pile, a free wild, waste J♥


def test_a_bonus_under_piece_tiles_is_not_offered(advisor):
    image = frame(PIECE_BOARD)
    board = advisor.boards.read(image)
    (bonus,) = [o for o in board.objects if o.kind == "bonus"]
    assert abs(bonus.center[0] - 800) < 10 and abs(bonus.center[1] - 330) < 10
    assert [board.objects[m].kind for m in bonus.covered_by] == ["piece", "piece"]
    adv = Advisor(advisor.screens, advisor.boards, advisor.huds, solver=GreedySolver(), entry=2300, settle=False)
    _, suggestion = adv.step(image)
    assert suggestion.advice.move.kind.name == "DRAW"


def test_a_card_that_does_not_play_is_ruled_out_for_the_level(advisor, tmp_path, short):
    def script(d):
        if len(d.taps) >= 8:
            (tmp_path / "STOP").touch()
        return PLAY_BOARD  # the board never changes, whatever is tapped

    orch, device, _ = orchestrate(advisor, script, tmp_path)
    stats = orch.run()
    points = [(int(t[-2]), int(t[-1])) for t in device.taps]
    first = points[0]
    same = [p for p in points if abs(p[0] - first[0]) <= 30 and abs(p[1] - first[1]) <= 30]
    assert stats.dead_spots >= 1 and len(same) == loop.DEAD_AFTER
    assert orch.advisor.dead and len(points) > loop.DEAD_AFTER  # it went on with something else


class RestartingDevice(ScriptedDevice):
    """Home ignores the level tap until the game is restarted; then the stage popup shows."""

    def __init__(self, clock):
        super().__init__(lambda d: STAGE if d.restarted else HOME_WAIT, clock)
        self.restarted = False

    def _run(self, *args, timeout=15):
        if "force-stop" in args:
            self.restarted = True
        return super()._run(*args, timeout=timeout)


def test_home_that_ignores_the_level_button_gets_one_restart(advisor, tmp_path, short):
    clock = Clock()
    device = RestartingDevice(clock)
    policy = Policy(serials=frozenset({THROWAWAY}), main=frozenset({MAIN}), stop_file=tmp_path / "STOP",
                    max_spend_level=0, max_spend_session=0, max_restarts=1)
    guard = Guard(device, advisor.screens, advisor.huds, advisor.boards, policy, log_dir=tmp_path, clock=clock)
    solver = GreedySolver()
    adv = Advisor(advisor.screens, advisor.boards, advisor.huds, solver=solver, entry=2300)
    orch = Orchestrator(device, adv, guard, solver, RunConfig(minutes=None, max_restarts=1), out=tmp_path,
                        clock=clock, sleep=clock.sleep, rng=random.Random(1), log=lambda m: None)
    orch.on_stage = lambda image: (tmp_path / "STOP").touch()  # reached the stage: enough
    stats = orch.run()
    levels = device.taps
    assert stats.restarts == 1 and device.restarted
    assert len(levels) == loop.LEVEL_STUCK  # the level taps before the restart
    assert stats.stop == "stop file found"


def test_restart_is_never_allowed_on_the_main_account(advisor, tmp_path):
    from dsbot.safety import Refused

    clock = Clock()
    device = ScriptedDevice(lambda d: HOME_WAIT, clock)
    device.serial = MAIN
    policy = Policy(serials=frozenset({THROWAWAY, MAIN}), main=frozenset({MAIN}), stop_file=tmp_path / "STOP",
                    max_restarts=5)
    guard = Guard(device, advisor.screens, advisor.huds, advisor.boards, policy, log_dir=tmp_path, clock=clock)
    with pytest.raises(Refused, match="is protected"):
        guard.restart_app("test")
    device.serial = THROWAWAY
    guard.policy = replace(policy, only=frozenset({"collect"}))
    with pytest.raises(Refused, match="not allowed in this mode"):
        guard.restart_app("test")
    guard.policy = replace(policy, max_restarts=0)
    with pytest.raises(Refused, match="all used"):
        guard.restart_app("test")
    assert device.commands == []


def test_half_filled_portrait_purple_is_not_a_bonus(advisor):
    # Live 19:20: the unfilled top of a portrait was offered as a "+?" card.
    board = advisor.boards.read(frame("auto/20261112-185008/192052"))
    near = [o for o in board.objects if abs(o.center[0] - 1014) < 20 and abs(o.center[1] - 365) < 20]
    assert [o.kind for o in near] == ["portrait"]
    assert board.objects  # the rest still reads
    assert advisor.boards.read(frame("20261108-185140/000109")).objects  # and a real +3 stays a bonus
    assert any(o.kind == "bonus" and o.bonus == 3 for o in advisor.boards.read(frame("20261108-185140/000109")).objects)


def test_a_waste_card_cut_by_its_glyph_still_reads(advisor):
    # Live 20:05: the mask cleanup cut into a 10♠ on the waste, which then did not read.
    image = cv2.imread(str(FRAMES / "screenshots" / "20261112-waste-10s-unread.png"))
    waste = advisor.boards.read(image).waste
    assert waste is not None and (waste.rank, waste.suit) == ("10", "s")


def test_a_board_that_gives_no_suggestion_stops_the_run(advisor, tmp_path, short, monkeypatch):
    orch, device, clock = orchestrate(advisor, lambda d: PLAY_BOARD, tmp_path)
    monkeypatch.setattr(orch.advisor, "step", lambda image: (loop.Screen.BOARD, None))
    monkeypatch.setattr(loop, "NO_ADVICE", 10.0)  # inside the short STALL of 20 s
    stats = orch.run()
    assert "gave no suggestion" in stats.stop and device.taps == []
    assert list((tmp_path / "unknown").glob("*.png"))


def test_red_runners_whose_chevrons_cut_the_mask_are_seen(advisor):
    # Live 20:42: the 2♥ and 8♦ runners were not seen, so the +3 under the 2♥ looked free.
    board = advisor.boards.read(frame("auto/20261112-203745/204203"))
    cards = {(o.read.rank, o.read.suit): o for o in board.objects if o.kind == "card" and o.read and o.read.known}
    assert ("2", "h") in cards and ("8", "d") in cards
    assert cards[("2", "h")].runner_step == -1 and cards[("8", "d")].runner_step == -1
    (bonus,) = [o for o in board.objects if o.kind == "bonus"]
    two = next(i for i, o in enumerate(board.objects) if o is cards[("2", "h")])
    assert two in bonus.covered_by


DAILY_GIFTS = "screenshots/20261113-daily-gifts"  # live 2026-11-13 10:54: DAY 3 is green


def test_daily_gifts_takes_the_green_day(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: DAILY_GIFTS if not d.taps else TRANSITION, tmp_path)
    orch.run()
    (_, _, _, _, _, x, y), = device.taps
    assert 815 <= int(x) <= 1006 and 358 <= int(y) <= 511  # the DAY 3 tile


def test_daily_gifts_refuses_a_tap_off_the_green_day(advisor, tmp_path):
    from dsbot.safety import Refused, Tap
    from dsbot.vision.screens import Screen
    orch, device, _ = orchestrate(advisor, lambda d: DAILY_GIFTS, tmp_path)
    with pytest.raises(Refused):
        orch.guard._check(Tap("day", (470, 450), Screen.DAILY_GIFTS), frame(DAILY_GIFTS), False)  # a ticked day
    with pytest.raises(Refused):
        orch.guard._check(Tap("anywhere", (800, 800), Screen.DAILY_GIFTS), frame(DAILY_GIFTS), False)


class CrashedDevice(RestartingDevice):
    """Shows a screen it cannot read, with the game not in front, until it is restarted."""

    def __init__(self, clock):
        ScriptedDevice.__init__(self, lambda d: STAGE if d.restarted else UNKNOWN, clock)
        self.restarted = False

    def game_in_front(self):
        return self.restarted


def crash_run(advisor, tmp_path, device, serial=THROWAWAY):
    clock = device.clock
    policy = Policy(serials=frozenset({serial}), main=frozenset({MAIN}), stop_file=tmp_path / "STOP",
                    max_spend_level=0, max_spend_session=0, max_restarts=1)
    guard = Guard(device, advisor.screens, advisor.huds, advisor.boards, policy, log_dir=tmp_path, clock=clock)
    solver = GreedySolver()
    adv = Advisor(advisor.screens, advisor.boards, advisor.huds, solver=solver, entry=2300)
    orch = Orchestrator(device, adv, guard, solver, RunConfig(minutes=None, max_restarts=1), out=tmp_path,
                        clock=clock, sleep=clock.sleep, rng=random.Random(1), log=lambda m: None)
    orch.on_stage = lambda image: (tmp_path / "STOP").touch()
    return orch.run()


def test_a_crashed_game_is_restarted_not_backed_out_of(advisor, tmp_path, short):
    device = CrashedDevice(Clock())
    stats = crash_run(advisor, tmp_path, device)
    assert stats.restarts == 1 and device.restarted and stats.backs == 0
    assert stats.stop == "stop file found"


def test_a_game_in_front_that_shows_an_unknown_screen_still_gets_back(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: UNKNOWN, tmp_path, max_restarts=1)
    stats = orch.run()
    assert stats.restarts == 0 and stats.backs == 2


def test_boost_your_rewards_is_tapped_through(advisor, tmp_path, short):
    boost = "screenshots/20261113-boost-your-rewards"
    assert advisor.screens.classify(frame(boost)).screen.value == "rewards"
    orch, device, _ = orchestrate(advisor, lambda d: boost if not d.taps else TRANSITION, tmp_path)
    orch.run()
    (_, _, _, _, _, x, y), = device.taps
    assert abs(int(x) - loop.WIN_TAP[0]) <= 10 and abs(int(y) - loop.WIN_TAP[1]) <= 10


class Answers(AdbDevice):
    def __init__(self, pid, window):
        super().__init__(serial=THROWAWAY, adb_path="adb")
        self.pid, self.window = pid, window

    def _run(self, *args, timeout=15):
        return self.pid if "pidof" in args else self.window


GAME_FOCUS = b"  mCurrentFocus=Window{4dc3ae9 u0 com.superplaystudios.disneysolitairedreams/com.superplaystudios.disneysolitairedreams.DominoMainActivity}\r\n"


@pytest.mark.parametrize("pid, window, expected", [
    (b"8326\r\n", GAME_FOCUS, True),
    (b"", GAME_FOCUS, False),  # crashed: no process
    (b"8326\r\n", b"  mCurrentFocus=Window{1 u0 com.bluestacks.launcher/com.android.launcher3.Launcher}\n", False),
    (b"8326\r\n", b"  mCurrentFocus=Window{2 u0 Application Not Responding: com.superplaystudios.disneysolitairedreams}\n", False),
    (b"8326\r\n", b"  mCurrentFocus=null\n", None),
])
def test_game_in_front_reads_the_window_focus(pid, window, expected):
    assert Answers(pid, window).game_in_front() is expected


def test_daily_gifts_takes_a_purple_day_too(advisor, tmp_path, short):
    purple = "screenshots/20261114-daily-gifts-purple"  # live 2026-11-14 18:06: DAY 4 is purple
    orch, device, _ = orchestrate(advisor, lambda d: purple if not d.taps else TRANSITION, tmp_path)
    orch.run()
    (_, _, _, _, _, x, y), = device.taps
    assert 374 <= int(x) <= 565 and 557 <= int(y) <= 713  # the DAY 4 tile, left of the second row


MEGA_TUTORIAL = "screenshots/20261114-stage-mega-tutorial"  # live 2026-11-14 18:31: PLAY ignored
FREE_TAG = "screenshots/20261114-stage-free-tag-centred"


def above_base(key):
    """A stage popup with the - button lit (no recorded frame has a tier above the base yet)."""
    from dsbot.vision.hud import MULTIPLIER_MINUS
    image = frame(key).copy()
    y0, y1, x0, x1 = MULTIPLIER_MINUS
    image[y0:y1, x0:x1] = (255, 128, 0)  # the blue of the + button
    return image


EPIC_TUTORIAL = "auto/20261205-000012/001834_329_tapped_play_stage"  # level 150, live 2026-12-05: PLAY ignored 8 times


@pytest.mark.parametrize("tutorial", [MEGA_TUTORIAL, EPIC_TUTORIAL])
def test_mega_tutorial_gets_its_plus_tap(advisor, tmp_path, short, tutorial):
    from dsbot.vision.hud import MULTIPLIER_PLUS
    orch, device, _ = orchestrate(advisor, lambda d: tutorial if not d.taps else TRANSITION, tmp_path)
    orch.run()
    (_, _, _, _, _, x, y), = device.taps
    y0, y1, x0, x1 = MULTIPLIER_PLUS
    assert x0 <= int(x) <= x1 and y0 <= int(y) <= y1


def test_plus_is_refused_without_the_tutorial_and_minus_at_the_base(advisor, tmp_path):
    from dsbot.safety import Refused, Tap
    from dsbot.vision.screens import Screen
    orch, _, _ = orchestrate(advisor, lambda d: FREE_TAG, tmp_path)
    with pytest.raises(Refused, match="tutorial"):
        orch.guard._check(Tap("tier_up", (1057, 675), Screen.STAGE_SELECT), frame(FREE_TAG), False)
    with pytest.raises(Refused, match="above the base"):
        orch.guard._check(Tap("tier_down", (542, 675), Screen.STAGE_SELECT), frame(FREE_TAG), False)


def test_play_above_the_base_tier_is_refused_and_minus_comes_first(advisor, tmp_path, short):
    from dsbot.safety import Refused, Tap
    from dsbot.vision.hud import MULTIPLIER_MINUS
    from dsbot.vision.screens import Screen
    image = above_base(FREE_TAG)
    orch, device, _ = orchestrate(advisor, lambda d: FREE_TAG, tmp_path)
    with pytest.raises(Refused, match="above the base"):
        orch.guard._check(Tap("play_stage", (803, 677), Screen.STAGE_SELECT, 0), image, False)
    assert orch.guard._check(Tap("tier_down", (542, 675), Screen.STAGE_SELECT), image, False) == 0
    device.cache["lit"] = image
    orch, device, _ = orchestrate(advisor, lambda d: "lit" if not d.taps else TRANSITION, tmp_path)
    device.cache["lit"] = image
    orch.run()
    (_, _, _, _, _, x, y), = device.taps
    y0, y1, x0, x1 = MULTIPLIER_MINUS
    assert x0 <= int(x) <= x1 and y0 <= int(y) <= y1


def test_after_plus_play_waits_for_minus(advisor, tmp_path, short):
    # The tutorial tap raises the tier; the next popup (whatever its - looks like) gets - first.
    from dsbot.vision.hud import MULTIPLIER_MINUS
    script = lambda d: MEGA_TUTORIAL if len(d.taps) == 0 else (FREE_TAG if len(d.taps) < 3 else TRANSITION)
    orch, device, _ = orchestrate(advisor, script, tmp_path)
    orch.run()
    xs = [int(t[5]) for t in device.taps]
    y0, y1, x0, x1 = MULTIPLIER_MINUS
    assert xs[0] > 1000 and x0 <= xs[1] <= x1 and 700 <= xs[2] <= 900  # +, then -, then PLAY


FREE_ROUND = "screenshots/20261115-stage-tier2"  # tutorial step 2: Mega chosen, hand on PLAY, "for free"


def test_tutorial_free_round_is_played_at_mega(advisor, tmp_path, short):
    stage = advisor.huds.read_stage(frame(FREE_ROUND))
    assert stage.above_base  # the - button really is blue above the base
    orch, device, _ = orchestrate(advisor, lambda d: FREE_ROUND if not d.taps else TRANSITION, tmp_path)
    stats = orch.run()
    (_, _, _, _, _, x, y), = device.taps
    assert abs(int(x) - stage.play_at[0]) <= 10 and abs(int(y) - stage.play_at[1]) <= 10
    assert stats.entries == 0


@pytest.mark.parametrize("name, expected", [
    ("20261115-ring-7h-7c-on-6s", {("7", "h"), ("7", "c")}),  # waste 6♠: both play
    ("20261115-ring-6s-on-7c", {("6", "s")}),  # waste 7♣: 6♠ plays (given up 8 times on this deal)
])
def test_cards_tilted_45_degrees_in_the_ring_are_seen(advisor, name, expected):
    # Live 2026-11-15: on the ring layout a face tilted about 45 degrees loses its index corner
    # to the mask cleanup and picks up the rest of a +3 glyph, so it was not seen; 11 of 35
    # give-ups had a playable card.
    image = cv2.imread(str(FRAMES / "screenshots" / f"{name}.png"))
    board = advisor.boards.read(image)
    cards = {(o.read.rank, o.read.suit) for o in board.objects if o.kind == "card" and o.read and o.read.known}
    assert expected <= cards
    adv = Advisor(advisor.screens, advisor.boards, advisor.huds, solver=GreedySolver(), entry=2100)
    adv.step(image)
    _, suggestion = adv.step(image)  # settled on the second look
    assert suggestion is not None and suggestion.text.startswith("play"), suggestion and suggestion.text


WELCOME_BACK = "screenshots/20261123-welcome-back"  # live 2026-11-23 01:05: auto mode stopped here


def test_welcome_back_taps_claim(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: WELCOME_BACK if not d.taps else TRANSITION, tmp_path)
    orch.run()
    (_, _, _, _, _, x, y), = device.taps
    assert 626 <= int(x) <= 948 and 723 <= int(y) <= 820  # the green CLAIM


def test_welcome_back_refuses_anything_but_claim(advisor, tmp_path):
    from dsbot.safety import Refused, Tap
    from dsbot.vision.screens import Screen
    orch, device, _ = orchestrate(advisor, lambda d: WELCOME_BACK, tmp_path)
    with pytest.raises(Refused):
        orch.guard._check(Tap("claim", (790, 340), Screen.CLAIM), frame(WELCOME_BACK), False)  # a reward tile
    with pytest.raises(Refused):
        orch.guard._check(Tap("anywhere", (800, 800), Screen.CLAIM), frame(WELCOME_BACK), False)


CHRISTMAS_SPARK = "screenshots/20261123-christmas-spark-claim"  # live 2026-11-23 01:20: a free album gift


def test_any_free_gift_with_claim_is_claimed(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: CHRISTMAS_SPARK if not d.taps else TRANSITION, tmp_path)
    orch.run()
    (_, _, _, _, _, x, y), = device.taps
    assert 657 <= int(x) <= 957 and 679 <= int(y) <= 810  # its green CLAIM


def test_green_play_buttons_are_not_claim():
    from dsbot.vision.screens import claim_button
    for key in ("screenshots/20261114-stage-mega-tutorial", "screenshots/20261115-stage-tier2",
                STAGE):
        assert claim_button(frame(key)) is None


@pytest.mark.parametrize("passing", [HOME_COLLECT, OFFER])
def test_a_screen_read_in_passing_is_not_tapped(advisor, tmp_path, short, passing):
    # Live 2026-12-03: home or a popup read on one frame, gone by the guard's re-check (refused).
    # Home or the popup for one screenshot at a time, between transitions: it never settles.
    shots = []

    def script(d):
        shots.append(d.clock.now)
        return passing if len(shots) % 2 else TRANSITION

    orch, device, _ = orchestrate(advisor, script, tmp_path, minutes=1)
    stats = orch.run()
    assert device.taps == [] and stats.stop == "1 minutes up"


@pytest.mark.parametrize("still, button, wait", [(HOME_COLLECT, "collect", loop.SETTLE_HOME),
                                                 (OFFER, "close", loop.SETTLE_POPUP)])
def test_a_settled_screen_is_tapped_after_its_wait(advisor, tmp_path, short, still, button, wait):
    shots = []

    def script(d):
        if d.taps:
            (tmp_path / "STOP").touch()
        else:
            shots.append(d.clock.now)
        return still

    orch, device, _ = orchestrate(advisor, script, tmp_path)
    orch.run()
    assert len(device.taps) == 1 and shots[-1] - shots[0] >= wait
    assert (tmp_path / "guard.jsonl").read_text().count(f'"button": "{button}"') == 1


# ---- loading splash, stage popup with its cost unfilled, scene tutorial (DESIGN 4, 4b, 4c) -------

LOADING = "screenshots/20261204-loading-splash"  # live 2026-12-04 01:06: two backs, then a stop
STAGE_UNFILLED = "auto/20261204-235857/235917_175"  # "Level", "cost {0}{1}": PLAY refused 5 times
SCENE_HINT = "auto/20261205-005717/unknown/014825_056"  # "Let's bring this scene to life!"


class LoadingDevice(RestartingDevice):
    """The splash until the game is restarted, or for good."""

    def __init__(self, clock, until=None):
        ScriptedDevice.__init__(self, lambda d: STAGE if d.restarted or (until and d.clock.now >= until) else LOADING, clock)
        self.restarted = False


def test_the_loading_splash_is_waited_out_without_back(advisor, tmp_path, short):
    device = LoadingDevice(Clock(), until=1000 + 200)  # loads for 200 s, past STALL and UNKNOWN_BACK
    stats = crash_run(advisor, tmp_path, device)
    assert stats.backs == 0 and stats.restarts == 0 and not device.taps
    assert stats.stop == "stop file found"


def test_a_splash_that_never_ends_gets_a_restart(advisor, tmp_path, short):
    device = LoadingDevice(Clock())
    stats = crash_run(advisor, tmp_path, device)
    assert stats.restarts == 1 and device.restarted and stats.backs == 0
    assert stats.stop == "stop file found"


def test_a_stage_popup_with_its_cost_unfilled_is_closed_not_played(advisor, tmp_path, short):
    def script(d):
        if len(d.taps) >= 2:
            (tmp_path / "STOP").touch()
        return STAGE_UNFILLED if len(d.taps) < 2 else TRANSITION

    orch, device, _ = orchestrate(advisor, script, tmp_path)
    stats = orch.run()
    log = (tmp_path / "guard.jsonl").read_text()
    assert '"button": "close"' in log and "play_stage" not in log
    assert stats.refused == 0


def test_the_unfilled_popup_is_closed_only_a_few_times(advisor, tmp_path, short):
    orch, device, _ = orchestrate(advisor, lambda d: STAGE_UNFILLED, tmp_path)
    stats = orch.run()
    log = (tmp_path / "guard.jsonl").read_text()
    assert log.count('"button": "close"') == loop.MAX_UNREAD_STAGE_CLOSES
    assert stats.stop.startswith("5 refused taps")  # then PLAY, refused at an unread cost, as before


def test_the_scene_tutorial_gets_its_scene_tap(advisor, tmp_path, short):
    from dsbot.vision.hud import SCENE_BUTTON

    def script(d):
        if d.taps:
            (tmp_path / "STOP").touch()
        return SCENE_HINT

    orch, device, _ = orchestrate(advisor, script, tmp_path)
    stats = orch.run()
    (_, _, _, _, _, x, y), = device.taps
    y0, y1, x0, x1 = SCENE_BUTTON
    assert x0 <= int(x) <= x1 and y0 <= int(y) <= y1 and stats.backs == 0


def test_scene_is_refused_off_the_tutorial(advisor, tmp_path):
    from dsbot.safety import Refused, Tap
    from dsbot.vision.screens import Screen
    orch, _, _ = orchestrate(advisor, lambda d: HOME_WAIT, tmp_path)
    with pytest.raises(Refused, match="scene"):
        orch.guard._check(Tap("scene", (125, 780), Screen.HOME), frame(HOME_WAIT), False)
    with pytest.raises(Refused, match="SCENE button"):
        orch.guard._check(Tap("scene", (800, 450), Screen.SCENE_HINT), frame(SCENE_HINT), False)


CHEF_INTRO = "auto/20261206-004251/unknown/013518_130"  # "CHEF'S KITCHEN IS OPEN", COOK!, no X


def test_the_chef_intro_gets_its_cook_tap(advisor, tmp_path, short):
    from dsbot.vision.screens import COOK_BUTTON

    def script(d):
        if d.taps:
            (tmp_path / "STOP").touch()
        return CHEF_INTRO

    orch, device, _ = orchestrate(advisor, script, tmp_path)
    stats = orch.run()
    (_, _, _, _, _, x, y), = device.taps
    y0, y1, x0, x1 = COOK_BUTTON
    assert x0 <= int(x) <= x1 and y0 <= int(y) <= y1 and stats.backs == 0


def test_cook_is_refused_off_the_chef_intro(advisor, tmp_path):
    from dsbot.safety import Refused, Tap
    from dsbot.vision.screens import COOK_AT, Screen
    orch, _, _ = orchestrate(advisor, lambda d: HOME_WAIT, tmp_path)
    with pytest.raises(Refused, match="cook"):
        orch.guard._check(Tap("cook", COOK_AT, Screen.HOME), frame(HOME_WAIT), False)
    with pytest.raises(Refused, match="COOK"):
        orch.guard._check(Tap("cook", (800, 450), Screen.CHEF_INTRO), frame(CHEF_INTRO), False)
