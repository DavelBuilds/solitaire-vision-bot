"""Solver V1 (DESIGN.md 5.4): plan the longest run of plays over what is visible,
and decide between a draw, a wild, a bundle of draws or giving up by expected cost.

Plays: a depth-first search over the visible board, playing cards only. A
face-down card turned over during the search counts as a reveal but stays
unknown, so the search never relies on hidden information. A line scores
one point per card played plus `reveal_weight` per card turned over, and the
first move of the best line is played. The solver replans after every move,
once the next frame shows what was revealed.

Stuck (no play): draw from the pile while it has cards (free). Otherwise use a
free wild if it finishes the board, then free +N draws, then a free wild, then compare a bought wild with the "+N" offer by coins per
unlock, and keep buying only while the estimated cost of finishing stays
below what a win pays back and the wallet keeps `reserve` coins (5.7).
"""

import math
from dataclasses import dataclass, field

from dsbot.game.cards import DECK, adjacent, shift
from dsbot.game.rules import (
    BUY_DRAWS,
    BUY_WILD,
    DRAW,
    GIVE_UP,
    Move,
    MoveKind,
    Rules,
    apply,
    can_buy_draws,
    can_buy_wild,
    legal_moves,
    payout,
)
from dsbot.game.state import Card, GameState, Kind, StockCard, Streak

STREAK_COIN_GUESS = 30  # streak coin rewards seen: 20-50
# Moves within this of the best count as equal, and the one freeing a puzzle-piece tile wins
# (the user, 2026-12-04: a tie-break only, never at the cost of a better move).
PIECE_TIE = 0.05
LATER = 0.999  # weight of each later step in a run, to break ties toward earlier reveals


def first_deck_left(state: GameState) -> tuple[list[tuple[int, str]], int]:
    """The first deck's unseen cards, and how many of them are left for the pile.

    A level is dealt from one 52-card deck, board first, then the waste and the pile, and
    a fresh deck starts once it runs out (recordings, DESIGN.md 13: repeats stay at the
    misread rate until about 36 cards have shown, then climb to 88%). The face-down board
    cards come from the first deck too, so they use up its unseen cards before the pile does.
    """
    seen = state.seen_cards()
    unseen = [c for c in DECK if c not in seen]
    face_down = sum(1 for c in state.board.values() if not c.face_up)
    return unseen, len(unseen) - face_down


FIRST_DECK_FADE = 10  # first-deck cards left for the pile over which the odds blend into a full deck


def first_deck_weight(state: GameState) -> float:
    """How likely the next unknown pile card is still from the first deck (else a fresh one).

    It is 1 while 10 or more of the first deck's unseen cards are left for the pile, and falls
    to 0 as they run out. A hard switch at 0 left scored worse than the old rule on the 954
    recorded draws, because the board reader cannot count face-down cards it cannot see
    (fully buried, or under a portrait or the carpet). The blend scored best (Brier 0.2143
    against 0.2166 for the old rule, on both halves of the recordings, DESIGN.md 13).
    """
    _, left = first_deck_left(state)
    return min(1.0, max(0.0, left / FIRST_DECK_FADE))


class BlindOracle:
    """Answers the rules engine without inventing anything: revealed cards stay unknown."""

    def reveal(self, state: GameState, card: Card) -> None:
        card.kind, card.rank, card.suit = Kind.NORMAL, None, None

    def resolve_question(self, state: GameState, card: Card) -> tuple:
        return ("bonus", 0)  # playable, adds nothing: the least it could be

    def draw(self, state: GameState, top: StockCard) -> tuple[int, str] | None:
        raise RuntimeError("the play search never draws")

    def next_streak(self, state: GameState, completed: bool) -> Streak:
        return Streak(state.streak.target, 0, None)

    def streak_coins(self, state: GameState) -> int:
        return 0


@dataclass(frozen=True)
class SolverConfig:
    reveal_weight: float = 2.0  # tuned in the simulator: 0 loses 5-6 points of win rate, 1-4 are level
    partial_weight: float = 0.5  # per face-down card that loses a cover but stays covered
    max_nodes: int = 400  # search states per decision
    cards_per_unlock: float = 2.0  # cards a stuck position usually yields once unlocked (tuned: 2 nets the most)
    value_margin: float = 1.0  # keep buying while estimated cost < margin x win payout
    reserve: int | None = None  # coins never spent below; None means the stage entry
    max_spend: int | None = None  # hard cap per level
    # From you, 2026-11-11: +N draws rarely win a level, so on hard levels give up and replay
    # until a bought wild can finish the board, and then buy it whatever the payout.
    finishing_wild_only: bool = False
    # The buy-or-give-up line in Solver V2 (DESIGN step 9): a give-up means replaying, and a
    # try is won about `replay_win_rate` of the time, worth `replay_prior` tries of evidence;
    # each try lost on this level (`level_losses`, from the orchestrator) lowers it.
    level_losses: int = 0
    replay_win_rate: float = 0.4
    replay_prior: float = 8.0


