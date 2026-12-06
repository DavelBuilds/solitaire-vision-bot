import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import card_templates  # noqa: E402
from conftest import throwaway  # noqa: E402
from dsbot.vision.reader import CardReader  # noqa: E402

HELD_OUT = "20261108-194331"  # the largest throwaway recording; templates from the others


@pytest.fixture(scope="module")
def results():
    items = card_templates.load(keep=lambda run: throwaway(run + "/"))
    reader = CardReader(card_templates.templates_from([i for i in items if i["run"] != HELD_OUT]))
    return [(item, reader.read(item["crop"])) for item in items if item["run"] == HELD_OUT]


def test_never_misreads_a_labelled_card(results):
    cards = [(i, r) for i, r in results if i["kind"] != "reject" and r.known]
    assert cards
    assert all((r.rank, r.suit) == (i["rank"], i["suit"]) for i, r in cards)


def test_reads_at_least_99_percent(results):
    cards = [r for i, r in results if i["kind"] != "reject"]
    assert sum(r.known for r in cards) / len(cards) >= 0.99
