"""Advisor mode (DESIGN.md 5.8): read the screen, suggest a move, never tap.

Feed frames to Advisor.step() one at a time. It waits for two board frames that
read the same (Rule: read a settled frame), turns the read into a GameState,
and asks the solver. Between levels it notes the stage cost from the stage
popup, so the solver knows what a win pays back. Within a level it remembers
every card it has seen, which sharpens the draw odds.
"""

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from dsbot.game.bridge import DEAD, Reading, to_state
from dsbot.game.cards import rank_name, rank_value, shift
from dsbot.game.rules import Move, MoveKind, Rules
from dsbot.game.state import GameState, Kind
from dsbot.solver import Advice, GreedySolver
from dsbot.vision.board import Board, BoardReader
from dsbot.vision.hud import BoardHud, HudReader
from dsbot.vision.reader import CardReader
from dsbot.vision.screens import Screen, ScreenClassifier

TRACK_SLACK = 6  # px a runner's centre moves between frames: at most 0.6 in all recordings; a new card under a played one sits 18+ px off
MAX_RUNNER_JUMP = 3  # ranks a runner can move between two settled frames (several quick moves)
DEAD_NEAR = 30  # px from a dead spot (see Advisor.dead) within which a card is taken as covered
SUIT_SYMBOLS = {"c": "♣", "d": "♦", "h": "♥", "s": "♠"}
# Rough centres of the HUD buttons at 1600x900, for drawing only (taps are not made here).
BUTTON_AT = {
    MoveKind.DRAW: (745, 780),  # the front card; the pile grows to the left
    MoveKind.BUY_DRAWS: (750, 760),
    MoveKind.BUY_WILD: (1505, 720),
    MoveKind.GIVE_UP: (478, 820),
}


@dataclass
class Suggestion:
    text: str  # one line, e.g. "play 8♥, then 7♣, 6♦"
    advice: Advice
    state: GameState
    board: Board
    hud: BoardHud
    issues: list[str] = field(default_factory=list)

    def target(self, move: Move | None = None) -> tuple[int, int] | None:
        """Where the move would be tapped, in screen pixels."""
        move = move or self.advice.move
        if move is None:
            return None
        if move.kind is MoveKind.PLAY:
            x, y = self.board.objects[move.card].center
            return int(x), int(y)
        return BUTTON_AT.get(move.kind)


def card_name(state: GameState, card_id: int, moves_before: int = 0) -> str:
    """How the card will look when played, `moves_before` moves from now (a runner shifts once per move)."""
    card = state.board[card_id]
    if card.kind is Kind.WILD:
        return "the wild"
    if card.kind is Kind.BONUS:
        return f"the +{card.bonus or '?'} card"
    if card.kind is Kind.QUESTION:
        return "the ? card"
    if card.rank is None:
        return f"card {card_id}"
    if card.kind is Kind.RUNNER:
        rank = shift(card.rank, card.runner_step * moves_before)
        arrow = "up" if card.runner_step > 0 else "down"
        return f"{rank_name(rank)}{SUIT_SYMBOLS.get(card.suit, '')} (runner {arrow})"
    return f"{rank_name(card.rank)}{SUIT_SYMBOLS.get(card.suit, '')}"


def describe(advice: Advice, state: GameState) -> str:
    move = advice.move
    if move.kind is MoveKind.PLAY:
        names, frees_question = [], False
        for n, m in enumerate(advice.line):
            if m.card not in state.board:
                continue
            if state.board[m.card].kind is Kind.QUESTION:
                # What a "?" turns into is unknown until it is uncovered, so the plan stops here.
                frees_question = True
                break
            names.append(card_name(state, m.card, n))
        if not names:
            return "play the ? card"
        # Runs of the same bonus card read "the +1 card x8" rather than eight times over.
        grouped: list[list] = []
        for name in names:
            if grouped and grouped[-1][0] == name and name.startswith("the +"):
                grouped[-1][1] += 1
            else:
                grouped.append([name, 1])
        names = [name if count == 1 else f"{name} x{count}" for name, count in grouped]
        text = f"play {names[0]}"
        if len(names) > 1:
            text += ", then " + ", ".join(names[1:])
        if frees_question:
            text += ", which frees a ? card"
        return text
    labels = {
        MoveKind.DRAW: "draw",
        MoveKind.BUY_WILD: "use the wild button",
        MoveKind.BUY_DRAWS: "tap the +N draws" if state.economy.draw_offer and state.economy.draw_offer[1] == 0 else "buy the +N draws",
        MoveKind.GIVE_UP: "END LEVEL, then GIVE UP",
    }
    text = f"{labels[move.kind]} ({advice.reason})"
    if advice.odds is not None:
        text += f", {advice.odds:.0%} chance a draw helps"
    return text


