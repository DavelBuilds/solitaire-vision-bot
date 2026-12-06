import random
from collections import Counter

import pytest

from dsbot.game.cards import adjacent, rank_value, shift
from dsbot.game.rules import (
    BUY_DRAWS,
    BUY_WILD,
    DRAW,
    IllegalMove,
    Move,
    MoveKind,
    Rules,
    apply,
    legal_moves,
)
from dsbot.game.simulator import LevelSpec, generate, greedy_policy, play, random_policy, run_many
from dsbot.game.state import Blocker, Card, Economy, GameState, Kind, StockCard, Streak, Waste


class Script:
    """An oracle that answers from fixed lists."""

    def __init__(self, reveals=None, draws=None, questions=None, streaks=None, coins=30):
        self.reveals = dict(reveals or {})
        self.draws = list(draws or [])
        self.questions = dict(questions or {})
        self.streaks = list(streaks or [])
        self.coins = coins

    def reveal(self, state, card):
        card.rank, card.suit = self.reveals[card.id]

    def resolve_question(self, state, card):
        return self.questions[card.id]

    def draw(self, state, top):
        return self.draws.pop(0)

    def next_streak(self, state, completed):
        return self.streaks.pop(0) if self.streaks else Streak(5, 0, "coins")

    def streak_coins(self, state):
        return self.coins


def play_card(card_id):
    return Move(MoveKind.PLAY, card_id)


def state(cards, waste=(7, "h"), stock=3, streak=Streak(4, 0, "coins"), coins=10000, wild_price=800, blockers=()):
    return GameState(
        board={c.id: c for c in cards},
        blockers={b.id: b for b in blockers},
        waste=Waste(*waste) if waste else Waste(None),
        stock=[StockCard() for _ in range(stock)],
        streak=streak,
        economy=Economy(coins=coins, entry=1200, wild_price=wild_price, draw_offer=(5, 600)),
    )


def up(card_id, rank, suit="s", **kw):
    return Card(card_id, rank=rank, suit=suit, face_up=True, **kw)


def test_rank_circle():
    a, k, q, two = rank_value("A"), rank_value("K"), rank_value("Q"), rank_value("2")
    assert adjacent(a, k) and adjacent(a, two) and adjacent(k, q)
    assert not adjacent(a, q) and not adjacent(a, a)
    assert shift(k, 1) == a and shift(a, -1) == k


def test_only_neighbours_of_the_waste_play():
    s = state([up(0, 6), up(1, 8), up(2, 9), up(3, 6, covered_by={1})])
    plays = {m.card for m in legal_moves(s) if m.kind is MoveKind.PLAY}
    assert plays == {0, 1}  # 6 and 8 on a 7; the 9 is too far, the covered 6 is blocked


def test_anything_plays_on_a_wild():
    s = state([up(0, 1), up(1, 12)], waste=None)
    assert {m.card for m in legal_moves(s) if m.kind is MoveKind.PLAY} == {0, 1}
    assert BUY_WILD not in legal_moves(s)  # pointless on a wild


def test_play_uncovers_and_reveals():
    hidden = Card(1, covered_by={0})
    s = state([up(0, 8), hidden])
    after = apply(s, play_card(0), Script(reveals={1: (9, "d")}))
    assert after.waste == Waste(8, "s")
    card = after.board[1]
    assert card.face_up and (card.rank, card.suit) == (9, "d")
    assert 1 in {m.card for m in legal_moves(after)}
    assert s.board[1].rank is None  # apply does not change its input


def test_illegal_move_is_refused():
    s = state([up(0, 2)])
    with pytest.raises(IllegalMove):
        apply(s, play_card(0), Script())


def test_draw_breaks_the_streak_and_a_bought_wild_does_not():
    s = state([up(0, 8), up(1, 3)], streak=Streak(5, 0, "draw"))
    s = apply(s, play_card(0), Script())
    assert s.streak.filled == 1
    bought = apply(s, BUY_WILD, Script())
    assert bought.streak.filled == 1 and bought.waste.wild
    assert bought.economy.coins == 10000 - 800 and bought.economy.spent == 800
    drawn = apply(s, DRAW, Script(draws=[(4, "c")], streaks=[Streak(6, 0, "wild")]))
    assert drawn.streak == Streak(6, 0, "wild")
    assert drawn.waste == Waste(4, "c") and len(drawn.stock) == 2


def test_free_wild_is_used_before_coins():
    s = state([up(0, 2)])
    s.economy.free_wilds = 1
    after = apply(s, BUY_WILD, Script())
    assert after.economy.free_wilds == 0 and after.economy.coins == 10000


