"""What is known about a game in progress (DESIGN.md 5.3).

Everything hidden is None: face-down board cards, the draw pile below its
top, an unresolved "?" card. The same state serves the live game (filled
from the vision readers) and the simulator (which keeps the truth apart, in
dsbot.game.simulator.Deal).
"""

import copy
import dataclasses
from dataclasses import dataclass, field
from enum import Enum


class Kind(str, Enum):
    NORMAL = "normal"
    WILD = "wild"  # a wild lying on the board
    BONUS = "bonus"  # "+N": adds N cards to the draw pile
    QUESTION = "question"  # green "?": resolves once uncovered
    RUNNER = "runner"  # rank shifts by runner_step after every move


@dataclass
class Card:
    id: int
    kind: Kind = Kind.NORMAL
    rank: int | None = None  # 1-13; None while face-down, and for wild, bonus and "?"
    suit: str | None = None
    face_up: bool = False  # covered cards can be face-up too (stacked columns)
    bonus: int = 0  # N on a bonus card
    runner_step: int = 0  # +1 or -1 on a runner
    covered_by: set[int] = field(default_factory=set)  # card and blocker ids on top


@dataclass
class Blocker:
    """A portrait or the red-carpet roll: covers cards until every card in `unlock` is removed.

    For a portrait, `unlock` is the cards holding its pieces.
    """

    id: int
    kind: str  # "portrait" or "carpet"
    unlock: set[int]


@dataclass
class Waste:
    rank: int | None  # None for a wild
    suit: str | None = None

    @property
    def wild(self) -> bool:
        return self.rank is None


@dataclass
class StockCard:
    """A card in the draw pile, as far as it is known."""

    wild: bool = False  # a wild shows as a yellow edge, so its depth is known
    rank: int | None = None  # only when shown face-up on top
    suit: str | None = None
    deal: int | None = None  # simulator only: index into the deal's draw pile


@dataclass
class Streak:
    target: int  # dots in the row
    filled: int = 0
    reward: str | None = None  # "coins", "draw" or "wild"


@dataclass
class Economy:
    coins: int
    entry: int  # stage cost, already paid
    wild_price: int | None
    free_wilds: int = 0
    draw_offer: tuple[int, int] | None = None  # (N cards, price), offered once the draw pile is empty
    spent: int = 0  # coins spent inside this level


@dataclass
class GameState:
    board: dict[int, Card]
    blockers: dict[int, Blocker]
    waste: Waste
    stock: list[StockCard]  # index 0 is the next draw
    streak: Streak
    economy: Economy
    played: list[tuple[int, str]] = field(default_factory=list)  # normal cards that reached the waste
    removed: list[int] = field(default_factory=list)  # board card ids, in order
    moves: int = 0  # plays and draws: what moves a runner
    draws: int = 0
    streaks_completed: int = 0
    streak_coins: int = 0  # coins from completed streaks, paid out with a win
    given_up: bool = False
    # Puzzle-piece tiles still to collect: for each, the board cards lying on it. Used only to
    # break ties between moves (the user, 2026-12-04: prefer cards with puzzle pieces).
    pieces: list[frozenset[int]] = field(default_factory=list)
    # Cards the screen does not show yet: under the red carpet's roll or a portrait (not in
    # `board` at all). While true, nothing can say a buy finishes the level.
    hidden: bool = False

    def copy(self) -> "GameState":
        """A copy whose mutable parts are independent (much faster than deepcopy)."""
        return dataclasses.replace(
            self,
            board={i: dataclasses.replace(c, covered_by=set(c.covered_by)) for i, c in self.board.items()},
            blockers={i: Blocker(b.id, b.kind, set(b.unlock)) for i, b in self.blockers.items()},
            waste=copy.copy(self.waste),
            stock=[copy.copy(s) for s in self.stock],
            streak=copy.copy(self.streak),
            economy=copy.copy(self.economy),
            played=list(self.played),
            removed=list(self.removed),
        )

    @property
    def won(self) -> bool:
        return not self.board

    @property
    def over(self) -> bool:
        return self.won or self.given_up

    def piece_gain(self, card: int) -> tuple[int, int]:
        """(tiles this play frees, tiles it lies on): a tile is freed when this card is
        the last one on it still on the board."""
        on = [p for p in self.pieces if card in p]
        freed = sum(1 for p in on if all(i == card or i not in self.board for i in p))
        return freed, len(on)

    def exposed(self) -> list[Card]:
        """Board cards with nothing on top of them."""
        return [c for c in self.board.values() if not c.covered_by]

    def seen_cards(self) -> set[tuple[int, str]]:
        """Every normal card whose rank and suit are known: on the board, played, or on top of the pile."""
        seen = set(self.played)
        seen |= {(c.rank, c.suit) for c in self.board.values() if c.rank is not None and c.suit}
        seen |= {(s.rank, s.suit) for s in self.stock if s.rank is not None and s.suit}
        if self.waste.rank is not None and self.waste.suit:
            seen.add((self.waste.rank, self.waste.suit))
        return seen
