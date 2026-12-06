"""Solver V2 (rollouts, M7)."""

from pathlib import Path

import cv2

from conftest import FRAMES
from dsbot.advisor import Advisor
from dsbot.game.rules import DRAW, MoveKind, Rules, apply, legal_moves
from dsbot.game.simulator import DealOracle, LevelSpec, generate, play
from dsbot.solver import RolloutConfig, RolloutSolver

ROOT = Path(__file__).resolve().parent.parent


def test_plays_whole_levels_with_legal_moves_only():
    for seed in range(5):
        state, deal = generate(seed, LevelSpec())
        solver = RolloutSolver(rollout=RolloutConfig(rollouts=6, seed=seed))
        oracle = DealOracle(deal)
        while not state.over and state.moves < 300:
            advice = solver.advise(state, Rules())
            assert advice.move in legal_moves(state, Rules())
            assert advice.line in ([], [advice.move])  # one move at a time (V1 stuck advice has none)
            if advice.move is DRAW:
                # by default it never draws while a play is open
                assert not any(m.kind is MoveKind.PLAY for m in legal_moves(state, Rules()))
            state = apply(state, advice.move, oracle)


def test_same_seed_same_choices():
    def history(seed):
        state, deal = generate(7, LevelSpec())
        return play(state, deal, RolloutSolver(rollout=RolloutConfig(rollouts=6, seed=seed))).history

    assert history(1) == history(1)


def test_does_not_read_the_hidden_deal():
    """Two deals with the same visible start get the same first move."""
    state, deal = generate(3, LevelSpec())
    first = RolloutSolver(rollout=RolloutConfig(rollouts=8, seed=0)).advise(state).move
    for card in deal.cards.values():  # change every hidden card; the solver never sees `deal`
        card.rank = (card.rank or 1) % 13 + 1
    assert RolloutSolver(rollout=RolloutConfig(rollouts=8, seed=0)).advise(state).move == first


def test_advisor_suggests_a_legal_move_on_a_recorded_board():
    folder = FRAMES / "auto" / "20261111-032433"
    image = cv2.imread(str(next(folder.glob("032729_823*.png"))))
    advisor = Advisor.load(ROOT, solver=RolloutSolver(), entry=2300, settle=False)
    _, suggestion = advisor.step(image)
    assert suggestion is not None
    assert suggestion.advice.move in legal_moves(suggestion.state, Rules())
