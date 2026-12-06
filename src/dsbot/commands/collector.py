"""Collector mode (DESIGN.md 5.9): tap the hourly COLLECT on home, and nothing else.

  dsbot collect               on `device` from dsbot.toml, else the throwaway, else the first
                              unprotected BlueStacks instance that answers; 15 hours
  --device NAME               the instance: window title, instance name or serial
                              (`dsbot devices` lists them)
  --hours H                   how long to run (default 15)
  --main                      on a protected instance (`protect` in dsbot.toml; here the main
                              account). Only with your go-ahead for that run: the guard then
                              allows COLLECT on home there, and still refuses everything else
  --tap-continue              also tap through a TAP TO CONTINUE / rewards screen that stays up
                              10-20 s (its floor only). On --main it needs your go-ahead too
  --scene-back                also press back on the scene view (coin bar and stars, no buttons)
                              once it stays 10-20 s; never on any other screen. On --main it
                              needs your go-ahead too
  --close-popups              also close a pop-up or scene task list that stays up 10-20 s
                              (its X only, never back; not the stage popup). On --main it
                              needs your go-ahead too

Leave the game on its home screen. It looks about once a minute; when COLLECT shows it
waits 1-5 minutes, checks two fresh screenshots, and taps it through the guard. It never
presses back or navigates, and without --close-popups it does nothing while anything
covers home. Stop
it with Ctrl+C or by creating runs/STOP. Logs go to runs/collector/<timestamp>/.
"""

import argparse
import sys
from datetime import datetime

from dsbot import config, devices
from dsbot.collector import Collector
from dsbot.safety import Guard, Policy
from dsbot.vision.board import BoardReader
from dsbot.vision.hud import HudReader
from dsbot.vision.reader import CardReader
from dsbot.vision.screens import ScreenClassifier

ROOT = config.ROOT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dsbot collect", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--device", help="BlueStacks instance: window title, instance name or serial")
    parser.add_argument("--hours", type=float, default=15.0)
    parser.add_argument("--main", action="store_true", help="run on a protected instance (the main account)")
    parser.add_argument("--close-popups", action="store_true", help="close pop-ups that stay up (X only)")
    parser.add_argument("--tap-continue", action="store_true", help="tap through TAP TO CONTINUE / rewards screens")
    parser.add_argument("--scene-back", action="store_true", help="press back on the scene view (no buttons) to return home")
    args = parser.parse_args(argv)

    settings = config.load()
    candidates, error = devices.tap_candidates(args.device, settings, args.main)
    if error:
        print(error, file=sys.stderr)
        return 1
    device = devices.first_reachable(candidates, settings.adb)
    if device is None:
        print(f"no instance reachable on {candidates} (is BlueStacks running? see `dsbot devices`)", file=sys.stderr)
        return 1

    templates = ROOT / "templates"
    screens = ScreenClassifier.load(templates / "screens")
    huds = HudReader.load(templates)
    boards = BoardReader(CardReader.load(templates / "cards"), templates / "bonus")
    out = ROOT / "runs" / "collector" / f"{datetime.now():%Y%m%d-%H%M%S}"
    only = frozenset({"collect"} | ({"close"} if args.close_popups else set()) | ({"anywhere"} if args.tap_continue else set())
                     | ({"back"} if args.scene_back else set()))
    # The guard allows taps on the serials picked above only (a protected one only through
    # the main_* flags below).
    policy = Policy(serials=frozenset() if args.main else frozenset(candidates),
                    only=only, main_collect=args.main, main_close=args.main and args.close_popups,
                    main_continue=args.main and args.tap_continue, main_back=args.main and args.scene_back,
                    max_spend_level=0, max_spend_session=0)
    guard = Guard(device, screens, huds, boards, policy, log_dir=out)
    who = "a PROTECTED instance" if args.main else "this instance"
    if args.close_popups:
        who += ", closing pop-ups"
    if args.tap_continue:
        who += ", tapping to continue"
    if args.scene_back:
        who += ", back on the scene view"
    print(f"collector on {who} ({device.serial}) for {args.hours:g} h, log in {out.relative_to(ROOT)}", flush=True)
    Collector(device, screens, huds, guard, hours=args.hours, out=out, close_popups=args.close_popups,
              tap_continue=args.tap_continue, scene_back=args.scene_back).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