def _signature(board: Board, hud: BoardHud) -> tuple:
    rows = [
        (o.kind, o.read.rank if o.read else None, o.read.suit if o.read else None, o.bonus,
         round(o.center[0] / 15), round(o.center[1] / 15))
        for o in board.objects
        if o.kind != "piece"  # table glare makes pieces flicker (13)
    ]
    objects = tuple(sorted(rows, key=repr))
    waste = (board.waste.rank, board.waste.suit) if board.waste else None
    streak = (hud.streak.dots, hud.streak.filled) if hud.streak else None
    return objects, waste, board.waste_is_wild, board.stock_count, hud.coins, streak, hud.draw_offer.present


@dataclass
class _Tracked:
    x: float
    y: float
    rank: int
    suit: str
    step: int  # +1 or -1 once known to be a runner, 0 otherwise
    proven: bool = False  # the step comes from the rank changing, not from the chevrons
    still: bool = False  # the rank stayed put across a move, so it is not a runner


class RunnerTracker:
    """Decides which cards are runners from how their ranks change between settled frames.

    A runner keeps its place and suit, and its rank moves one step after every play
    or draw. So a card whose rank moved by 1-3 at the same spot is a runner going
    that way, and one whose rank stayed put while the waste changed is not, whatever
    its chevrons seemed to show. The chevrons (`runner_step` from the board reader)
    are only used until the rank has had a chance to move. A different card at the
    same spot (another suit, or a rank too far away) starts afresh, so the card
    under a played runner does not inherit it.
    """

    def __init__(self):
        self.cards: list[_Tracked] = []
        self.waste: tuple | None = None

    def clear(self) -> None:
        self.cards, self.waste = [], None

    def update(self, board: Board) -> None:
        waste = (board.waste.rank, board.waste.suit) if board.waste else ("wild" if board.waste_is_wild else None)
        moved = self.waste is not None and waste is not None and waste != self.waste and waste != "wild"
        self.waste = waste
        kept: list[_Tracked] = []
        for obj in board.objects:
            if obj.kind != "card" or obj.read is None or obj.read.rank is None or obj.read.suit is None:
                continue
            x, y = obj.center
            rank = rank_value(obj.read.rank)
            old = next(
                (t for t in self.cards if t.suit == obj.read.suit and abs(t.x - x) <= TRACK_SLACK and abs(t.y - y) <= TRACK_SLACK),
                None,
            )
            if old is not None and moved and waste[0] is not None and (rank_value(waste[0]), waste[1]) == (old.rank, old.suit):
                old = None  # that card was just played; this one lay under it (live 00:22: J♦ then 9♦)
            change = None if old is None else (rank - old.rank) % 13
            if old is not None and change == 0:
                entry = old
                if moved:
                    entry.still, entry.step, entry.proven = True, 0, True
                elif not entry.proven and not entry.still:
                    entry.step = obj.runner_step or entry.step
            elif old is not None and change <= MAX_RUNNER_JUMP:
                entry = _Tracked(x, y, rank, obj.read.suit, 1, proven=True)
            elif old is not None and change >= 13 - MAX_RUNNER_JUMP:
                entry = _Tracked(x, y, rank, obj.read.suit, -1, proven=True)
            else:
                entry = _Tracked(x, y, rank, obj.read.suit, obj.runner_step)
            entry.x, entry.y, entry.rank = x, y, rank
            obj.runner_step = 0 if entry.still else entry.step
            kept.append(entry)
        self.cards = kept


