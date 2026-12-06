"""Random levels and full games, to measure policies without the emulator (DESIGN.md 7).

A generated level is a GameState showing only what the player would see,
plus a Deal holding the hidden truth. DealOracle answers the rules engine
from the Deal, so a policy never sees anything it could not see on screen.

Level shapes follow what was recorded (3b, 3d, 3e): peaks of overlapping
rows, stacked columns, and the red carpet (columns under a roll that lifts
once the left side is cleared), with bonus, wild, "?" and runner cards, and
puzzle portraits. Cards come from shuffled 52-card decks without repeats,
which the recordings support (no frame shows the same card twice).
Numbers not measured in the game (special-card rates, "?" odds, streak coin
amounts) are guesses in LevelSpec.
"""

import random
from dataclasses import dataclass, field
from typing import Callable

from dsbot.game.cards import DECK
from dsbot.game.rules import Move, MoveKind, Rules, apply, legal_moves, reveal_uncovered
from dsbot.game.state import Blocker, Card, Economy, GameState, Kind, StockCard, Streak, Waste

Policy = Callable[[GameState, Rules], Move]


@dataclass(frozen=True)
class Prices:
    coins: int
    entry: int
    wild: int
    draw_offer: tuple[int, int]  # (N, price)
    free_wilds: int = 0


# Prices as recorded: the throwaway account around level 20 (3d) and the main account around level 190 (3e).
EARLY = Prices(coins=15000, entry=1200, wild=800, draw_offer=(5, 600))
LATE = Prices(coins=25000, entry=2300, wild=5800, draw_offer=(5, 4600))


@dataclass(frozen=True)
class LevelSpec:
    layout: str | None = None  # "peaks", "columns" or "carpet"; None picks one
    # Starting draw pile, inclusive range. Not measured: the pile art shows at most 16 edges,
    # and most recorded starts show all 16 (DESIGN.md 13), so the real size is often larger.
    stock: tuple[int, int] = (14, 22)
    prices: Prices = LATE
    bonus_rate: float = 0.04  # bonus cards showed at 13 of 45 starts, usually 1 or 2
    wild_rate: float = 0.02
    question_rate: float = 0.03
    runner_rate: float = 0.03
    portrait_chance: float = 0.6  # pieces showed at 33 of 45 recorded level starts
    question_odds: tuple[float, float, float] = (0.45, 0.45, 0.10)  # bonus, wild, runner (only the first two seen)
    bonus_sizes: tuple[int, ...] = (1, 2, 3, 4, 5)
    streak_targets: tuple[int, ...] = (4, 5, 6, 7, 8)
    streak_rewards: tuple[str, ...] = ("coins", "draw", "wild")
    streak_coin_amounts: tuple[int, ...] = (20, 30, 50)


@dataclass
class Truth:
    kind: Kind
    rank: int | None = None
    suit: str | None = None
    bonus: int = 0
    step: int = 0


@dataclass
class Deal:
    cards: dict[int, Truth]  # what each face-down board card really is
    stock: list[tuple[int, str]]  # the starting draw pile, top first
    questions: dict[int, tuple]  # what each "?" becomes
    spec: LevelSpec
    rng: random.Random
    rest: list[tuple[int, str]] = field(default_factory=list)  # undealt cards, for draws added later

    def next_card(self) -> tuple[int, str]:
        if not self.rest:
            self.rest = list(DECK)
            self.rng.shuffle(self.rest)
        return self.rest.pop()


class DealOracle:
    def __init__(self, deal: Deal):
        self.deal = deal

    def reveal(self, state: GameState, card: Card) -> None:
        truth = self.deal.cards[card.id]
        card.kind, card.rank, card.suit = truth.kind, truth.rank, truth.suit
        card.bonus, card.runner_step = truth.bonus, truth.step

    def resolve_question(self, state: GameState, card: Card) -> tuple:
        return self.deal.questions[card.id]

    def draw(self, state: GameState, top: StockCard) -> tuple[int, str] | None:
        if top.deal is not None:
            return self.deal.stock[top.deal]
        return self.deal.next_card()

    def next_streak(self, state: GameState, completed: bool) -> Streak:
        spec, rng = self.deal.spec, self.deal.rng
        return Streak(rng.choice(spec.streak_targets), 0, rng.choice(spec.streak_rewards))

    def streak_coins(self, state: GameState) -> int:
        return self.deal.rng.choice(self.deal.spec.streak_coin_amounts)


# ---- layouts: lists of (covered_by ids, face_up) per card id --------------------------------


