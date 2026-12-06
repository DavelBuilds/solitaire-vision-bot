"""Auto mode (M5b) and the unattended orchestrator (M6): play the throwaway, every tap through the guard.

  dsbot auto                  play for an hour on the throwaway (`throwaway` in dsbot.toml)
  --minutes M                 stop between levels once M minutes have passed (default 60, unless
                              --levels is given); a level in play gets 20 more minutes to end
  --levels N                  stop after N levels have ended, won or given up
  --wins N                    stop sooner, once N levels are won
  --cap COINS                 coins it may spend per level on wilds and +N draws (default 0)
  --session-cap COINS         coins it may spend in the whole run (default: the same as --cap)
  --reserve COINS             coins that must be left after any buy (default 0)
  --finishing-wild-only       never buy +N draws; buy a wild only if it finishes the board,
                              otherwise give up and replay (for hard levels)

It never runs on the main account: the guard refuses every tap there. Stop it with
Ctrl+C, or by creating the file runs/STOP. Every tap, and every refused one, is
logged with its screenshot in runs/auto/<timestamp>/, with unknown screens in unknown/
and the run's totals and stop reason in summary.json.

What it does on each screen (src/dsbot/orchestrator/loop.py):
  home          COLLECT if it is ready; else the level button, or, when the balance cannot pay
                for the stage, wait there for COLLECT
  stage popup   PLAY at the base tier only: - first if a higher tier is chosen, + only for the
                Mega Mode tutorial (the guard refuses PLAY above the base); its close X
                when the balance cannot pay
  board         the solver's move once the board has settled, then the rest of its planned
                run (or the run after a wild) quickly (each card still checked by the guard);
                give up through END LEVEL and GIVE UP when the solver says so
  dialog        GIVE UP after its own END LEVEL tap; otherwise the dialog's green PLAY
                (NEW ITEM!, NEW CARD!), which only goes on with the level
  win           tap the empty floor
  YOUR REWARDS! tap the empty floor near "tap to collect"
  scene tasks   the first task the stars cover (the game waits for it), else the close X
  pop-up        its close X
  unknown       saved for review; wait, then back (twice at most), then stop
It also stops when nothing changes for 4 minutes, after 5 refused taps in a row, or when
one button on one screen is tapped 8 times in 10 minutes (a loop).
"""

import argparse
import sys
from datetime import datetime

from dsbot import config
from dsbot.advisor import Advisor
from dsbot.device import AdbDevice, AdbError
from dsbot.orchestrator import Orchestrator, RunConfig
from dsbot.safety import Guard, Policy, throwaway_serials
from dsbot.solver import GreedySolver, RolloutSolver, SolverConfig

ROOT = config.ROOT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dsbot auto", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--minutes", type=float)
    parser.add_argument("--levels", type=int)
    parser.add_argument("--wins", type=int, help="stop once this many levels are won")
    parser.add_argument("--cap", type=int, default=0)
    parser.add_argument("--session-cap", type=int)
    parser.add_argument("--entry", type=int, help="stage cost, until the stage popup is seen")
    parser.add_argument("--reserve", type=int, default=0, help="coins that must be left after any buy")
    parser.add_argument("--finishing-wild-only", action="store_true",
                        help="never buy +N draws; buy a wild only when it finishes the board, else give up and replay")
    parser.add_argument("--solver", choices=("greedy", "rollout"), default="greedy",
                        help="rollout: Solver V2 (M7), one move at a time chosen by playouts")
    parser.add_argument("--restarts", type=int, default=2,
                        help="times it may restart the game when home ignores the level button (throwaway only)")
    args = parser.parse_args(argv)
    minutes = args.minutes if args.minutes is not None else (None if args.levels or args.wins else 60.0)

    # Never DSBOT_ADB_SERIAL: Auto mode is for the throwaway only, found by instance name
    # since BlueStacks moves its port.
    if not throwaway_serials():
        print("Auto mode plays only on a throwaway account: set throwaway = \"<instance>\" in dsbot.toml "
              "(see `dsbot devices`).", file=sys.stderr)
        return 1
    device = None
    for serial in sorted(throwaway_serials()):
        candidate = AdbDevice(serial)
        try:
            candidate.connect()
            candidate.screenshot()
        except AdbError:
            continue
        device = candidate
        break
    if device is None:
        print(f"the throwaway instance is not reachable on {sorted(throwaway_serials())}", file=sys.stderr)
        return 1
    solver_config = SolverConfig(max_spend=args.cap, reserve=args.reserve or None,
                                 finishing_wild_only=args.finishing_wild_only)
    solver = RolloutSolver(solver_config) if args.solver == "rollout" else GreedySolver(solver_config)
    advisor = Advisor.load(ROOT, solver=solver, entry=args.entry)
    out = ROOT / "runs" / "auto" / f"{datetime.now():%Y%m%d-%H%M%S}"
    session_cap = args.session_cap if args.session_cap is not None else args.cap
    policy = Policy(reserve=args.reserve, max_spend_level=args.cap, max_spend_session=session_cap,
                    max_restarts=args.restarts)
    guard = Guard(device, advisor.screens, advisor.huds, advisor.boards, policy, log_dir=out)
    config = RunConfig(minutes=minutes, levels=args.levels, wins=args.wins, cap=args.cap,
                       session_cap=session_cap, reserve=args.reserve, max_restarts=args.restarts)
    limit = f"{minutes:g} minutes" if minutes is not None else f"{args.levels or args.wins} levels"
    print(f"auto mode on {device.serial} for {limit}, cap {args.cap:,} a level, log in {out.relative_to(ROOT)}", flush=True)
    Orchestrator(device, advisor, guard, solver, config, out=out).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
