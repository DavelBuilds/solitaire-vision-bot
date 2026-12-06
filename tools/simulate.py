"""Play simulated levels and report win rate and coins.

  simulate.py [--games N] [--policy solver|greedy|random] [--budget COINS] [--prices early|late] [--layout L]
  simulate.py --rules     also replay the same levels with each unconfirmed rule flipped

`solver` is Solver V1 (dsbot.solver, M5); `rollout` is V2 (M7); `greedy` and `random` are the M4 baselines.
"""

import argparse
import dataclasses
import random
import sys
import time

from dsbot.game.rules import Rules
from dsbot.game.simulator import EARLY, LATE, LevelSpec, greedy_policy, random_policy, run_many
from dsbot.solver import GreedySolver, RolloutConfig, RolloutSolver, SolverConfig

UNCONFIRMED = {
    "bonus_counts_for_streak": False,
    "bought_wild_moves_runners": True,
    "reward_to_top": False,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--games", type=int, default=1000)
    parser.add_argument("--policy", choices=("solver", "rollout", "greedy", "random"), default="solver")
    parser.add_argument("--budget", type=int, default=0, help="coins the greedy baseline may spend per level (a hard cap for the solver)")
    parser.add_argument("--prices", choices=("early", "late"), default="late")
    parser.add_argument("--layout", choices=("peaks", "columns", "carpet"))
    parser.add_argument("--seed", type=int, default=0, help="first level seed")
    parser.add_argument("--rollouts", type=int, default=24, help="sampled worlds per decision (rollout policy)")
    parser.add_argument("--clear-weight", type=float, default=0.3, help="rollout policy: score of a lost level per share of cards cleared")
    parser.add_argument("--hold", action="store_true", help="rollout policy: also try drawing while a play is open")
    parser.add_argument("--rules", action="store_true", help="also flip each unconfirmed rule")
    args = parser.parse_args()

    spec = LevelSpec(layout=args.layout, prices=EARLY if args.prices == "early" else LATE)
    if args.policy == "solver":
        config = SolverConfig(max_spend=args.budget or None)
        policy_for = lambda seed: GreedySolver(config)  # noqa: E731
    elif args.policy == "rollout":
        config = SolverConfig(max_spend=args.budget or None)
        policy_for = lambda seed: RolloutSolver(config, RolloutConfig(rollouts=args.rollouts, seed=seed, draw_while_plays=args.hold, clear_weight=args.clear_weight))  # noqa: E731
    elif args.policy == "greedy":
        policy_for = lambda seed: greedy_policy(args.budget)  # noqa: E731
    else:
        policy_for = lambda seed: random_policy(random.Random(seed))  # noqa: E731

    started = time.time()
    print("as assumed:", run_many(policy_for, args.games, spec, Rules(), args.seed))
    if args.rules:
        for name, value in UNCONFIRMED.items():
            rules = dataclasses.replace(Rules(), **{name: value})
            print(f"{name}={value}:", run_many(policy_for, args.games, spec, rules, args.seed))
    print(f"{time.time() - started:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
