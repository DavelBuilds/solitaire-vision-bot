"""Solver V2 (DESIGN.md 5.4, M7): choose among the free moves by playing them out.

When there is more than one free move (each visible play, and a draw while the pile
has cards), each candidate is tried in `rollouts` sampled worlds: the face-down
cards and the unknown pile cards are dealt at random from the cards not yet seen,
and the rest of the level is played out by a fast greedy policy that never buys.
The same worlds are used for every candidate, so the comparison is fair. The move
with the best mean score (a win counts 1, plus a little for cards cleared) is played.

With no free move, drawing and free boosters are V1's. Paying for a wild or +N draws is
decided here (DESIGN step 9): the same kind of playouts give the chance each buy finishes the
level, and a buy is made when that chance times what a give-up costs (the replays it takes to
win the level some other time) is more than its price.

The playout is a cut-down copy of the rules for speed: runners keep their current
rank, "?" cards count as free +0 cards, and streak rewards are left out. These
simplifications apply to every candidate alike.
"""

import random
from dataclasses import dataclass

from dsbot.game.cards import DECK
from dsbot.game.rules import BUY_DRAWS, BUY_WILD, DRAW, GIVE_UP, Move, MoveKind, Rules, can_buy_draws, can_buy_wild, legal_moves
from dsbot.game.state import GameState, Kind
from dsbot.solver.greedy import Advice, GreedySolver, SolverConfig, first_deck_left, first_deck_weight, prefer_pieces

PIECE_TIE = 0.02  # rollout values within this of the best count as equal for the piece tie-break
WILD_RANK = 0  # rank code for a wild on the waste (or in the pile)
FREE = -1  # a bonus or "?" card on the board: playable whenever exposed, no rank
BUY_ROLLOUTS = 2  # buy decisions are rare and costly: this many times the usual playouts


@dataclass(frozen=True)
class RolloutConfig:
    rollouts: int = 24  # sampled worlds per decision
    clear_weight: float = 0.3  # score for a lost level: this x the share of cards cleared
    seed: int = 0
    # Also try drawing while a play is open (holding a card back). Off: on 2,000 simulated
    # levels it lost 2 points against V1, and leaving it out gained 4 (DESIGN.md 13, M7).
    draw_while_plays: bool = False
    # Among moves scoring within this of the best, take the one that turns over the most
    # face-down cards at once (0: off). Playouts see their sampled hidden cards, so showing
    # a card sooner is worth nothing to them (live 2026-12-06 00:50: A♠ before Q♦ on K♣).
    reveal_tie: float = 0.05


def _adj(a: int, b: int) -> bool:
    return a == WILD_RANK or b == WILD_RANK or (a - b) % 13 in (1, 12)


