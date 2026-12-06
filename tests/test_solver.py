from pathlib import Path

import cv2
import pytest

import numpy as np

from conftest import FRAMES
from dsbot.advisor import Advisor, RunnerTracker, describe
from dsbot.vision.board import Board, BoardObject
from dsbot.vision.reader import CardRead
from dsbot.game.bridge import to_state
from dsbot.game.rules import BUY_DRAWS, BUY_WILD, DRAW, GIVE_UP, Move, MoveKind, legal_moves
from dsbot.game.simulator import EARLY, LATE, LevelSpec, greedy_policy, run_many
from dsbot.game.state import Card, Economy, GameState, Kind, StockCard, Streak, Waste
from dsbot.solver import GreedySolver, SolverConfig

ROOT = Path(__file__).resolve().parent.parent


def frame(run, number):
    return cv2.imread(str(next((FRAMES / run).glob(f"{number:06d}_*.png"))))


def make(cards, waste=(7, "h"), stock=0, coins=20000, wild_price=800, offer=(5, 600), free_wilds=0, streak=None):
    return GameState(
        board={c.id: c for c in cards},
        blockers={},
        waste=Waste(*waste) if waste else Waste(None),
        stock=[StockCard() for _ in range(stock)],
        streak=streak or Streak(5, 0, "coins"),
        economy=Economy(coins=coins, entry=1200, wild_price=wild_price, free_wilds=free_wilds, draw_offer=offer),
    )


def up(card_id, rank, suit="s", covered=()):
    return Card(card_id, rank=rank, suit=suit, face_up=True, covered_by=set(covered))


def down(card_id, covered=()):
    return Card(card_id, covered_by=set(covered))


# ---- plays ------------------------------------------------------------------------------------


def test_prefers_the_longer_run():
    # On a 7: the 8 leads nowhere, the 6 opens 5 and then 4.
    s = make([up(0, 8), up(1, 6), up(2, 5), up(3, 4)])
    advice = GreedySolver().advise(s)
    assert advice.move == Move(MoveKind.PLAY, 1)
    assert [m.card for m in advice.line] == [1, 2, 3]


def test_prefers_turning_cards_over():
    # Both 8s play once, but only card 1 frees a face-down card.
    s = make([up(0, 8), up(1, 8, "h"), down(2, covered={1})])
    assert GreedySolver().advise(s).move == Move(MoveKind.PLAY, 1)


def test_search_never_uses_hidden_cards():
    # Under the 8 lies an unknown card: the plan stops there rather than guessing it.
    s = make([up(0, 8), down(1, covered={0})])
    advice = GreedySolver().advise(s)
    assert [m.card for m in advice.line] == [0]


def test_face_up_card_under_another_joins_the_run():
    # Stacked column: the 9 lies face-up under the 8, so the plan is 8 then 9.
    s = make([up(0, 8), up(1, 9, covered={0})])
    assert [m.card for m in GreedySolver().advise(s).line] == [0, 1]


# ---- stuck ------------------------------------------------------------------------------------


def test_draws_while_the_pile_has_cards():
    s = make([up(0, 2)], stock=3)
    assert GreedySolver().advise(s).move == DRAW


def test_free_wild_before_buying():
    s = make([up(0, 2)], free_wilds=1)
    assert GreedySolver().advise(s).move == BUY_WILD


def test_buys_a_wild_to_finish_one_card():
    # One card left: a wild finishes for 800, five draws only might.
    s = make([up(0, 2)], wild_price=800, offer=(5, 600))
    assert GreedySolver().advise(s).move == BUY_WILD


def test_buys_draws_when_many_cards_remain_and_wilds_are_dear():
    cards = [up(i, r, s) for i, (r, s) in enumerate([(2, "s"), (5, "h"), (9, "d"), (12, "c")])]
    s = make(cards, wild_price=5800, offer=(5, 600))
    assert GreedySolver().advise(s).move == BUY_DRAWS


def test_gives_up_when_finishing_costs_more_than_a_win_pays():
    cards = [down(i) for i in range(30)] + [up(30, 2)]
    s = make(cards, wild_price=5800, offer=(5, 4600))
    assert GreedySolver().advise(s).move == GIVE_UP


