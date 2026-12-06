"""The safety layer (DESIGN.md 3b, Rules 1-8), on recorded frames with a fake device."""

import json
from pathlib import Path

import cv2
import pytest

from conftest import FRAMES, throwaway
from dsbot.advisor import Advisor
from dsbot.device.adb import AdbDevice, AdbError
from dsbot.safety import MAIN, THROWAWAY, Guard, Policy, Refused, Tap
from dsbot.vision.screens import Screen

ROOT = Path(__file__).resolve().parent.parent


def frame(key: str):
    run, number = key.rsplit("/", 1)
    folder = FRAMES / run
    found = next(folder.glob(f"{number}_*.png"), None) or folder / f"{number}.png"
    if not found.exists():
        found = folder / f"{number}.png"
    return cv2.imread(str(found))


BOARD = "auto/20261112-185008/give_ups/193310"  # empty pile, +5 for 2,900, END LEVEL showing, 50,916 coins
BOARD_PILE = "auto/20261123-013126/013604_069"  # throwaway: pile, a free wild, waste J♥
FREE_DRAWS = "auto/20261123-013126/015724_523"  # free +5 (red badge), END LEVEL
OFFER = "20261108-201021/000103"
HOME_COLLECT = "20261108-194331/000130"
STAGE = "auto/20261115-090637/091441_807"  # 2,100 to play, with the multiplier
ARE_YOU_SURE = "auto/20261112-185008/192440_168"
WIN = "auto/20261111-032433/033139_689"


class FakeDevice(AdbDevice):
    def __init__(self, image, serial=THROWAWAY):
        super().__init__(serial=serial, adb_path="adb")
        self.image = image
        self.commands = []

    def screenshot(self):
        return self.image

    def _run(self, *args, timeout=15):
        self.commands.append(args)
        return b""


@pytest.fixture(scope="module")
def readers():
    return Advisor.load(ROOT, entry=2300, settle=False)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 1.0
        return self.now


def guard(readers, key, serial=THROWAWAY, tmp=None, **policy):
    device = FakeDevice(frame(key), serial)
    policy.setdefault("stop_file", Path("/nonexistent/STOP"))
    policy.setdefault("serials", frozenset({THROWAWAY}))
    policy.setdefault("main", frozenset({MAIN}))
    return Guard(device, readers.screens, readers.huds, readers.boards, Policy(**policy), log_dir=tmp, clock=Clock())


def taps(g):
    return [c for c in g.device.commands if "input" in c]


# ---- the device ---------------------------------------------------------------------------------


def test_device_will_not_tap_by_itself():
    device = FakeDevice(None)
    with pytest.raises(AdbError):
        device.tap(100, 100)
    with pytest.raises(AdbError):
        device._guarded_tap(100, 100, object())
    assert device.commands == []


def test_main_account_is_record_only(readers):
    g = guard(readers, BOARD_PILE, serial=MAIN)
    with pytest.raises(Refused, match="is protected"):
        g.tap(Tap("draw", (700, 780), Screen.BOARD))
    with pytest.raises(Refused, match="is protected"):
        g.back()
    assert taps(g) == []


def test_main_account_collect_needs_collector_mode(readers):
    with pytest.raises(Refused, match="is protected"):
        guard(readers, HOME_COLLECT, serial=MAIN).tap(Tap("collect", (805, 813), Screen.HOME))
    g = guard(readers, HOME_COLLECT, serial=MAIN, main_collect=True)
    g.tap(Tap("collect", (805, 813), Screen.HOME))
    assert taps(g) == [("-s", MAIN, "shell", "input", "tap", "805", "813")]
    with pytest.raises(Refused, match="is protected"):
        g.tap(Tap("level", (1490, 780), Screen.HOME))  # Collector mode allows COLLECT only


def test_unknown_device_refused(readers):
    with pytest.raises(Refused, match="not an allowed device"):
        guard(readers, BOARD_PILE, serial="127.0.0.1:5575").tap(Tap("draw", (700, 780), Screen.BOARD))


def test_stop_file(readers, tmp_path):
    stop = tmp_path / "STOP"
    stop.touch()
    with pytest.raises(Refused, match="stop file"):
        guard(readers, BOARD_PILE, stop_file=stop).tap(Tap("draw", (700, 780), Screen.BOARD))