@pytest.mark.parametrize(
    "reward, check",
    [
        ("draw", lambda s: len(s.stock) == 4 and not s.stock[0].wild),
        ("wild", lambda s: len(s.stock) == 4 and s.stock[0].wild),
        ("coins", lambda s: s.streak_coins == 30 and len(s.stock) == 3),
    ],
)
def test_streak_rewards(reward, check):
    s = state([up(0, 8), up(1, 9), up(2, 1)], streak=Streak(2, 0, reward))
    s = apply(s, play_card(0), Script())
    s = apply(s, play_card(1), Script(streaks=[Streak(7, 0, "coins")]))
    assert s.streaks_completed == 1 and s.streak == Streak(7, 0, "coins")
    assert check(s)


def test_runner_shifts_after_plays_and_draws():
    runner = up(1, 13, kind=Kind.RUNNER, runner_step=1)
    s = state([up(0, 8), runner, up(2, 3)])
    s = apply(s, play_card(0), Script())
    assert s.board[1].rank == 1  # K, then A: it wraps
    s = apply(s, DRAW, Script(draws=[(5, "c")]))
    assert s.board[1].rank == 2
    assert apply(s, BUY_WILD, Script()).board[1].rank == 2  # a bought wild is not a move


def test_question_card_becomes_a_wild_on_the_draw_pile():
    q = Card(1, kind=Kind.QUESTION, face_up=True, covered_by={0})
    s = state([up(0, 8), q, up(2, 3)])
    after = apply(s, play_card(0), Script(questions={1: ("wild",)}))
    assert 1 not in after.board and after.stock[0].wild


def test_question_card_becomes_a_bonus_card():
    q = Card(1, kind=Kind.QUESTION, face_up=True, covered_by={0})
    s = state([up(0, 8), q])
    after = apply(s, play_card(0), Script(questions={1: ("bonus", 2)}))
    bonus = after.board[1]
    assert bonus.kind is Kind.BONUS and bonus.bonus == 2
    taken = apply(after, play_card(1), Script())
    assert len(taken.stock) == 5 and taken.waste == after.waste  # +2 cards, the waste is unchanged


def test_portrait_lifts_when_its_pieces_are_gone():
    under = Card(2, covered_by={100})
    s = state([up(0, 8), up(1, 9), under], blockers=[Blocker(100, "portrait", {0, 1})])
    s = apply(s, play_card(0), Script())
    assert s.board[2].covered_by == {100} and not s.board[2].face_up
    s = apply(s, play_card(1), Script(reveals={2: (5, "h")}))
    assert not s.blockers and s.board[2].face_up and s.board[2].rank == 5


def test_draws_can_be_bought_only_when_the_pile_is_empty():
    s = state([up(0, 2)], stock=1)
    assert BUY_DRAWS not in legal_moves(s)
    s = apply(s, DRAW, Script(draws=[(5, "c")]))
    assert BUY_DRAWS in legal_moves(s)
    bought = apply(s, BUY_DRAWS, Script())
    assert len(bought.stock) == 5 and bought.economy.spent == 600


def test_win_pays_entry_cards_and_streak_coins():
    s = state([up(0, 8)])
    s.streak_coins = 50
    after = apply(s, play_card(0), Script())
    rules = Rules()
    assert after.won and after.over
    assert after.economy.coins == 10000 + 1200 + rules.coins_per_card * 1 + 50


def test_generated_levels_hide_what_the_player_cannot_see():
    for seed in range(50):
        s, deal = generate(seed)
        for card in s.board.values():
            if not card.face_up:
                assert card.rank is None and card.suit is None
        assert all(c.rank is None for c in s.stock)
        truths = [(t.rank, t.suit) for t in deal.cards.values() if t.rank is not None]
        dealt = truths + deal.stock + [s.waste and (s.waste.rank, s.waste.suit)]
        # One deck without repeats; a level needing more than 52 cards starts a second deck.
        assert max(Counter(dealt).values()) == -(-len(dealt) // 52)


def test_same_seed_same_game():
    def once():
        s, deal = generate(7)
        return play(s, deal, greedy_policy(0)).history

    assert once() == once()


@pytest.mark.parametrize("layout", ["peaks", "columns", "carpet"])
def test_games_run_to_the_end(layout):
    spec = LevelSpec(layout=layout)
    for name, policy_for in (("greedy", lambda seed: greedy_policy(5000)), ("random", lambda seed: random_policy(random.Random(seed)))):
        summary = run_many(policy_for, 40, spec)
        assert summary.games == 40, name
    assert run_many(lambda seed: greedy_policy(0), 40, spec).spent == 0
