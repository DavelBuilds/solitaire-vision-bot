import json
from dataclasses import asdict
from pathlib import Path

import cv2
import pytest

from conftest import FRAMES, throwaway
from dsbot.vision.hud import HudReader

ROOT = Path(__file__).resolve().parent.parent


def labels(name: str) -> list[dict]:
    rows = [json.loads(line) for line in (ROOT / "dataset" / name).read_text().splitlines()]
    return [r for r in rows if "frame" not in r or throwaway(r["frame"])]


@pytest.fixture(scope="module")
def reader():
    return HudReader.load(ROOT / "templates")


def frame(key: str):
    run, number = key.rsplit("/", 1)
    folder = FRAMES / run
    return cv2.imread(str(next(folder.glob(f"{number}_*.png"), folder / f"{number}.png")))


def test_numbers_are_never_misread(reader):
    """Every hand-read number is read right or refused, never read wrong (Rule 5)."""
    wrong, unknown = [], []
    for entry in labels("hud_numbers.jsonl"):
        got = reader.number(frame(entry["frame"]), entry["field"]).value
        if got == entry["value"]:
            continue
        if got is None:
            unknown.append(entry["frame"])
        else:
            wrong.append(f"{entry['frame']} {entry['field']}: {got}, labelled {entry['value']}")
    assert not wrong, "\n".join(wrong)
    assert len(unknown) <= 5, unknown  # 3 at the time of writing, all mid-animation


def test_streak_tracker(reader):
    wrong = []
    for entry in labels("hud_streak.jsonl"):
        streak = reader.read(frame(entry["frame"])).streak
        got = None if streak is None else {"dots": streak.dots, "filled": streak.filled, "reward": streak.reward}
        if got != entry["streak"]:
            wrong.append(f"{entry['frame']}: {got}, labelled {entry['streak']}")
    assert not wrong, "\n".join(wrong)


def test_board_with_prices(reader):
    # The throwaway's undo is always free (a count), never priced.
    hud = reader.read(frame("auto/20261111-032433/032729_823"))
    assert hud.coins == 17272
    assert (hud.undo.present, hud.undo.price, hud.undo.free) == (True, None, 7)
    assert (hud.wild.present, hud.wild.price, hud.wild.free) == (True, 3000, None)
    assert not hud.end_level and not hud.draw_offer.present
    assert (hud.streak.dots, hud.streak.filled, hud.streak.reward) == (5, 0, None)


def test_empty_draw_pile(reader):
    hud = reader.read(frame("auto/20261115-090637/094044_448"))
    assert hud.end_level and hud.coins == 48571
    assert hud.draw_offer.present and hud.draw_offer.price == 3400 and hud.draw_count == 5
    assert hud.undo.free == 21 and hud.wild.price == 4200
    assert (hud.streak.dots, hud.streak.filled, hud.streak.reward) == (6, 0, "wild")


def test_free_wild_has_no_price(reader):
    hud = reader.read(frame("20261108-185140/000001"))
    assert hud.wild.present and hud.wild.free == 1 and hud.wild.price is None
    assert not hud.undo.present  # undo appears only after the first move


def test_end_level_before_the_draw_badge_arrives(reader):
    hud = reader.read(frame("20261108-201021/000052"))
    assert hud.end_level and not hud.draw_offer.present


def test_home_and_stage_frames(reader):
    """Every home and stage frame reads as reviewed (DESIGN.md 13)."""
    wrong = []
    for entry in labels("hud_screens.jsonl"):
        image = frame(entry["frame"])
        got = asdict(reader.read_home(image) if entry["screen"] == "home" else reader.read_stage(image))
        want = {k: tuple(v) if isinstance(v, list) else v for k, v in entry.items() if k not in ("frame", "screen")}
        if entry["screen"] != "home":
            want.setdefault("above_base", False)  # no labelled frame has a tier above the base
        if got != want:
            wrong.append(f"{entry['frame']}: {got}, labelled {want}")
    assert not wrong, "\n".join(wrong)


def test_home_collect_ready(reader):
    home = reader.read_home(frame("20261108-194331/000130"))
    assert home.collect_ready and home.collect_amount == 1800 and home.next_bonus is None
    x, y = home.collect_at
    assert 760 <= x <= 850 and 780 <= y <= 840
    assert (home.coins, home.stars, home.level) == (8826, 11, 42)


def test_home_countdown(reader):
    home = reader.read_home(frame("20261108-185140/000047"))  # Next Bonus 54:16
    assert not home.collect_ready and home.next_bonus == 54 * 60 + 16


def test_stage_popups(reader):
    free = reader.read_stage(frame("20261108-194331/000037"))
    assert free.free_ticket and free.cost == 0
    again = reader.read_stage(frame("auto/20261115-090637/094053_190"))  # TRY AGAIN, Level 93
    assert again.retry and again.multiplier and again.cost == 2100 and again.play_at == (803, 677)
    plain = reader.read_stage(frame("20261108-185140/000222"))
    assert not plain.retry and not plain.multiplier and plain.cost == 1200


def test_free_tag_alone_and_centred(reader):
    # Live 2026-11-14 18:19: after the DAY 4 gift the cost line was only the FREE tag, centred.
    image = cv2.imread(str(FRAMES / "screenshots" / "20261114-stage-free-tag-centred.png"))
    stage = reader.read_stage(image)
    assert stage.free_ticket and stage.cost == 0 and stage.play_at is not None