# ---- classify before every tap (Rule 6) ---------------------------------------------------------


def test_screen_must_be_the_one_expected(readers):
    g = guard(readers, OFFER)
    with pytest.raises(Refused, match="expected board, the screen is popup"):
        g.tap(Tap("draw", (700, 780), Screen.BOARD))
    assert taps(g) == []


def test_offer_permits_only_its_close_x(readers):
    g = guard(readers, OFFER)
    result = readers.screens.classify(g.device.image)
    with pytest.raises(Refused, match="not permitted on popup"):
        g.tap(Tap("play", (800, 600), Screen.POPUP))
    with pytest.raises(Refused, match="no close X"):
        g.tap(Tap("close", (800, 600), Screen.POPUP))
    g.tap(Tap("close", result.close.at, Screen.POPUP))
    g.back()
    assert len(taps(g)) == 2


def test_back_refused_on_a_board(readers):
    with pytest.raises(Refused, match="back is not permitted on board"):
        guard(readers, BOARD_PILE).back()


def test_home_permits_collect_and_level_only(readers):
    g = guard(readers, HOME_COLLECT)
    with pytest.raises(Refused, match="not permitted on home"):
        g.tap(Tap("close", (1500, 80), Screen.HOME))
    with pytest.raises(Refused, match="no COLLECT"):
        g.tap(Tap("collect", (300, 300), Screen.HOME))
    g.tap(Tap("collect", (805, 813), Screen.HOME))


# ---- the board ----------------------------------------------------------------------------------


def test_card_taps_must_land_on_a_free_card(readers):
    g = guard(readers, BOARD_PILE)
    board = readers.boards.read(g.device.image)
    free = next(o for o in board.objects if o.kind == "card" and not o.covered_by)
    g.tap(Tap("card", tuple(int(v) for v in free.center), Screen.BOARD))
    with pytest.raises(Refused, match="no free card"):
        g.tap(Tap("card", (60, 450), Screen.BOARD))


def test_draw_tap_on_the_pile(readers):
    g = guard(readers, BOARD_PILE)
    g.tap(Tap("draw", (700, 780), Screen.BOARD))
    with pytest.raises(Refused, match="no draw pile"):
        g.tap(Tap("draw", (1200, 780), Screen.BOARD))


def test_draw_on_an_empty_pile_is_a_buy(readers):
    # The blue +N card sits where the pile was: tapping it as a "draw" would spend 2,900.
    with pytest.raises(Refused, match="pile is empty"):
        guard(readers, BOARD).tap(Tap("draw", (750, 770), Screen.BOARD))


def test_buys_refused_by_default(readers):
    g = guard(readers, BOARD, reserve=2300)
    with pytest.raises(Refused, match="level cap"):
        g.tap(Tap("buy_draws", (750, 770), Screen.BOARD))
    assert taps(g) == []


def test_buy_within_the_caps(readers):
    g = guard(readers, BOARD, reserve=2300, max_spend_level=5000, max_spend_session=5000)
    with pytest.raises(Refused, match="not the 4,600 expected"):
        g.tap(Tap("buy_draws", (750, 770), Screen.BOARD, price=4600))
    g.tap(Tap("buy_draws", (750, 770), Screen.BOARD, price=2900))
    assert g.spend.level == 2900
    with pytest.raises(Refused, match="level cap"):
        g.tap(Tap("buy_draws", (750, 770), Screen.BOARD))
    g.new_level()
    with pytest.raises(Refused, match="session cap"):
        g.tap(Tap("buy_draws", (750, 770), Screen.BOARD))


def test_reserve(readers):
    # 50,916 coins: a 2,900 buy would leave 48,016.
    g = guard(readers, BOARD, reserve=80000, max_spend_level=None, max_spend_session=None)
    with pytest.raises(Refused, match="reserve"):
        g.tap(Tap("buy_draws", (750, 770), Screen.BOARD))


def test_free_uses_cost_nothing(readers):
    g = guard(readers, FREE_DRAWS)  # caps of 0 still allow a free +5
    g.tap(Tap("buy_draws", (750, 770), Screen.BOARD))
    g = guard(readers, BOARD_PILE)
    g.tap(Tap("wild", (1500, 720), Screen.BOARD))  # free wild
    assert g.spend.session == 0


