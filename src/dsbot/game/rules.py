"""Legal moves and their effects (DESIGN.md 3a, 3e, 10).

Anything hidden is asked of an Oracle at the moment it becomes known: what a
face-down card is once uncovered, what the next draw is, what a "?" turns
into, and the next streak target. The simulator's oracle answers from the
deal; live play answers from the next screenshot.

Rules that have not been observed are switches on Rules, so the simulator can
measure how much each guess matters. Their defaults are the best guess.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from dsbot.game.cards import adjacent, shift
from dsbot.game.state import Card, GameState, Kind, StockCard, Streak, Waste


@dataclass(frozen=True)
class Rules:
    # Confirmed: a draw ends the streak, a bought wild does not (10).
    # Not yet observed in play:
    bonus_counts_for_streak: bool = True
    bought_wild_moves_runners: bool = False  # only plays and draws move a runner (3e)
    reward_to_top: bool = True  # streak draws and wilds go on top of the draw pile
    coins_per_card: int = 5  # part of the win payout; the split with streak coins is unknown (10, Q5)
    max_moves: int = 2000  # guard against a policy that never ends a game


class MoveKind(str, Enum):
    PLAY = "play"
    DRAW = "draw"
    BUY_WILD = "buy_wild"
    BUY_DRAWS = "buy_draws"  # the "+N" offer once the pile is empty
    GIVE_UP = "give_up"  # END LEVEL, then GIVE UP (Rule 2)


@dataclass(frozen=True)
class Move:
    kind: MoveKind
    card: int | None = None

    def __str__(self) -> str:
        return f"play {self.card}" if self.kind is MoveKind.PLAY else self.kind.value


DRAW = Move(MoveKind.DRAW)
BUY_WILD = Move(MoveKind.BUY_WILD)
BUY_DRAWS = Move(MoveKind.BUY_DRAWS)
GIVE_UP = Move(MoveKind.GIVE_UP)


class Oracle(Protocol):
    def reveal(self, state: GameState, card: Card) -> None:
        """Fill in a face-down card that was just uncovered (kind, rank, suit, bonus, runner_step)."""

    def resolve_question(self, state: GameState, card: Card) -> tuple:
        """What an uncovered "?" became: ("bonus", n), ("wild",) or ("runner", rank, suit, step)."""

    def draw(self, state: GameState, top: StockCard) -> tuple[int, str] | None:
        """Rank and suit of the card being drawn, or None for a wild."""

    def next_streak(self, state: GameState, completed: bool) -> Streak:
        """The streak after one is completed or broken."""

    def streak_coins(self, state: GameState) -> int:
        """Coins paid for completing a streak whose reward is "coins"."""


class IllegalMove(ValueError):
    pass


def can_play(state: GameState, card: Card, rules: Rules) -> bool:
    if card.covered_by or not card.face_up:
        return False
    if card.kind is Kind.WILD:
        return True
    if card.kind is Kind.BONUS:
        return True  # a +N card has no rank, so it is taken whenever it is uncovered
    if card.kind is Kind.QUESTION or card.rank is None:
        return False
    return state.waste.wild or adjacent(card.rank, state.waste.rank)


def can_buy_wild(state: GameState) -> bool:
    e = state.economy
    if state.waste.wild:
        return False  # pointless: anything already plays
    return e.free_wilds > 0 or (e.wild_price is not None and e.coins >= e.wild_price)


def can_buy_draws(state: GameState) -> bool:
    e = state.economy
    return not state.stock and e.draw_offer is not None and e.coins >= e.draw_offer[1]


def legal_moves(state: GameState, rules: Rules = Rules()) -> list[Move]:
    if state.over:
        return []
    moves = [Move(MoveKind.PLAY, c.id) for c in state.exposed() if can_play(state, c, rules)]
    if state.stock:
        moves.append(DRAW)
    if can_buy_draws(state):
        moves.append(BUY_DRAWS)
    if can_buy_wild(state):
        moves.append(BUY_WILD)
    moves.append(GIVE_UP)
    return moves


def _remove(state: GameState, card_id: int) -> None:
    """Take a card off the board, and lift any blocker whose last unlock card it was."""
    del state.board[card_id]
    state.removed.append(card_id)
    for other in state.board.values():
        other.covered_by.discard(card_id)
    for blocker in list(state.blockers.values()):
        blocker.unlock.discard(card_id)
        if not blocker.unlock:
            del state.blockers[blocker.id]
            for other in state.board.values():
                other.covered_by.discard(blocker.id)


def _shift_runners(state: GameState) -> None:
    for card in state.board.values():
        if card.kind is Kind.RUNNER and card.face_up and card.rank is not None:
            card.rank = shift(card.rank, card.runner_step)


def reveal_uncovered(state: GameState, oracle: Oracle) -> None:
    """Turn over newly uncovered cards and resolve uncovered "?" cards, until nothing changes."""
    changed = True
    while changed:
        changed = False
        for card in list(state.board.values()):
            if card.id not in state.board or card.covered_by:
                continue
            if not card.face_up:
                oracle.reveal(state, card)
                card.face_up = True
                changed = True
            if card.kind is Kind.QUESTION:
                outcome = oracle.resolve_question(state, card)
                if outcome[0] == "bonus":
                    card.kind, card.bonus = Kind.BONUS, outcome[1]
                elif outcome[0] == "wild":
                    # Seen once: the "?" spins away and a wild lands on top of the draw pile (3e).
                    _remove(state, card.id)
                    state.stock.insert(0, StockCard(wild=True))
                elif outcome[0] == "runner":
                    _, card.rank, card.suit, card.runner_step = outcome
                    card.kind = Kind.RUNNER
                else:
                    raise ValueError(f"unknown ? outcome {outcome}")
                changed = True


def _complete_streak(state: GameState, oracle: Oracle, rules: Rules) -> None:
    reward = state.streak.reward
    state.streaks_completed += 1
    if reward == "coins":
        state.streak_coins += oracle.streak_coins(state)
    elif reward in ("draw", "wild"):
        card = StockCard(wild=reward == "wild")
        state.stock.insert(0, card) if rules.reward_to_top else state.stock.append(card)
    state.streak = oracle.next_streak(state, completed=True)


def apply(state: GameState, move: Move, oracle: Oracle, rules: Rules = Rules()) -> GameState:
    """Return the state after `move`. The input state is not changed."""
    if move not in legal_moves(state, rules):
        raise IllegalMove(f"{move} is not legal here")
    s = state.copy()
    e = s.economy

    if move.kind is MoveKind.GIVE_UP:
        s.given_up = True
        return s

    if move.kind is MoveKind.BUY_WILD:
        if e.free_wilds:
            e.free_wilds -= 1
        else:
            e.coins -= e.wild_price
            e.spent += e.wild_price
        s.waste = Waste(None)
        if rules.bought_wild_moves_runners:
            s.moves += 1
            _shift_runners(s)
        return s

    if move.kind is MoveKind.BUY_DRAWS:
        count, price = e.draw_offer
        e.coins -= price
        e.spent += price
        s.stock.extend(StockCard() for _ in range(count))
        return s

    if move.kind is MoveKind.DRAW:
        top = s.stock.pop(0)
        drawn = None if top.wild else (top.rank, top.suit) if top.rank is not None else oracle.draw(s, top)
        if drawn is None:
            s.waste = Waste(None)
        else:
            s.waste = Waste(*drawn)
            s.played.append(drawn)
        s.draws += 1
        if s.streak.filled:
            s.streak = oracle.next_streak(s, completed=False)
    else:  # PLAY
        card = s.board[move.card]
        _remove(s, card.id)
        if card.kind is Kind.WILD:
            s.waste = Waste(None)
        elif card.kind is Kind.BONUS:
            s.stock.extend(StockCard() for _ in range(card.bonus))
        else:
            s.waste = Waste(card.rank, card.suit)
            s.played.append((card.rank, card.suit))
        if card.kind is not Kind.BONUS or rules.bonus_counts_for_streak:
            s.streak.filled += 1
            if s.streak.filled >= s.streak.target:
                _complete_streak(s, oracle, rules)

    s.moves += 1
    _shift_runners(s)
    reveal_uncovered(s, oracle)
    if s.won:
        e.coins += e.entry + rules.coins_per_card * len(s.removed) + s.streak_coins
    return s


def payout(state: GameState, rules: Rules = Rules()) -> int:
    """What a win pays back: the entry, coins per card removed, and streak coins (10)."""
    return state.economy.entry + rules.coins_per_card * len(state.removed) + state.streak_coins
