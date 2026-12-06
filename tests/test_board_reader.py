from pathlib import Path

import cv2
import pytest

from conftest import FRAMES
from dsbot.vision.board import BoardReader
from dsbot.vision.reader import CardReader

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def reader():
    return BoardReader(CardReader.load(ROOT / "templates" / "cards"), ROOT / "templates" / "bonus")


def board(reader, run, frame):
    path = next((FRAMES / run).glob(f"{frame:06d}_*.png"))
    return reader.read(cv2.imread(str(path)))


def kinds(result, kind):
    return [o for o in result.objects if o.kind == kind]


def board_at(reader, key):
    """A frame under runs/auto/ by its timestamp key, e.g. "20261123-013126/013233_260"."""
    run, stamp = key.rsplit("/", 1)
    return reader.read(cv2.imread(str(next((FRAMES / "auto" / run).glob(f"{stamp}_*.png")))))


def test_bonus_cards(reader):
    result = board_at(reader, "20261123-013126/013233_260")  # six +1 cards around a K♠
    assert [o.bonus for o in kinds(result, "bonus")] == [1] * 6


def test_question_card_is_read_and_covered(reader):
    result = board_at(reader, "20261123-013126/024205_319")
    questions = kinds(result, "question")
    assert len(questions) == 3
    left = min(questions, key=lambda o: o.center[0])  # under the 10♣
    assert [result.objects[m].kind for m in left.covered_by] == ["card"]
    assert (result.waste.rank, result.waste.suit) == ("J", "c")


def test_question_card_under_a_back_is_covered(reader):
    result = board_at(reader, "20261123-013126/024205_319")
    right = max(kinds(result, "question"), key=lambda o: o.center[0])  # its left part under a back
    assert right.covered_by


def test_wild_on_top_of_draw_pile(reader):
    assert board_at(reader, "20261112-203745/211200_641").stock_wild_depths == [0]


def test_portraits(reader):
    assert len(kinds(board_at(reader, "20261112-185008/193033_292"), "portrait")) == 2


def test_runner_directions(reader):
    steps = {o.runner_step for o in kinds(board_at(reader, "20261112-214106/214128_439"), "card")}
    assert {1, -1} <= steps


def test_card_under_the_streak_banner_reads_from_its_middle_numeral(reader):
    # Live 2026-12-04 04:07: the 4♥ top right had its corner under the streak banner, did not
    # read, and was never played on the 3♦ waste (three draws instead).
    result = board_at(reader, "20261204-040044/040719_943")
    four = [o for o in kinds(result, "card") if o.center[0] > 1300 and o.center[1] < 300]
    assert len(four) == 1 and four[0].read.rank == "4" and not four[0].covered_by
    assert result.waste.rank == "3"


def test_piece_tiles_and_the_cards_on_them(reader):
    # Live 2026-12-04 04:01: orange tiles under the Q♠ (top left) and the 10♣ (top right),
    # collected when those were played; two more under backs at the bottom.
    board = board_at(reader, "20261204-040044/040157_528")
    on = sorted(board.objects[n].read.rank for t in board.tiles for n in t.covered_by)
    assert on == ["10", "Q"]
    assert len(board.tiles) >= 4
    assert all(t.center[1] < 690 for t in board.tiles)


@pytest.mark.parametrize("stamp", ["012745_253", "012920_338"])
def test_a_wild_under_a_card_is_not_a_piece_tile(reader, stamp):
    # Live 2026-12-05 01:25-01:29 (level 157): a wild with the 10♣ and then the J♥ over its
    # corner is not found as a wild object, and its face read as a tile under those cards.
    board = board_at(reader, f"20261205-005717/{stamp}")
    assert not any(690 < t.center[0] < 910 and 300 < t.center[1] < 520 for t in board.tiles)