def test_undo_is_never_tapped(readers):
    with pytest.raises(Refused, match="not permitted|never used"):
        guard(readers, BOARD_PILE).tap(Tap("undo", (1090, 750), Screen.BOARD))


def test_end_level_and_give_up_only_on_the_exit_path(readers):
    g = guard(readers, BOARD)
    with pytest.raises(Refused, match="exit path"):
        g.tap(Tap("end_level", (470, 820), Screen.BOARD))
    g.tap(Tap("end_level", (470, 820), Screen.BOARD), exit_path=True)
    g = guard(readers, ARE_YOU_SURE)
    with pytest.raises(Refused, match="not permitted on board_dialog"):
        g.tap(Tap("give_up", (636, 676), Screen.BOARD_DIALOG))
    with pytest.raises(Refused, match="GIVE UP"):
        g.tap(Tap("give_up", (970, 676), Screen.BOARD_DIALOG), exit_path=True)  # that is PLAY
    g.tap(Tap("give_up", (636, 676), Screen.BOARD_DIALOG), exit_path=True)
    g.tap(Tap("play", (970, 676), Screen.BOARD_DIALOG))


def test_dialog_play_found_where_it_is(readers):
    # NEW ITEM! and NEW CARD! centre their PLAY; ARE YOU SURE? has it right of GIVE UP.
    from dsbot.safety import dialog_play_button

    for key, at in [("20261108-191405/000003", (801, 712)), ("20261108-194331/000537", (801, 712)),
                    (ARE_YOU_SURE, (972, 682))]:
        g = guard(readers, key)
        y0, y1, x0, x1 = dialog_play_button(g.device.image)
        assert abs((x0 + x1) // 2 - at[0]) <= 3 and abs((y0 + y1) // 2 - at[1]) <= 3, key
        with pytest.raises(Refused, match="dialog's PLAY"):
            g.tap(Tap("play", (636, 676), Screen.BOARD_DIALOG))  # where GIVE UP would be
        g.tap(Tap("play", at, Screen.BOARD_DIALOG))


# ---- stage popup and win ------------------------------------------------------------------------


def test_stage_play_checks_the_cost(readers):
    g = guard(readers, STAGE)
    stage = readers.huds.read_stage(g.device.image)
    with pytest.raises(Refused, match="not the 4,600 expected"):
        g.tap(Tap("play_stage", stage.play_at, Screen.STAGE_SELECT, price=4600))
    with pytest.raises(Refused, match="no PLAY"):
        g.tap(Tap("play_stage", (300, 300), Screen.STAGE_SELECT))
    g.tap(Tap("play_stage", stage.play_at, Screen.STAGE_SELECT, price=2100))


def test_win_tap_stays_on_the_empty_floor(readers):
    g = guard(readers, WIN)
    with pytest.raises(Refused, match="empty floor"):
        g.tap(Tap("anywhere", (300, 200), Screen.WIN))
    g.tap(Tap("anywhere", (800, 800), Screen.WIN))


# ---- pacing and the log -------------------------------------------------------------------------


def test_taps_too_fast(readers):
    g = guard(readers, BOARD_PILE, min_interval=5.0)
    g.tap(Tap("draw", (700, 780), Screen.BOARD))
    with pytest.raises(Refused, match="too close"):
        g.tap(Tap("draw", (700, 780), Screen.BOARD))


def test_every_decision_is_logged(readers, tmp_path):
    g = guard(readers, BOARD, tmp=tmp_path)
    with pytest.raises(Refused):
        g.tap(Tap("draw", (750, 770), Screen.BOARD))
    g.tap(Tap("end_level", (470, 820), Screen.BOARD), exit_path=True)
    rows = [json.loads(line) for line in (tmp_path / "guard.jsonl").read_text().splitlines()]
    assert [r["outcome"] for r in rows] == ["refused", "tapped"]
    assert all((tmp_path / r["screenshot"]).exists() for r in rows)


def test_every_captured_offer_allows_only_its_close_x(readers):
    labels = [e for e in (json.loads(line) for line in (ROOT / "dataset" / "screens.jsonl").read_text().splitlines())
              if throwaway(e["frame"])]
    offers = [e["frame"] for e in labels if e.get("offer")]
    buttons = ["card", "draw", "wild", "buy_draws", "end_level", "give_up", "play", "play_stage",
               "collect", "level", "anywhere", "undo", "scene_task"]
    points = [(800, 450), (800, 700), (805, 813), (1200, 600)]
    for key in offers:
        g = guard(readers, key)
        for screen in Screen:
            for button in buttons:
                # Every point for the popup itself; for the screens it could be mistaken for,
                # one point is enough, since the screen check refuses before the point matters.
                for at in points if screen is Screen.POPUP else points[:1]:
                    with pytest.raises(Refused):
                        g.tap(Tap(button, at, screen), exit_path=True)
        close = readers.screens.classify(g.device.image).close
        g.tap(Tap("close", close.at, Screen.POPUP))
        assert len(taps(g)) == 1, key


def test_devices_by_instance_name(tmp_path):
    # BlueStacks moved the throwaway to 5556 (5555 offline); the main account stays main.
    from dsbot import config
    from dsbot.safety import main_serials, throwaway_serials

    (tmp_path / "dsbot.toml").write_text('protect = ["Pie64_1"]\nthrowaway = "Pie64"\n')
    here = config.load(tmp_path / "dsbot.toml")
    conf = tmp_path / "bluestacks.conf"
    conf.write_text(
        'bst.instance.Pie64.adb_port="5555"\nbst.instance.Pie64.status.adb_port="5556"\n'
        'bst.instance.Pie64_1.adb_port="5565"\nbst.instance.Pie64_1.status.adb_port="5566"\n'
    )
    assert throwaway_serials(conf, here) == {"127.0.0.1:5555", "127.0.0.1:5556"}
    assert main_serials(conf, here) == {"127.0.0.1:5565", "127.0.0.1:5566"}
    # A port claimed by both is the main account's.
    conf.write_text('bst.instance.Pie64.status.adb_port="5565"\nbst.instance.Pie64_1.adb_port="5565"\n')
    assert throwaway_serials(conf, here) == frozenset()


def test_without_settings_nothing_is_protected_and_auto_has_no_device(tmp_path):
    from dsbot import config
    from dsbot.safety import main_serials, throwaway_serials

    (tmp_path / "empty.toml").write_text("")
    bare = config.load(tmp_path / "empty.toml")
    conf = tmp_path / "bluestacks.conf"
    conf.write_text('bst.instance.Pie64.adb_port="5555"\n')
    assert main_serials(conf, bare) == frozenset()
    assert throwaway_serials(conf, bare) == frozenset()


def test_instances_by_display_name(tmp_path):
    from dsbot import config

    conf = tmp_path / "bluestacks.conf"
    conf.write_text(
        'bst.instance.Pie64.adb_port="5555"\nbst.instance.Pie64.display_name="BlueStacks App Player"\n'
        'bst.instance.Pie64_1.adb_port="5565"\nbst.instance.Pie64_1.display_name="BlueStacks App Player 1"\n'
        'bst.instance.Pie64_1.status.adb_port="5566"\n'
    )
    assert [(i.name, i.display_name) for i in config.instances(conf)] == [
        ("Pie64", "BlueStacks App Player"), ("Pie64_1", "BlueStacks App Player 1")]
    assert config.candidates("bluestacks app player 1", conf) == ["127.0.0.1:5565", "127.0.0.1:5566"]
    assert config.candidates("Pie64", conf) == ["127.0.0.1:5555"]
    assert config.candidates("5570", conf) == ["127.0.0.1:5570"]
    assert config.candidates("nonsense", conf) == []
    assert config.serials_of(["BlueStacks App Player 1"], conf) == {"127.0.0.1:5565", "127.0.0.1:5566"}


def test_main_rules_win_over_the_allowlist(readers):
    g = guard(readers, BOARD_PILE, serial="127.0.0.1:5566", serials=frozenset({"127.0.0.1:5566"}), main=frozenset({"127.0.0.1:5566"}))
    with pytest.raises(Refused, match="is protected"):
        g.tap(Tap("draw", (745, 780), Screen.BOARD))


def test_rewards_screen_permits_one_tap_on_the_floor(readers):
    # Live 03:31: YOUR REWARDS! after a win was unknown, so auto mode stopped there.
    g = guard(readers, "auto/20261111-032433/033157_805_refused_level")
    assert readers.screens.classify(g.device.image).screen is Screen.REWARDS
    with pytest.raises(Refused, match="not permitted on rewards"):
        g.tap(Tap("close", (1500, 80), Screen.REWARDS))
    g.tap(Tap("anywhere", (800, 800), Screen.REWARDS))


def test_rewards_after_the_chests_open(readers):
    # The title goes once the chests open; "TAP TO COLLECT" stays.
    g = guard(readers, "screenshots/20261111-rewards-open")
    assert readers.screens.classify(g.device.image).screen is Screen.REWARDS
    g.tap(Tap("anywhere", (800, 800), Screen.REWARDS))


def test_auto_mode_plays_the_rest_of_a_run_without_replanning(readers):
    from dsbot.orchestrator import loop

    # Waste 5♦: the 4♦ frees nothing new, and the 3♥ and 2♣ follow it.
    image = frame("auto/20261111-032433/032729_823")
    readers.runners.clear()
    _, suggestion = readers.step(image)
    assert suggestion.text == "play 4♦, then 3♥, 2♣"
    rest = loop.rest_of_run(suggestion)
    assert [name for name, _ in rest] == ["3♥", "2♣"]
    assert all(tap.button == "card" and tap.screen is Screen.BOARD for _, tap in rest)


def test_scene_task_paid_in_stars_only_when_covered(readers):
    # Live 04:48: the game would not go on until a scene task was done.
    g = guard(readers, "20261108-194331/000001")  # tasks for 2 and 1 stars, 29 stars
    assert readers.screens.classify(g.device.image).screen is Screen.SCENE_TASKS
    with pytest.raises(Refused, match="no green scene-task button"):
        g.tap(Tap("scene_task", (220, 640), Screen.SCENE_TASKS))  # the VIEW / All Scenes button
    with pytest.raises(Refused, match="not the 5 expected"):
        g.tap(Tap("scene_task", (1092, 486), Screen.SCENE_TASKS, price=5))
    g.tap(Tap("scene_task", (1092, 486), Screen.SCENE_TASKS, price=2))
    assert g.spend.session == 0  # stars, not coins
    # No throwaway frame has a task dearer than the stars held, so the balance is set here.
    from dsbot.safety import scene_task_buttons

    task = "auto/20261115-090637/182519_332"  # Build the staircase for 4 stars, 14 stars held
    (y0, y1, x0, x1), = scene_task_buttons(frame(task))
    at = ((x0 + x1) // 2, (y0 + y1) // 2)
    for stars, refusal in ((3, "costs 4 stars and there are 3"), (None, "unreadable")):
        g = guard(readers, task)
        g.huds = Stars(readers.huds, stars)
        with pytest.raises(Refused, match=refusal):
            g.tap(Tap("scene_task", at, Screen.SCENE_TASKS))
    guard(readers, task).tap(Tap("scene_task", at, Screen.SCENE_TASKS, price=4))


class Stars:
    """The HUD reader, but home shows `stars` stars."""

    def __init__(self, huds, stars):
        self.huds, self.stars = huds, stars

    def read_home(self, image):
        from dataclasses import replace

        return replace(self.huds.read_home(image), stars=self.stars)

    def __getattr__(self, name):
        return getattr(self.huds, name)


def test_scene_tasks_never_on_an_offer(readers):
    labels = [e for e in (json.loads(line) for line in (ROOT / "dataset" / "screens.jsonl").read_text().splitlines())
              if throwaway(e["frame"])]
    for key in [e["frame"] for e in labels if e.get("offer")]:
        assert readers.screens.classify(frame(key)).screen is Screen.POPUP, key


def test_auto_mode_plays_the_card_after_a_wild_at_once(readers):
    from dsbot.orchestrator import loop

    readers.runners.clear()
    # The pile is empty and one 2♣ is left on a 5♠: a free wild finishes the board.
    _, suggestion = readers.step(frame("auto/20261111-085707/090156_950"))
    assert suggestion.advice.move.kind.value == "buy_wild"
    rest = loop.run_after_wild(suggestion, readers.solver)
    assert [name for name, _ in rest] == ["2♣"]
