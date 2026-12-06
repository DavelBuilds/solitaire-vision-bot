"""dsbot: helpers for Disney Solitaire on BlueStacks.

  dsbot devices     list BlueStacks instances, which are running, protected or the throwaway
  dsbot advise      suggest the next move for the level on screen (never taps)
  dsbot collect     tap the hourly COLLECT on home, and nothing else
  dsbot auto        play levels on the throwaway account (every tap through the guard)

`dsbot <command> --help` for each one's options. Settings: dsbot.toml (see dsbot.example.toml).
"""

import sys

COMMANDS = {
    "devices": "dsbot.devices",
    "advise": "dsbot.commands.advisor",
    "collect": "dsbot.commands.collector",
    "auto": "dsbot.commands.auto",
}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(line_buffering=True)  # show each line at once, even into a pipe or log
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    name, rest = argv[0], argv[1:]
    if name not in COMMANDS:
        print(f"unknown command {name!r}\n\n{__doc__.strip()}", file=sys.stderr)
        return 2
    import importlib

    return importlib.import_module(COMMANDS[name]).main(rest)


if __name__ == "__main__":
    sys.exit(main())