def test_keeps_the_reserve():
    # Buying the wild would leave 700, under the 1,200 entry.
    s = make([up(0, 2)], coins=1500, wild_price=800)
    advice = GreedySolver().advise(s)
    assert advice.move == GIVE_UP and "reserve" in advice.reason


def test_never_buys_at_an_unread_price():
    s = make([up(0, 2)], wild_price=None, offer=None)
    assert GreedySolver().advise(s).move == GIVE_UP


# ---- simulator --------------------------------------------------------------------------------


def test_beats_the_greedy_baseline_without_buying():
    spec = LevelSpec(prices=LATE)
    solver = run_many(lambda seed: GreedySolver(), 150, spec, first_seed=500)
    baseline = run_many(lambda seed: greedy_policy(0), 150, spec, first_seed=500)
    assert solver.spent == 0  # a 5,800 wild is never worth a ~2,400 payout
    assert solver.wins >= baseline.wins


def test_spending_cap():
    summary = run_many(lambda seed: GreedySolver(SolverConfig(max_spend=600)), 60, LevelSpec(prices=EARLY))
    assert summary.spent <= 600 * 60


# ---- vision to state, and the advisor ---------------------------------------------------------


@pytest.fixture(scope="module")
def advisor():
    return Advisor.load(ROOT, entry=2300, settle=False)


def test_bridge_on_a_recorded_board(advisor):
    image = cv2.imread(str(FRAMES / "auto" / "20261111-032433" / "032729_823_tapped_card.png"))
    board, hud = advisor.boards.read(image), advisor.huds.read(image)
    reading = to_state(board, hud, entry=2300)
    s = reading.state
    assert (s.waste.rank, s.waste.suit) == (5, "d")
    assert len(s.stock) == 12 and not reading.stock_capped
    assert s.economy.coins == 17272 and s.economy.wild_price == 3000
    plays = {m.card for m in legal_moves(s) if m.kind is MoveKind.PLAY}
    assert {(s.board[i].rank, s.board[i].suit) for i in plays} == {(4, "d")}


def test_advisor_suggests_a_play_on_a_recorded_board(advisor):
    advisor.runners.clear()
    _, suggestion = advisor.step(cv2.imread(str(FRAMES / "auto" / "20261111-032433" / "032729_823_tapped_card.png")))
    assert suggestion.advice.move.kind is MoveKind.PLAY
    assert suggestion.text.startswith("play ")
    assert suggestion.target() == tuple(int(v) for v in suggestion.board.objects[suggestion.advice.move.card].center)


def test_advisor_never_suggests_giving_up_on_an_empty_board(advisor):
    advisor.runners.clear()
    image = cv2.imread(str(FRAMES / "auto" / "20261123-013126" / "041007_140_tapped_end_level.png"))  # the last card has just gone
    _, suggestion = advisor.step(image)
    assert suggestion.advice.move is None and "wait" in suggestion.text


def test_describe_names_cards():
    s = make([up(0, 8, "h"), up(1, 9, "c", covered={0})])
    assert describe(GreedySolver().advise(s), s) == "play 8♥, then 9♣"


def test_short_runner_face_is_stretched_and_read(advisor):
    # Live main-account frame: the runner's tinted top cut the 5♣ short and it did not read.
    # Here a runner each way (2♦ down, J♠ up) on the throwaway.
    image = cv2.imread(str(FRAMES / "auto" / "20261112-214106" / "214128_439_tapped_card.png"))
    cards = [o for o in advisor.boards.read(image).objects if o.kind == "card"]
    assert all(o.read.known for o in cards)
    assert {("2", "d"), ("J", "s")} <= {(o.read.rank, o.read.suit) for o in cards}


def test_runner_named_as_it_will_look_when_played():
    # On a 7: play the 8; the rising runner 6 is then a 7 and plays next.
    runner = Card(1, kind=Kind.RUNNER, rank=6, suit="c", face_up=True, runner_step=1)
    s = make([up(0, 8, "s"), runner])
    advice = GreedySolver().advise(s)
    assert describe(advice, s) == "play 8♠, then 7♣ (runner up)"