class _World:
    """One sampled level, small and mutable: ranks by card id, covers, pile of ranks."""

    __slots__ = ("rank", "covers", "under", "blockers", "pile", "bonus", "waste", "size", "left", "extra")

    def __init__(self, state: GameState, rng: random.Random, unseen: list, pile_from_first: bool = True):
        deck = list(unseen)
        rng.shuffle(deck)
        extra = []

        def deal() -> int:
            nonlocal deck
            if not deck:
                deck = [r for r, _ in DECK]
                rng.shuffle(deck)
            r = deck.pop()
            return r if isinstance(r, int) else r[0]

        self.rank: dict[int, int] = {}
        self.bonus: dict[int, int] = {}
        for c in state.board.values():
            if c.kind is Kind.WILD:
                self.rank[c.id] = WILD_RANK
            elif c.kind in (Kind.BONUS, Kind.QUESTION):
                self.rank[c.id], self.bonus[c.id] = FREE, c.bonus
            elif c.face_up and c.rank is not None:
                self.rank[c.id] = c.rank
            else:
                self.rank[c.id] = deal()  # face-down (or unread): a sampled card
        self.covers = {c.id: set(c.covered_by) for c in state.board.values()}
        self.under: dict[int, list[int]] = {}
        for cid, cov in self.covers.items():
            for top in cov:
                self.under.setdefault(top, []).append(cid)
        self.blockers = {b.id: set(b.unlock) for b in state.blockers.values()}
        if not pile_from_first:
            deck = []  # the first deck is used up by the board: the pile comes from a fresh one
        self.pile = [WILD_RANK if s.wild else s.rank if s.rank is not None else deal() for s in state.stock]
        self.waste = WILD_RANK if state.waste.wild else state.waste.rank
        self.size = len(state.board) + len(state.removed)
        self.left = len(state.board)
        self.extra = deal  # more cards for bonus draws

    def exposed(self) -> list[int]:
        return [i for i, cov in self.covers.items() if not cov]

    def playable(self) -> list[int]:
        w = self.waste
        return [i for i, cov in self.covers.items() if not cov and (self.rank[i] in (FREE, WILD_RANK) or _adj(self.rank[i], w))]

    def play(self, cid: int) -> None:
        r = self.rank.pop(cid)
        del self.covers[cid]
        self.left -= 1
        if r == FREE:
            self.pile.extend(self.extra() for _ in range(self.bonus.get(cid, 0)))
        else:
            self.waste = r
        for other in self.under.pop(cid, ()):
            if other in self.covers:
                self.covers[other].discard(cid)
        for bid in list(self.blockers):
            unlock = self.blockers[bid]
            unlock.discard(cid)
            if not unlock:
                del self.blockers[bid]
                for other in self.under.pop(bid, ()):
                    if other in self.covers:
                        self.covers[other].discard(bid)

    def draw(self) -> bool:
        if not self.pile:
            return False
        self.waste = self.pile.pop(0)
        return True

    def apply(self, move: Move) -> None:
        if move.kind is MoveKind.PLAY:
            self.play(move.card)
        else:
            self.draw()

    def playout(self, max_moves: int = 400) -> None:
        """Greedy, no buying: free cards first, then the play that uncovers most, else draw."""
        for _ in range(max_moves):
            if not self.left:
                return
            plays = self.playable()
            if not plays:
                if not self.draw():
                    return
                continue
            best, best_score = None, -1.0
            for i in plays:
                r = self.rank[i]
                if r == FREE:
                    best = i
                    break
                freed = sum(1 for o in self.under.get(i, ()) if o in self.covers and len(self.covers[o]) == 1)
                # a wild is kept for when nothing else plays
                score = -0.5 if r == WILD_RANK else freed + 0.01 * len(self.under.get(i, ()))
                if score > best_score:
                    best, best_score = i, score
            self.play(best)

    def score(self, clear_weight: float) -> float:
        if not self.left:
            return 1.0
        return clear_weight * (1 - self.left / self.size)


def _reveals(state: GameState, move: Move) -> int:
    """Face-down cards this play turns over at once (covered by it alone)."""
    if move.kind is not MoveKind.PLAY:
        return 0
    return sum(1 for c in state.board.values() if not c.face_up and c.covered_by == {move.card})