def _peaks(rng: random.Random) -> list[tuple[set[int], bool]]:
    """Rows that widen downwards; each card is covered by the one or two nearest below it.

    Only the bottom row starts face-up.
    """
    rows = rng.randint(3, 4)
    bottom = rng.randint(6, 10)
    widths = sorted({max(2, round(bottom * (r + 1) / rows)) for r in range(rows)})
    ids, n = [], 0
    for w in widths:
        ids.append(list(range(n, n + w)))
        n += w
    cards = []
    for r, row in enumerate(ids):
        for i in range(len(row)):
            below = set()
            if r + 1 < len(ids):
                nxt = ids[r + 1]
                x = (i + 0.5) / len(row)
                below = {nxt[j] for j in range(len(nxt)) if abs((j + 0.5) / len(nxt) - x) < 0.8 / len(nxt)}
            cards.append((below, r == len(ids) - 1))
    return cards


def _columns(rng: random.Random, count: int | None = None) -> tuple[list[tuple[set[int], bool]], list[list[int]]]:
    """Stacks where each card is covered by the next. The top card is face-up, a few under it are too."""
    count = count or rng.randint(5, 8)
    cards, columns = [], []
    for _ in range(count):
        depth = rng.randint(2, 5)
        column = []
        for k in range(depth):
            card_id = len(cards)
            top = k == depth - 1
            cards.append(({card_id + 1} if not top else set(), top or rng.random() < 0.15))
            column.append(card_id)
        columns.append(column)
    return cards, columns


# ---- level generation -----------------------------------------------------------------------


def generate(seed: int | None = None, spec: LevelSpec = LevelSpec()) -> tuple[GameState, Deal]:
    rng = random.Random(seed)
    layout = spec.layout or rng.choice(("peaks", "columns", "carpet"))
    blockers: dict[int, Blocker] = {}
    if layout == "peaks":
        shape = _peaks(rng)
    elif layout == "columns":
        shape, _ = _columns(rng)
    elif layout == "carpet":
        shape, columns = _columns(rng, rng.randint(7, 10))
        split = rng.randint(2, len(columns) - 2)
        roll = 1000
        hidden = [i for col in columns[split:] for i in col]
        for i in hidden:
            covered, _ = shape[i]
            shape[i] = (covered | {roll}, False)  # under the roll, nothing shows
        blockers[roll] = Blocker(roll, "carpet", {i for col in columns[:split] for i in col})
    else:
        raise ValueError(f"unknown layout {layout}")

    # A portrait hides a few extra cards until the cards holding its pieces are gone.
    if rng.random() < spec.portrait_chance and len(shape) >= 6:
        portrait = 2000
        holders = set(rng.sample(range(len(shape)), rng.randint(2, 3)))
        for _ in range(rng.randint(2, 4)):
            shape.append(({portrait}, False))
        blockers[portrait] = Blocker(portrait, "portrait", holders)

    deck = list(DECK)
    rng.shuffle(deck)
    deal = Deal({}, [], {}, spec, rng, rest=deck)
    board: dict[int, Card] = {}
    for card_id, (covered, face_up) in enumerate(shape):
        card = Card(card_id, covered_by=set(covered), face_up=face_up)
        roll = rng.random()
        rates = (spec.bonus_rate, spec.wild_rate, spec.question_rate, spec.runner_rate)
        if roll < rates[0]:
            truth = Truth(Kind.BONUS, bonus=rng.choice(spec.bonus_sizes))
        elif roll < sum(rates[:2]):
            truth = Truth(Kind.WILD)
        elif roll < sum(rates[:3]):
            truth = Truth(Kind.QUESTION)
        elif roll < sum(rates):
            rank, suit = deal.next_card()
            truth = Truth(Kind.RUNNER, rank, suit, step=rng.choice((1, -1)))
        else:
            rank, suit = deal.next_card()
            truth = Truth(Kind.NORMAL, rank, suit)
        under_blocker = bool(card.covered_by & set(blockers))
        if truth.kind in (Kind.BONUS, Kind.WILD, Kind.QUESTION) and not under_blocker:
            card.face_up = True  # special cards show their face even under other cards
        if truth.kind is Kind.QUESTION:
            deal.questions[card_id] = _question_outcome(deal)
        deal.cards[card_id] = truth
        if card.face_up:
            DealOracle(deal).reveal(None, card)
        board[card_id] = card

    waste = deal.next_card()
    deal.stock = [deal.next_card() for _ in range(rng.randint(*spec.stock))]
    p = spec.prices
    state = GameState(
        board=board,
        blockers=blockers,
        waste=Waste(*waste),
        stock=[StockCard(deal=i) for i in range(len(deal.stock))],
        streak=Streak(rng.choice(spec.streak_targets), 0, rng.choice(spec.streak_rewards)),
        economy=Economy(coins=p.coins - p.entry, entry=p.entry, wild_price=p.wild, free_wilds=p.free_wilds, draw_offer=p.draw_offer),
        played=[waste],
    )
    reveal_uncovered(state, DealOracle(deal))  # "?" cards that start uncovered resolve at once
    return state, deal