def _board(cards, waste):
    """A Board with face-up cards given as (x, y, rank, suit, chevron step)."""
    objects = [
        BoardObject("card", np.zeros((4, 1, 2), np.int32), (x, y), 17000, CardRead(rank, suit, 1.0, 1.0), None, step)
        for x, y, rank, suit, step in cards
    ]
    return Board(objects, CardRead(*waste, 1.0, 1.0), False, 10, [])


def test_tracker_learns_a_runner_from_its_rank():
    tracker = RunnerTracker()
    tracker.update(_board([(500, 300, "5", "c", 0)], ("3", "s")))
    board = _board([(503, 301, "6", "c", 0)], ("4", "h"))  # chevrons not read, rank went up one
    tracker.update(board)
    assert board.objects[0].runner_step == 1
    board = _board([(500, 300, "4", "c", 1)], ("9", "d"))  # chevrons misread: the rank went down
    tracker.update(board)
    assert board.objects[0].runner_step == -1


def test_tracker_drops_chevrons_on_a_card_that_does_not_change():
    tracker = RunnerTracker()
    tracker.update(_board([(500, 300, "7", "c", 1)], ("3", "s")))
    board = _board([(500, 300, "7", "c", 1)], ("4", "h"))  # a move happened and the 7 stayed a 7
    tracker.update(board)
    assert board.objects[0].runner_step == 0


def test_tracker_does_not_pass_a_runner_to_the_card_beneath():
    # Live 15:59:56: a 7♣ turned up where a runner had been and was called a runner.
    tracker = RunnerTracker()
    tracker.update(_board([(500, 300, "5", "c", 0)], ("3", "s")))
    tracker.update(_board([(500, 300, "6", "c", 0)], ("4", "h")))
    board = _board([(502, 305, "9", "h", 0)], ("6", "c"))  # the runner was played; a 9♥ lay under it
    tracker.update(board)
    assert board.objects[0].runner_step == 0


def test_part_hidden_bonus_under_whole_backs(advisor):
    # Live 16:38: a +5 under four whole backs and a K♣ was offered once the K♣ was played.
    board = advisor.boards.read(cv2.imread(str(FRAMES / "auto" / "20261111-111617" / "112859_082_tapped_card.png")))
    bonuses = [o for o in board.objects if o.kind == "bonus"]
    assert len(bonuses) == 3 and all(o.covered_by for o in bonuses)
    assert max(sum(board.objects[m].kind == "back" for m in o.covered_by) for o in bonuses) >= 4


def test_plan_stops_at_a_question_card():
    # Live 17:00: plans ended "..., card 34", which was a "?" the run would uncover.
    question = Card(2, kind=Kind.QUESTION, face_up=True, covered_by={1})
    s = make([up(0, 8, "s"), up(1, 9, "h"), question])
    assert describe(GreedySolver().advise(s), s) == "play 8♠, then 9♥, which frees a ? card"


def test_overlapping_row_of_bonus_cards(advisor):
    # Live 19:51 (main account): eight +1 cards in a row, each under its neighbour nearer
    # the 7♠ in the middle; the outer ones were offered as free. Here six +1 cards round a
    # K♠ in an arc (tilted 10-30°), each under its neighbour nearer the K.
    image = cv2.imread(str(FRAMES / "auto" / "20261123-013126" / "013233_260_tapped_card.png"))
    board = advisor.boards.read(image)
    bonuses = sorted((o for o in board.objects if o.kind == "bonus"), key=lambda o: o.center[0])
    assert [o.bonus for o in bonuses] == [1] * 6
    covers = [sorted(board.objects[m].kind for m in o.covered_by) for o in bonuses]
    assert all(covers)
    for inner, outer in ((2, 1), (1, 0), (3, 4), (4, 5)):  # each outer one under its inner neighbour
        n = next(i for i, o in enumerate(board.objects) if o is bonuses[inner])
        assert n in bonuses[outer].covered_by
    advisor.runners.clear()
    _, suggestion = advisor.step(image)
    assert suggestion.text.startswith("play K♠")  # waste Q♠; only the K frees the row


def test_puzzle_frame_is_not_a_bonus_card(advisor):
    # Live 19:57: the square purple puzzle frame in the middle was read as a "+?" card.
    # Two frames here, one empty and one half filled.
    image = cv2.imread(str(FRAMES / "auto" / "20261112-185008" / "193033_292_tapped_card.png"))
    assert not [o for o in advisor.boards.read(image).objects if o.kind == "bonus"]
    advisor.runners.clear()
    _, suggestion = advisor.step(image)
    assert suggestion.text == "play 3♣, then 4♠, 5♥"


