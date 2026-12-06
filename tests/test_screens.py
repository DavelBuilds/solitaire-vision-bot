import json
from pathlib import Path

import cv2
import pytest

from conftest import FRAMES, throwaway
from dsbot.vision.screens import PERMITTED, Screen, ScreenClassifier

ROOT = Path(__file__).resolve().parent.parent
LABELS = [e for e in (json.loads(line) for line in (ROOT / "dataset" / "screens.jsonl").read_text().splitlines())
          if throwaway(e["frame"])]
ONLY_CLOSE = {"close", "back"}


@pytest.fixture(scope="module")
def classifier():
    return ScreenClassifier.load(ROOT / "templates" / "screens")


def frame(key: str):
    run, number = key.rsplit("/", 1)
    folder = FRAMES / run
    return cv2.imread(str(next(folder.glob(f"{number}_*.png"), folder / f"{number}.png")))


def test_unknown_and_popup_permit_only_close():
    assert PERMITTED[Screen.POPUP] <= ONLY_CLOSE
    assert PERMITTED[Screen.UNKNOWN] <= ONLY_CLOSE


@pytest.mark.parametrize("entry", [e for e in LABELS if e.get("offer")], ids=lambda e: e["frame"])
def test_every_offer_permits_only_close(classifier, entry):
    """Rule 6: every captured real-money offer must leave only the close X."""
    result = classifier.classify(frame(entry["frame"]))
    assert result.screen is Screen.POPUP
    assert result.permitted <= ONLY_CLOSE
    assert result.close is not None


@pytest.mark.parametrize(
    "key, screen",
    [
        ("auto/20261112-185008/192440_168", Screen.BOARD_DIALOG),  # ARE YOU SURE? (GIVE UP / PLAY)
        ("20261108-191405/000002", Screen.BOARD_DIALOG),  # NEW ITEM!
        ("20261108-185140/000218", Screen.UNKNOWN),  # Daily Gifts, before its X appears
        ("20261108-201021/000065", Screen.POPUP),  # JOIN US! (WhatsApp)
        ("20261108-194331/000612", Screen.POPUP),  # JOIN US! (Facebook, Instagram, Messenger)
        ("20261108-185140/000222", Screen.STAGE_SELECT),  # throwaway account, no multiplier
        ("auto/20261115-090637/091441_807", Screen.STAGE_SELECT),  # with the multiplier
        ("auto/20261111-032433/033139_689", Screen.WIN),
    ],
)
def test_named_screens(classifier, key, screen):
    assert classifier.classify(frame(key)).screen is screen


def test_close_x_position(classifier):
    result = classifier.classify(frame("auto/20261115-090637/091441_807"))
    x, y = result.close.at
    assert abs(x - 1200) <= 4 and abs(y - 113) <= 4


def _regression_set():
    """Every non-board frame, and every tenth board frame to keep the run short."""
    boards = [e for e in LABELS if e["screen"] == "board"]
    return [e for e in LABELS if e["screen"] != "board"] + boards[::10]


def test_labelled_frames(classifier):
    wrong = []
    for entry in _regression_set():
        got = classifier.classify(frame(entry["frame"])).screen.value
        if got != entry["screen"] and got not in entry.get("accept", []):
            wrong.append(f"{entry['frame']}: {got}, labelled {entry['screen']}")
    assert not wrong, "\n".join(wrong)


def test_no_frame_gains_taps(classifier):
    """Wherever the label and the classifier disagree, the classifier must permit less."""
    for entry in LABELS:
        for accepted in entry.get("accept", []):
            assert PERMITTED[Screen(accepted)] <= PERMITTED[Screen(entry["screen"])] | ONLY_CLOSE


@pytest.mark.parametrize("key", ["auto/20261204-010813/012022_634", "auto/20261204-010813/013355_477",
                                 "auto/20261204-010813/015103_390"])
def test_home_with_a_cloud_behind_the_coin_is_home(classifier, key):
    # Live 2026-12-04: plain home, but a cloud behind the coin put the whole coin template at
    # 0.61-0.73, so the guard read unknown and refused the level tap. The coin alone matches.
    result = classifier.classify(frame(key))
    assert result.screen is Screen.HOME
    assert result.anchors["coin"].score >= 0.95


@pytest.mark.parametrize("key, screen", [
    ("screenshots/20261204-loading-splash.png", "loading"),
    ("auto/20261204-010623/unknown/010657_399.png", "loading"),
    ("auto/20261205-005717/unknown/014825_056.png", "scene_hint"),
    ("auto/20261205-005717/unknown/014926_658.png", "scene_hint"),
    ("auto/20261206-004251/unknown/013518_130.png", "chef_intro"),
    ("auto/20261206-004251/unknown/013551_256.png", "unknown"),  # the kitchen that follows COOK!
])
def test_loading_splash_and_scene_tutorial(key, screen):
    from conftest import FRAMES
    from dsbot.vision.screens import ScreenClassifier
    classifier = ScreenClassifier.load(Path(__file__).resolve().parent.parent / "templates" / "screens")
    assert classifier.classify(cv2.imread(str(FRAMES / key))).screen.value == screen