class RolloutSolver(GreedySolver):
    def __init__(self, config: SolverConfig = SolverConfig(), rollout: RolloutConfig = RolloutConfig()):
        super().__init__(config)
        self.rollout = rollout
        self.rng = random.Random(rollout.seed)

    def unseen(self, state: GameState) -> list:
        """The first deck's unseen cards. A world deals the face-down board cards from them,
        then (with `first_deck_weight`) the pile, then a fresh full deck once they run out."""
        return first_deck_left(state)[0]

    def candidates(self, state: GameState, rules: Rules) -> list[Move]:
        moves = [m for m in legal_moves(state, rules) if m.kind is MoveKind.PLAY]
        if state.stock and (self.rollout.draw_while_plays or not moves):
            moves.append(DRAW)
        return moves

    def evaluate(self, state: GameState, moves: list[Move]) -> list[float]:
        unseen = self.unseen(state)
        weight = first_deck_weight(state)
        totals = [0.0] * len(moves)
        for _ in range(self.rollout.rollouts):
            seed = self.rng.random()
            first = self.rng.random() < weight  # whether this world's pile still comes from the first deck
            for k, move in enumerate(moves):
                world = _World(state, random.Random(seed), unseen, first)  # the same world for each move
                world.apply(move)
                world.playout()
                totals[k] += world.score(self.rollout.clear_weight)
        return [t / self.rollout.rollouts for t in totals]

    def advise(self, state: GameState, rules: Rules = Rules()) -> Advice:
        if state.over:
            return Advice(GIVE_UP, "the level is over")
        moves = self.candidates(state, rules)
        plays = [m for m in moves if m.kind is MoveKind.PLAY]
        if not plays:
            return self.stuck(state, rules)  # V1: draw, booster, buy or give up
        if len(moves) == 1:
            return Advice(moves[0], "the only free move", [moves[0]])
        values = self.evaluate(state, moves)
        best = max(range(len(moves)), key=lambda k: values[k])
        if self.rollout.reveal_tie > 0:
            top = values[best]
            close = [k for k in range(len(moves)) if values[k] >= top - self.rollout.reveal_tie]
            best = max(close, key=lambda k: (_reveals(state, moves[k]), values[k]))
        if state.pieces:
            # Playouts share their worlds, so equal moves score alike; 0.02 is about one
            # world in 24 going the other way.
            options = [(values[k], [m]) for k, m in enumerate(moves)]
            picked = prefer_pieces(state, options, PIECE_TIE, options[best])
            best = options.index(picked)
        move = moves[best]
        what = "draw" if move is DRAW else "play"
        # The line is the one move: the next is chosen afresh once its result shows.
        return Advice(move, f"{what}: {values[best]:.0%} by {self.rollout.rollouts} playouts", [move])

    # ---- buying ---------------------------------------------------------------------------

    def replay_cost(self, state: GameState) -> float:
        """Coins a give-up costs: the entries it takes, on average, to win this level by
        replaying. Each try is won about `replay_win_rate` of the time, held as
        `replay_prior` tries of evidence, so every try lost here lowers it."""
        c = self.config
        q = c.replay_win_rate * c.replay_prior / (c.replay_prior + c.level_losses)
        return state.economy.entry / q

    def finish_odds(self, state: GameState, buys: list[Move]) -> list[float]:
        """For each buy, the share of sampled worlds in which it lets the level be cleared."""
        unseen = self.unseen(state)
        weight = first_deck_weight(state)
        n = self.rollout.rollouts * BUY_ROLLOUTS
        wins = [0] * len(buys)
        for _ in range(n):
            seed = self.rng.random()
            first = self.rng.random() < weight
            for k, move in enumerate(buys):
                world = _World(state, random.Random(seed), unseen, first)
                if move is BUY_WILD:
                    world.waste = WILD_RANK
                else:
                    world.pile.extend(world.extra() for _ in range(state.economy.draw_offer[0]))
                world.playout()
                wins[k] += not world.left
        return [w / n for w in wins]

    def paid(self, state: GameState, rules: Rules, p: float) -> Advice:
        e = state.economy
        if state.hidden:
            # Live 2026-12-06 04:48: +5 draws judged 85% to finish three cards on the carpet;
            # its roll held more, twice. The user buys only once every card shows.
            return Advice(GIVE_UP, "cards are still hidden (carpet roll or portrait), so no buy can be judged: give up", odds=p)
        buys, prices, labels = [], [], []
        if can_buy_wild(state) and e.wild_price is not None:
            buys.append(BUY_WILD)
            prices.append(e.wild_price)
            labels.append(f"a wild for {e.wild_price:,}")
        if can_buy_draws(state):
            n, price = e.draw_offer
            buys.append(BUY_DRAWS)
            prices.append(price + self._streak_value(state))  # draws reset a part-filled streak
            labels.append(f"+{n} draws for {price:,}")
        if not buys:
            return Advice(GIVE_UP, "no play, no draws, nothing affordable: give up", odds=p)
        replay = self.replay_cost(state)
        odds = self.finish_odds(state, buys)
        gains = [f * replay - price for f, price in zip(odds, prices)]
        sums = ", ".join(f"{label} finishes {f:.0%}" for label, f in zip(labels, odds))
        why = f"{sums}; a give-up costs about {replay:,.0f} in replays"
        worth = sorted((i for i in range(len(buys)) if gains[i] > 0), key=lambda i: -gains[i])
        if not worth:
            return Advice(GIVE_UP, f"{why}: give up", odds=p)
        reserve = e.entry if self.config.reserve is None else self.config.reserve
        refusal = None
        for k in worth:
            # A worthwhile buy the reserve or cap rules out leaves the next one in play.
            price = e.wild_price if buys[k] is BUY_WILD else e.draw_offer[1]
            if e.coins - price < reserve:
                refusal = refusal or f"{labels[k]} is worth it, but would leave less than the {reserve:,} reserve"
            elif self.config.max_spend is not None and e.spent + price > self.config.max_spend:
                refusal = refusal or f"{labels[k]} is worth it, but would pass the {self.config.max_spend:,} cap"
            else:
                return Advice(buys[k], f"{why}: buy {labels[k]}", odds=p)
        return Advice(GIVE_UP, f"{why}: {refusal}: give up", odds=p)