def test_free_draws_before_a_free_wild():
    # A face-down card stays after any wild run, so the wild cannot finish here.
    s = make([up(0, 2), down(1), up(2, 9, "h", covered={1})], free_wilds=1, offer=(5, 0))
    advice = GreedySolver().advise(s)
    assert advice.move == BUY_DRAWS and "free +5" in advice.reason
    assert describe(advice, s).startswith("tap the +N draws (")


def test_free_draws_badge_is_read(advisor):
    # Live 00:41: a red "1" on the +5 card and no price. It was read as no offer at all.
    image = cv2.imread(str(FRAMES / "auto" / "20261123-013126" / "015724_523_tapped_wild.png"))
    reading = to_state(advisor.boards.read(image), advisor.huds.read(image), entry=2300)
    assert reading.state.economy.draw_offer == (5, 0)
    image = cv2.imread(str(FRAMES / "auto" / "20261123-013126" / "013604_069_tapped_card.png"))
    assert advisor.huds.read(image).wild.free == 1


def test_empty_pile_with_the_offer_showing(advisor):
    # Live 01:14:57: the blue +5 card where the pile was read as 10 cards, so the advisor
    # kept saying "draw from the pile", and the price did not read.
    image = cv2.imread(str(FRAMES / "auto" / "20261115-090637" / "094044_448_tapped_end_level.png"))
    hud = advisor.huds.read(image)
    assert (hud.draw_count, hud.draw_offer.price) == (5, 3400)
    reading = to_state(advisor.boards.read(image), hud, entry=2300)
    assert reading.state.stock == [] and reading.state.economy.draw_offer == (5, 3400)
    advisor.runners.clear()
    _, suggestion = advisor.step(image)
    assert suggestion.advice.move == GIVE_UP


def test_puzzle_frame_found_by_its_corner(advisor):
    # Live 02:22: the frame's border ran into other brown things, so it was missed; the
    # last purple quarter of its picture read as a "+?" card.
    image = cv2.imread(str(FRAMES / "auto" / "20261112-185008" / "192138_759_tapped_card.png"))
    board = advisor.boards.read(image)
    assert [o.kind for o in board.objects if o.kind in ("bonus", "portrait")] == ["portrait"]
    advisor.runners.clear()
    _, suggestion = advisor.step(image)
    assert suggestion.text.startswith("play 10♣")  # waste 9♣


def test_free_wild_when_it_finishes_the_board():
    # Live 02:33: one Q♣ left on an A♦, 2 free +5s and 3 free wilds. The free draws only
    # might finish; a wild is sure to, and saves the draws for later levels.
    s = make([up(0, 12, "c")], waste=(1, "d"), free_wilds=3, offer=(5, 0))
    assert GreedySolver().advise(s).move == BUY_WILD
    # With cards a wild cannot reach, the free draws still go first.
    s = make([up(0, 12, "c"), down(1), up(2, 5, "h", covered={1})], waste=(1, "d"), free_wilds=3, offer=(5, 0))
    assert GreedySolver().advise(s).move == BUY_DRAWS



def test_cap_rules_out_the_wild_but_not_the_draws():
    # Live 09:22: the wild (3,600) was cheaper per unlock but over the 3,000 cap, so it gave
    # up without trying the +5 draws for 2,900.
    s = make([up(0, 2), up(1, 9, "h")], wild_price=3600, offer=(5, 2900))
    s.economy.entry = 1800
    solver = GreedySolver(SolverConfig(max_spend=3000, value_margin=10.0))
    assert solver.advise(s).move == BUY_DRAWS
    assert GreedySolver(SolverConfig(max_spend=2000)).advise(s).move == GIVE_UP