@dataclass
class Advice:
    move: Move | None  # None: nothing to do yet (the Advisor uses it while no cards show)
    reason: str
    line: list[Move] = field(default_factory=list)  # the planned plays, first one is `move`
    odds: float | None = None  # chance one draw unlocks a play, when stuck


class GreedySolver:
    def __init__(self, config: SolverConfig = SolverConfig()):
        self.config = config

    def __call__(self, state: GameState, rules: Rules = Rules()) -> Move:
        return self.advise(state, rules).move

    # ---- plays ------------------------------------------------------------------------------

    def best_line(self, state: GameState, rules: Rules) -> tuple[float, list[Move]]:
        oracle = BlindOracle()
        budget = [self.config.max_nodes]
        seen: dict[tuple, float] = {}

        def key(s: GameState) -> tuple:
            return (frozenset(s.board), s.waste.rank, s.moves if _has_runners(s) else 0)

        def search(s: GameState, top: bool = False) -> tuple[float, list[Move]]:
            plays = [m for m in legal_moves(s, rules) if m.kind is MoveKind.PLAY]
            best: tuple[float, list[Move]] = (0.0, [])
            options: list[tuple[float, list[Move]]] = []
            for move in plays:
                if budget[0] <= 0:
                    break
                budget[0] -= 1
                hidden = {i: len(c.covered_by) for i, c in s.board.items() if not c.face_up}
                nxt = apply(s, move, oracle, rules)
                reveals = sum(1 for i in hidden if i not in nxt.board or nxt.board[i].face_up)
                # A face-down card that loses one of several covers is on its way out: some credit
                # (live 09:36: the 2♠ over a face-down card scored the same as a bare 2♦).
                loosened = sum(
                    1 for i, n in hidden.items()
                    if i in nxt.board and not nxt.board[i].face_up and len(nxt.board[i].covered_by) < n
                )
                gain = 1.0 + self.config.reveal_weight * reveals + self.config.partial_weight * loosened
                k = key(nxt)
                if k in seen:
                    sub = (seen[k], [])
                else:
                    sub = search(nxt)
                    seen[k] = sub[0]
                # Gains further down the run count a little less, so among runs of equal worth
                # the one that turns cards over soonest wins (live 09:26: 9♦ (nothing under
                # it), then 10♦, 9♥, when 9♥ first would show its two cards first).
                value = gain + LATER * sub[0]
                if top:
                    options.append((value, [move, *sub[1]]))
                if value > best[0]:
                    best = (value, [move, *sub[1]])
            if top and state.pieces:
                return prefer_pieces(state, options, PIECE_TIE, best)
            return best

        return search(state, top=True)

    # ---- stuck ------------------------------------------------------------------------------

    def draw_odds(self, state: GameState) -> float:
        """Chance that one draw unlocks a visible play (5.4): from the first deck's unseen cards,
        blending into a full second deck as the first runs out (`first_deck_weight`)."""
        targets = set()
        for card in state.exposed():
            if card.rank is None or not card.face_up:
                continue
            rank = shift(card.rank, card.runner_step) if card.kind is Kind.RUNNER else card.rank
            targets.add(rank)
        unseen, _ = first_deck_left(state)
        w = first_deck_weight(state)

        def share(pool) -> float:
            return sum(1 for rank, _ in pool if any(adjacent(rank, t) for t in targets)) / len(pool) if pool else 0.0

        return w * share(unseen) + (1 - w) * share(DECK)

    def _finishing_wild(self, state: GameState, rules: Rules, p: float) -> Advice:
        """Buy a wild only if it finishes the board and the reserve and cap allow it; never
        buy +N draws. Otherwise give up, so the level is replayed."""
        e = state.economy
        reserve = e.entry if self.config.reserve is None else self.config.reserve
        if not (can_buy_wild(state) and e.wild_price is not None):
            return Advice(GIVE_UP, "no play and no wild to buy: give up and replay", odds=p)
        if state.hidden:
            return Advice(GIVE_UP, "cards are still hidden (carpet roll or portrait): give up and replay", odds=p)
        if not self.wild_finishes(state, rules):
            return Advice(GIVE_UP, "no play, and a wild would not finish the board: give up and replay", odds=p)
        price = e.wild_price
        if e.coins - price < reserve:
            return Advice(GIVE_UP, f"a wild for {price:,} would leave less than the {reserve:,} reserve: give up", odds=p)
        if self.config.max_spend is not None and e.spent + price > self.config.max_spend:
            return Advice(GIVE_UP, f"a wild for {price:,} would pass the {self.config.max_spend:,} cap: give up", odds=p)
        return Advice(BUY_WILD, f"buy a wild for {price:,}: it finishes the board", odds=p)

    def wild_finishes(self, state: GameState, rules: Rules) -> bool:
        """Whether a wild, then the best run from it, clears every card on the board."""
        s = apply(state, BUY_WILD, BlindOracle(), rules)
        _, line = self.best_line(s, rules)
        for move in line:
            s = apply(s, move, BlindOracle(), rules)
        return not s.board

    def unlocks_needed(self, state: GameState) -> int:
        return max(1, math.ceil(len(state.board) / self.config.cards_per_unlock))

    def stuck(self, state: GameState, rules: Rules) -> Advice:
        e = state.economy
        p = self.draw_odds(state)
        if state.stock:
            return Advice(DRAW, "no play: draw from the pile", odds=p)
        if can_buy_wild(state) and e.free_wilds and self.wild_finishes(state, rules):
            # A sure finish beats a chance at one, and keeps the free draws for later
            # levels (live 02:33: one Q♣ left, 2 free +5s and 3 free wilds).
            return Advice(BUY_WILD, "no play and the pile is empty: a free wild finishes the board", odds=p)
        if can_buy_draws(state) and e.draw_offer[1] == 0:
            return Advice(BUY_DRAWS, f"no play and the pile is empty: use the free +{e.draw_offer[0]} draws", odds=p)
        if can_buy_wild(state) and e.free_wilds:
            return Advice(BUY_WILD, "no play and the pile is empty: use a free wild", odds=p)

        if self.config.finishing_wild_only:
            return self._finishing_wild(state, rules, p)
        return self.paid(state, rules, p)

    def paid(self, state: GameState, rules: Rules, p: float) -> Advice:
        """Stuck with the pile empty and nothing free: buy a wild or +N draws, or give up."""
        e = state.economy
        if state.hidden:
            return Advice(GIVE_UP, "cards are still hidden (carpet roll or portrait), so no buy can be judged: give up", odds=p)
        needed = self.unlocks_needed(state)
        win_value = payout(state, rules) * self.config.value_margin
        reserve = e.entry if self.config.reserve is None else self.config.reserve
        streak_at_stake = self._streak_value(state)

        options: list[tuple[float, Move, str]] = []
        if can_buy_wild(state) and e.wild_price is not None:
            options.append((e.wild_price, BUY_WILD, f"buy a wild for {e.wild_price:,}"))
        if can_buy_draws(state):
            n, price = e.draw_offer
            useful = (1 - (1 - p) ** n) if needed <= 1 else min(n * p, needed)
            cost = price / useful + streak_at_stake if useful > 0 else math.inf
            options.append((cost, BUY_DRAWS, f"buy +{n} draws for {price:,}"))
        if not options:
            return Advice(GIVE_UP, "no play, no draws, nothing affordable: give up", odds=p)

        def price_of(move: Move) -> int:
            return e.wild_price if move is BUY_WILD else e.draw_offer[1]

        # Drop what the reserve or the cap rules out before choosing, so a cheaper-per-unlock
        # wild over the cap does not hide +N draws within it (live 09:22: a 3,600 wild over a
        # 3,000 cap, and +5 for 2,900 never tried).
        allowed = []
        refusal = None
        for option in options:
            price, label = price_of(option[1]), option[2]
            if e.coins - price < reserve:
                refusal = refusal or f"{label} would leave less than the {reserve:,} reserve: give up"
            elif self.config.max_spend is not None and e.spent + price > self.config.max_spend:
                refusal = refusal or f"{label} would pass the {self.config.max_spend:,} cap: give up"
            else:
                allowed.append(option)
        if not allowed:
            return Advice(GIVE_UP, refusal, odds=p)
        cost, move, label = min(allowed, key=lambda o: o[0])
        to_finish = cost * needed
        if to_finish > win_value:
            return Advice(
                GIVE_UP,
                f"finishing would cost about {to_finish:,.0f} ({needed} unlocks) against a {win_value:,.0f} payout: give up",
                odds=p,
            )
        return Advice(move, f"{label}: about {cost:,.0f} per unlock, {needed} unlock(s) to go", odds=p)

    def _streak_value(self, state: GameState) -> float:
        """Coins a draw throws away by resetting a part-filled streak (a bought wild keeps it)."""
        s, e = state.streak, state.economy
        if not s.filled or not s.target:
            return 0.0
        if s.reward == "coins":
            value = STREAK_COIN_GUESS
        elif s.reward == "wild":
            value = e.wild_price or 0
        elif s.reward == "draw" and e.draw_offer:
            value = e.draw_offer[1] / e.draw_offer[0]
        else:
            value = 0
        return value * s.filled / s.target

    # ---- both -------------------------------------------------------------------------------

    def advise(self, state: GameState, rules: Rules = Rules()) -> Advice:
        if state.over:
            return Advice(GIVE_UP, "the level is over")
        value, line = self.best_line(state, rules)
        if line:
            return Advice(line[0], f"run of {len(line)} play(s), score {value:.1f}", line)
        return self.stuck(state, rules)


def prefer_pieces(state: GameState, options: list, tie: float, best):
    """Among options (value, [move, ...]) within `tie` of the best value, the one whose first
    move frees the most puzzle-piece tiles, then lies on the most, then scores best."""
    if not options:
        return best
    top = max(v for v, _ in options)
    close = [o for o in options if o[0] >= top - tie]

    def rank(o):
        move = o[1][0]
        gain = state.piece_gain(move.card) if move.card is not None else (0, 0)
        return (*gain, o[0])

    pick = max(close, key=rank)
    return pick if rank(pick)[:2] > (0, 0) else best


def _has_runners(state: GameState) -> bool:
    return any(c.kind is Kind.RUNNER for c in state.board.values())