class Advisor:
    def __init__(
        self,
        screens: ScreenClassifier,
        boards: BoardReader,
        huds: HudReader,
        solver: GreedySolver | None = None,
        rules: Rules = Rules(),
        entry: int | None = None,
        settle: bool = True,
    ):
        self.screens, self.boards, self.huds = screens, boards, huds
        self.solver = solver or GreedySolver()
        self.rules = rules
        self.entry = entry  # stage cost; None until a stage popup is read
        self.settle = settle  # wait for two board frames that read the same (off for recorded frames)
        self.seen: set[tuple[int, str]] = set()
        self.runners = RunnerTracker()
        self._last: tuple | None = None
        # Spots where a tap played nothing this level (set by Auto mode): cards there are
        # taken as covered, whatever the reader says. Cleared when the level ends.
        self.dead: list[tuple[float, float]] = []
        self.last_suggestion: Suggestion | None = None

    @classmethod
    def load(cls, root: Path, **kwargs) -> "Advisor":
        templates = root / "templates"
        return cls(
            ScreenClassifier.load(templates / "screens"),
            BoardReader(CardReader.load(templates / "cards"), templates / "bonus"),
            HudReader.load(templates),
            **kwargs,
        )

    def step(self, image: np.ndarray) -> tuple[Screen, Suggestion | None]:
        """Classify one frame; return a suggestion once a board frame has settled."""
        screen = self.screens.classify(image).screen
        if screen is not Screen.BOARD:
            self._last = None
            if screen is Screen.STAGE_SELECT:
                cost = self.huds.read_stage(image).cost
                if cost:
                    self.entry = cost
            if screen in (Screen.HOME, Screen.STAGE_SELECT, Screen.WIN):
                self.seen.clear()  # a new level starts from a new deck
                self.runners.clear()
                self.dead.clear()
            return screen, None

        board, hud = self.boards.read(image), self.huds.read(image)
        signature = _signature(board, hud)
        settled = signature == self._last or not self.settle
        self._last = signature
        if not settled:
            return screen, None

        self.runners.update(board)
        reading: Reading = to_state(board, hud, self.entry or 0, self.seen)
        if reading.state is None:
            return screen, None
        state = reading.state
        for card in state.board.values():
            x, y = board.objects[card.id].center
            if any(abs(x - dx) <= DEAD_NEAR and abs(y - dy) <= DEAD_NEAR for dx, dy in self.dead):
                card.covered_by.add(DEAD)
        self.seen |= state.seen_cards()
        issues = list(reading.issues)
        if self.entry is None:
            issues.append("stage cost not seen: a win is valued at 0, so nothing will be bought")
        if not state.board:
            # Just won, or every card left is under a portrait or the carpet: never give up here.
            advice = Advice(None, "no cards visible: wait for the next frame")
            suggestion = Suggestion("no cards visible: wait", advice, state, board, hud, issues)
            self.last_suggestion = suggestion
            return screen, suggestion
        advice = self.solver.advise(state, self.rules)
        suggestion = Suggestion(describe(advice, state), advice, state, board, hud, issues)
        self.last_suggestion = suggestion
        return screen, suggestion


def annotate(image: np.ndarray, suggestion: Suggestion) -> np.ndarray:
    """The frame with the suggested line drawn on it: 1 is the move to make now."""
    out = image.copy()
    moves = suggestion.advice.line or [m for m in [suggestion.advice.move] if m is not None]
    for n, move in enumerate(moves, 1):
        at = suggestion.target(move)
        if at is None:
            continue
        colour = (0, 220, 0) if n == 1 else (0, 200, 255)
        cv2.circle(out, at, 34 if n == 1 else 26, colour, 4)
        cv2.putText(out, str(n), (at[0] - 10, at[1] + 10), cv2.FONT_HERSHEY_SIMPLEX, 1.0, colour, 3)
    cv2.rectangle(out, (0, 0), (out.shape[1], 34), (0, 0, 0), cv2.FILLED)
    cv2.putText(out, _ascii(suggestion.text), (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    return out


def _ascii(text: str) -> str:
    """OpenCV fonts have no suit symbols: write 8h instead of 8♥."""
    for symbol, letter in SUIT_SYMBOLS.items():
        text = text.replace(letter, symbol)
    return text


__all__ = ["Advisor", "Suggestion", "annotate", "card_name", "describe"]