def test_finishing_wild_only():
    config = SolverConfig(max_spend=7000, reserve=2000, finishing_wild_only=True)
    # One card left: a 3,600 wild finishes, so buy it although a win pays less.
    s = make([up(0, 2)], wild_price=3600, offer=(5, 2900))
    assert GreedySolver(config).advise(s).move == BUY_WILD
    # A face-down card would be left: no wild, and never the +5 draws.
    s = make([up(0, 2), down(1), up(2, 9, "h", covered={1})], wild_price=3600, offer=(5, 600))
    advice = GreedySolver(config).advise(s)
    assert advice.move == GIVE_UP and "replay" in advice.reason
    # Over the cap.
    s = make([up(0, 2)], wild_price=8000)
    assert GreedySolver(config).advise(s).move == GIVE_UP
    # Free uses still come first.
    s = make([up(0, 2), down(1), up(2, 9, "h", covered={1})], offer=(5, 0))
    assert GreedySolver(config).advise(s).move == BUY_DRAWS


def test_ties_go_to_the_run_that_reveals_sooner(advisor):
    # Live 09:26: on 8♣ it played 9♦ (nothing under it), then 10♦, 9♥. The 9♥ sits on two
    # face-down cards, so playing it first shows them before the run goes on.
    image = cv2.imread(str(FRAMES / "auto" / "20261111-093513" / "093518_520_tapped_card.png"))
    advisor.runners.clear()
    _, suggestion = advisor.step(image)
    assert suggestion.text.startswith("play 9♥")


def test_partial_credit_for_loosening_a_face_down_card(advisor):
    # Live 09:36: on A♦ it played the bare 2♦ over the 2♠ lying on a face-down card (which
    # the reader also took to be under another back, so no reveal counted).
    image = cv2.imread(str(FRAMES / "auto" / "20261111-093513" / "093658_281_tapped_card.png"))
    advisor.runners.clear()
    _, suggestion = advisor.step(image)
    assert suggestion.text == "play 2♠"


def _deck_state(played: int, face_down: int) -> GameState:
    """A board with `face_down` face-down cards and a 3♦ showing, after `played` cards have shown."""
    from dsbot.game.cards import DECK

    shown = [c for c in DECK if c != (3, "d")][:played]
    board = {i: Card(i) for i in range(face_down)}
    board[99] = Card(99, rank=3, suit="d", face_up=True)
    return GameState(board=board, blockers={}, waste=Waste(*shown[-1]), stock=[StockCard()] * 5,
                     streak=Streak(5), economy=Economy(coins=0, entry=0, wild_price=None), played=shown)


def test_second_deck_starts_once_face_down_cards_use_up_the_first():
    from dsbot.solver.greedy import first_deck_left, first_deck_weight

    # 20 seen + the 3♦: 31 unseen, 15 of them face-down on the board, so 16 are left for the pile.
    unseen, left = first_deck_left(_deck_state(20, 15))
    assert len(unseen) == 31 and left == 16 and first_deck_weight(_deck_state(20, 15)) == 1.0
    # 30 seen: 6 left for the pile, so the odds are 60% first deck, 40% a fresh one.
    assert first_deck_weight(_deck_state(30, 15)) == 0.6
    # 40 seen: the 11 unseen all lie under the 15 face-down cards, so the pile is a second deck
    # (the old rule kept counting the 11 until fewer than 10 were unseen). A 2 or 4 of any suit plays.
    assert first_deck_weight(_deck_state(40, 15)) == 0.0
    assert GreedySolver().draw_odds(_deck_state(40, 15)) == 8 / 52


# ---- puzzle-piece tie-break (the user, 2026-12-04) ---------------------------------------------


def test_piece_tile_breaks_a_tie():
    # Two bare 8s on a 7: the same worth, but card 1 lies on a piece tile.
    s = make([up(0, 8), up(1, 8, "h")])
    s.pieces = [frozenset({1})]
    assert GreedySolver().advise(s).move == Move(MoveKind.PLAY, 1)
    s.pieces = [frozenset({0})]
    assert GreedySolver().advise(s).move == Move(MoveKind.PLAY, 0)


def test_piece_tile_never_beats_a_better_move():
    # The 6 opens a run of three; the 8 on the tile leads nowhere.
    s = make([up(0, 8), up(1, 6), up(2, 5), up(3, 4)])
    s.pieces = [frozenset({0})]
    assert GreedySolver().advise(s).move == Move(MoveKind.PLAY, 1)