def _question_outcome(deal: Deal) -> tuple:
    spec, rng = deal.spec, deal.rng
    kind = rng.choices(("bonus", "wild", "runner"), weights=spec.question_odds)[0]
    if kind == "bonus":
        return ("bonus", rng.choice(spec.bonus_sizes))
    if kind == "wild":
        return ("wild",)
    rank, suit = deal.next_card()
    return ("runner", rank, suit, rng.choice((1, -1)))


# ---- playing --------------------------------------------------------------------------------


@dataclass
class GameResult:
    won: bool
    coins_before: int
    coins_after: int
    spent: int
    moves: int
    draws: int
    removed: int
    board_size: int
    streaks_completed: int
    history: list[Move] = field(repr=False, default_factory=list)

    @property
    def net(self) -> int:
        """Coins gained or lost by entering and playing this level."""
        return self.coins_after - self.coins_before


def play(state: GameState, deal: Deal, policy: Policy, rules: Rules = Rules()) -> GameResult:
    oracle = DealOracle(deal)
    start = state.economy.coins + state.economy.entry
    size = len(state.board) + len(state.removed)
    history = []
    while not state.over:
        if state.moves >= rules.max_moves:
            state = apply(state, Move(MoveKind.GIVE_UP), oracle, rules)
            break
        move = policy(state, rules)
        history.append(move)
        state = apply(state, move, oracle, rules)
    return GameResult(
        won=state.won,
        coins_before=start,
        coins_after=state.economy.coins,
        spent=state.economy.spent,
        moves=state.moves,
        draws=state.draws,
        removed=len(state.removed),
        board_size=size,
        streaks_completed=state.streaks_completed,
        history=history,
    )


@dataclass
class Summary:
    games: int
    wins: int
    net: int  # total coins over all games
    spent: int
    mean_removed: float

    @property
    def win_rate(self) -> float:
        return self.wins / self.games if self.games else 0.0

    def __str__(self) -> str:
        return (
            f"{self.games} games: won {self.wins} ({self.win_rate:.1%}), "
            f"net {self.net:+,} coins ({self.net / max(self.games, 1):+,.0f} a game), "
            f"spent {self.spent:,}, cleared {self.mean_removed:.0%} of cards on average"
        )


def run_many(
    policy_for: Callable[[int], Policy],
    games: int,
    spec: LevelSpec = LevelSpec(),
    rules: Rules = Rules(),
    first_seed: int = 0,
) -> Summary:
    """Play `games` levels with seeds first_seed, first_seed + 1, ... and sum the results."""
    wins = net = spent = 0
    cleared = 0.0
    for seed in range(first_seed, first_seed + games):
        state, deal = generate(seed, spec)
        result = play(state, deal, policy_for(seed), rules)
        wins += result.won
        net += result.net
        spent += result.spent
        cleared += result.removed / result.board_size
    return Summary(games, wins, net, spent, cleared / max(games, 1))


# ---- baseline policies (the real solver is M5) ----------------------------------------------


def random_policy(rng: random.Random) -> Policy:
    """Any legal move except giving up, until only giving up is left."""

    def choose(state: GameState, rules: Rules) -> Move:
        moves = [m for m in legal_moves(state, rules) if m.kind is not MoveKind.GIVE_UP]
        moves = [m for m in moves if m.kind not in (MoveKind.BUY_WILD, MoveKind.BUY_DRAWS)] or moves
        return rng.choice(moves) if moves else Move(MoveKind.GIVE_UP)

    return choose


def greedy_policy(budget: int = 0) -> Policy:
    """Play the card that uncovers the most, else draw, else buy within `budget` coins per level."""

    def uncovers(state: GameState, card_id: int) -> int:
        return sum(1 for c in state.board.values() if c.covered_by == {card_id})

    def choose(state: GameState, rules: Rules) -> Move:
        moves = legal_moves(state, rules)
        plays = [m for m in moves if m.kind is MoveKind.PLAY]
        if plays:
            return max(plays, key=lambda m: (uncovers(state, m.card), -m.card))
        kinds = {m.kind for m in moves}
        if MoveKind.DRAW in kinds:
            return Move(MoveKind.DRAW)
        e = state.economy
        left = budget - e.spent
        if MoveKind.BUY_DRAWS in kinds and e.draw_offer[1] <= left:
            return Move(MoveKind.BUY_DRAWS)
        if MoveKind.BUY_WILD in kinds and (e.free_wilds or e.wild_price <= left):
            return Move(MoveKind.BUY_WILD)
        return Move(MoveKind.GIVE_UP)

    return choose
