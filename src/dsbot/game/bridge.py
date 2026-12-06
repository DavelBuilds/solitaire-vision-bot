"""Turn what the vision readers see (Board, BoardHud) into a GameState (DESIGN.md 13, M5).

Board object indices become card ids, so a move on card n refers to
board.objects[n] and its centre is where to tap.

What the readers cannot see is left out or marked, never guessed:
- A face-up card whose rank did not read keeps rank None, which makes it
  unplayable. It is listed in `issues`. A card whose suit alone did not read
  still plays (only the rank matters), but is left out of the seen cards.
- Cards under a portrait or the red carpet are not drawn at all, so they are
  missing from the state. One partly under a portrait is covered by UNDER_PORTRAIT. The solver replans on every frame, so they join the
  state once they show.
- The draw pile count is the number of visible edges (at most 16).
- A price that did not read is None, which the rules treat as "cannot buy".
"""

from dataclasses import dataclass, field

from dsbot.game.cards import rank_value

UNDER_PORTRAIT = -1  # cover id for a card partly under a portrait (live 02:22: a "?" below a puzzle frame)
UNDER_PIECE = -2  # cover id for a bonus or "?" card under a piece tile (live 2026-11-12: a +3 under two)
DEAD = -3  # cover id for a card at a spot where tapping did nothing this level (the advisor's `dead`)
from dsbot.game.state import Card, Economy, GameState, Kind, StockCard, Streak, Waste
from dsbot.vision.board import Board
from dsbot.vision.hud import BoardHud

MAX_VISIBLE_STOCK = 16
PLAYABLE_KINDS = ("card", "back", "bonus", "question", "wild")


@dataclass
class Reading:
    state: GameState | None  # None when the frame cannot be used (no waste read)
    issues: list[str] = field(default_factory=list)
    stock_capped: bool = False  # the pile shows all 16 edges, so it may hold more


def to_state(
    board: Board,
    hud: BoardHud,
    entry: int = 0,
    seen: set[tuple[int, str]] | None = None,
) -> Reading:
    """Build a GameState from one settled board frame.

    `entry` is the stage cost already paid (read from the stage popup); it only
    affects how much a win is worth. `seen` is every card noticed earlier in this
    level, which sharpens the solver's draw odds.
    """
    issues: list[str] = []
    cards: dict[int, Card] = {}
    for n, obj in enumerate(board.objects):
        if obj.kind not in PLAYABLE_KINDS:
            continue
        covers = {m for m in obj.covered_by if board.objects[m].kind in PLAYABLE_KINDS}
        if any(board.objects[m].kind == "portrait" for m in obj.covered_by):
            covers.add(UNDER_PORTRAIT)  # never lifted: the portrait goes only when it completes
        if any(board.objects[m].kind == "piece" for m in obj.covered_by):
            covers.add(UNDER_PIECE)  # the next frame shows the tile gone, and the state is rebuilt
        card = Card(n, covered_by=covers, face_up=obj.kind != "back")
        if obj.kind == "card":
            if obj.read is not None and obj.read.rank is not None:
                # Only the rank decides what plays, so a card whose suit did not read still plays.
                card.rank, card.suit = rank_value(obj.read.rank), obj.read.suit
                if obj.read.suit is None:
                    issues.append(f"card {n} at {_at(obj)}: suit unreadable")
            else:
                issues.append(f"card {n} at {_at(obj)} unreadable")
            if obj.runner_step:
                card.kind, card.runner_step = Kind.RUNNER, obj.runner_step
        elif obj.kind == "bonus":
            card.kind = Kind.BONUS
            if obj.bonus is None and not covers:
                issues.append(f"bonus {n} at {_at(obj)}: N not read")
            card.bonus = obj.bonus or 0
        elif obj.kind == "question":
            card.kind = Kind.QUESTION
        elif obj.kind == "wild":
            card.kind = Kind.WILD
        cards[n] = card

    if board.waste_is_wild:
        waste = Waste(None)
    elif board.waste is not None and board.waste.rank is not None:
        waste = Waste(rank_value(board.waste.rank), board.waste.suit)
    else:
        return Reading(None, issues + ["waste card unreadable"])

    wilds = set(board.stock_wild_depths)
    stock_count = board.stock_count
    if hud.draw_offer.present or hud.end_level:
        # Both show only once the pile is empty, and the blue +N card sits where the pile
        # was, so the pile reader counts it as 10 cards (live 01:14: "draw from the pile"
        # with no pile, just before +5 draws were bought for 16,000).
        stock_count = 0
    stock = [StockCard(wild=i in wilds) for i in range(stock_count)]

    if hud.streak is not None:
        streak = Streak(hud.streak.dots, hud.streak.filled, hud.streak.reward)
    else:
        streak = Streak(5, 0, None)
        issues.append("streak unreadable")

    if hud.coins is None:
        issues.append("coins unreadable: nothing will be bought")
    offer = None
    if hud.draw_offer.present and hud.draw_count:
        if hud.draw_offer.free:
            offer = (hud.draw_count, 0)  # a red badge on the +N card: free bundles, no price shown
        elif hud.draw_offer.price is not None:
            offer = (hud.draw_count, hud.draw_offer.price)
    economy = Economy(
        coins=hud.coins if hud.coins is not None else 0,
        entry=entry,
        wild_price=hud.wild.price if hud.wild.present else None,
        free_wilds=(hud.wild.free or 0) if hud.wild.present else 0,
        draw_offer=offer,
    )

    played = sorted(seen or ())
    if waste.rank is not None and waste.suit and (waste.rank, waste.suit) not in (seen or ()):
        played.append((waste.rank, waste.suit))
    pieces = [frozenset(n for n in t.covered_by if n in cards) for t in board.tiles]
    hidden = board.carpet_rolled or any(o.kind == "portrait" for o in board.objects)
    state = GameState(cards, {}, waste, stock, streak, economy, played=played, pieces=[p for p in pieces if p],
                      hidden=hidden)
    return Reading(state, issues, stock_capped=stock_count >= MAX_VISIBLE_STOCK)


def _at(obj) -> str:
    x, y = obj.center
    return f"({x:.0f}, {y:.0f})"