def test_tile_is_freed_only_by_its_last_card():
    s = make([up(0, 8), up(1, 8, "h")])
    s.pieces = [frozenset({0, 1})]
    assert s.piece_gain(0) == (0, 1)
    del s.board[1]
    assert s.piece_gain(0) == (1, 1)


def test_rollout_piece_tile_breaks_a_tie():
    from dsbot.solver.rollout import RolloutSolver

    s = make([up(0, 8), up(1, 8, "h")], stock=5)
    s.pieces = [frozenset({1})]
    assert RolloutSolver().advise(s).move == Move(MoveKind.PLAY, 1)


# ---- buying by playouts (DESIGN step 9) -----------------------------------------------------


def _late(cards, **kw):
    s = make(cards, wild_price=5800, offer=(5, 4600), coins=200000, **kw)
    s.economy.entry = 2300
    return s


def test_rollout_buys_a_finishing_wild_only_once_the_level_keeps_winning():
    from dsbot.solver.rollout import RolloutSolver

    # One card short, as at most live give-ups. A fresh level is won 40% of tries, so a
    # give-up costs about 5,750 in replays: under the 5,800 wild. Three tries lost there
    # make it about 7,900, and the wild that surely finishes is worth buying.
    s = _late([up(0, 2)])
    fresh = RolloutSolver(SolverConfig()).advise(s)
    assert fresh.move == GIVE_UP and "a wild for 5,800 finishes 100%" in fresh.reason
    assert RolloutSolver(SolverConfig(level_losses=3)).advise(s).move == BUY_WILD


def test_rollout_cap_still_rules():
    from dsbot.solver.rollout import RolloutSolver

    advice = RolloutSolver(SolverConfig(level_losses=3, max_spend=0)).advise(_late([up(0, 2)]))
    assert advice.move == GIVE_UP and "worth it, but would pass the 0 cap" in advice.reason


def test_rollout_no_wild_that_leaves_most_of_the_board():
    from dsbot.solver.rollout import RolloutSolver

    cards = [up(0, 2), *(down(i, covered={i + 10}) for i in range(1, 7)), *(up(i + 10, 13, "c") for i in range(1, 7))]
    advice = RolloutSolver(SolverConfig(level_losses=3)).advise(_late(cards))
    assert advice.move == GIVE_UP


def test_rollout_takes_the_draws_when_the_wild_is_over_the_cap():
    from dsbot.solver.rollout import RolloutSolver

    # +5 draws finish about half the time; a level lost six times makes that worth 4,600.
    advice = RolloutSolver(SolverConfig(level_losses=6, max_spend=5000)).advise(_late([up(0, 2)]))
    assert advice.move == BUY_DRAWS


def test_rollout_ties_go_to_the_play_that_turns_more_cards_over():
    from dsbot.solver.rollout import RolloutConfig, RolloutSolver

    # Live 2026-12-06 00:50: on K♣ the A♠ (on one back) and Q♦ (alone on two) both play and
    # either run clears A♠, K♦ and Q♦. Q♦ first shows two cards before the run is fixed.
    cards = [up(0, 1, "s"), down(1, covered={0}), up(2, 12, "d"), down(3, covered={2}), down(4, covered={2}),
             up(5, 13, "d")]
    s = make(cards, waste=(13, "c"), stock=10)
    picks = {RolloutSolver(rollout=RolloutConfig(seed=k)).advise(s).move for k in range(5)}
    assert picks == {Move(MoveKind.PLAY, 2)}


def test_no_buy_while_cards_are_hidden():
    from dsbot.solver.rollout import RolloutSolver

    # Live 2026-12-06 04:48 and 04:53 (level 172): +5 draws judged 83-85% to finish the three
    # cards showing on the carpet, bought twice, and the roll held more both times.
    s = _late([up(0, 2)])
    s.hidden = True
    for solver in (RolloutSolver(SolverConfig(level_losses=6, max_spend=6000)),
                   GreedySolver(SolverConfig(max_spend=6000, value_margin=10.0)),
                   GreedySolver(SolverConfig(max_spend=6000, finishing_wild_only=True))):
        advice = solver.advise(s)
        assert advice.move == GIVE_UP and "hidden" in advice.reason
    s.hidden = False
    assert RolloutSolver(SolverConfig(level_losses=6, max_spend=6000)).advise(s).move == BUY_WILD
