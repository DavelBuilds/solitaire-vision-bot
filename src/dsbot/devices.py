"""Finding a BlueStacks instance to use: `dsbot devices` and the --device option.

Instances are found by name in BlueStacks' own config, so a device can be given as its
window title ("BlueStacks App Player 1"), its instance name (Pie64_1) or a serial/port.
"""

from dataclasses import dataclass

from dsbot import config
from dsbot.device import AdbDevice, AdbError


@dataclass
class Row:
    instance: config.Instance
    protected: bool
    throwaway: bool
    reachable: str | None  # the serial that answered, if any


def reachable(serial: str, adb: str) -> AdbDevice | None:
    """A connected device on `serial` that returned a screenshot, or None."""
    device = AdbDevice(serial, adb)
    try:
        device.connect()
        device.screenshot()
    except AdbError:
        return None
    return device


def first_reachable(serials, adb: str) -> AdbDevice | None:
    for serial in serials:
        device = reachable(serial, adb)
        if device is not None:
            return device
    return None


def table(settings: config.Settings) -> list[Row]:
    protected = config.serials_of(settings.protect, settings.bluestacks_conf)
    throwaway = config.serials_of([settings.throwaway], settings.bluestacks_conf) if settings.throwaway else frozenset()
    rows = []
    for inst in config.instances(settings.bluestacks_conf):
        hit = first_reachable(sorted(inst.serials), settings.adb)
        rows.append(Row(inst, bool(inst.serials & protected), bool(inst.serials & throwaway) and not inst.serials & protected,
                        hit.serial if hit else None))
    return rows


def main(argv: list[str] | None = None) -> int:
    """dsbot devices: list BlueStacks instances, which are running, and what each may do."""
    import argparse

    parser = argparse.ArgumentParser(prog="dsbot devices", description=main.__doc__)
    parser.parse_args(argv)
    settings = config.load()
    print(f"settings: {settings.source or 'none (no dsbot.toml found; defaults used)'}")
    print(f"adb:      {settings.adb}")
    print(f"config:   {settings.bluestacks_conf}")
    if not settings.bluestacks_conf.is_file():
        print("BlueStacks' config was not found. Set bluestacks_conf in dsbot.toml (see dsbot.example.toml).")
        return 1
    rows = table(settings)
    if not rows:
        print("no BlueStacks instances found in that config")
        return 1
    print()
    for r in rows:
        tags = [t for t, on in (("protected", r.protected), ("throwaway", r.throwaway)) if on]
        state = f"running on {r.reachable}" if r.reachable else "not reachable"
        print(f"  {r.instance.display_name:28s} {r.instance.name:10s} {state:28s} {', '.join(tags)}")
    print()
    print('Pick one with --device "<name>" or device = "<name>" in dsbot.toml.')
    if not any(r.reachable for r in rows):
        print("None answered: start BlueStacks and turn on Settings > Advanced > Android Debug Bridge.")
    return 0


def watch_candidates(choice: str | None, settings: config.Settings) -> list[str]:
    """Serials to try for read-only watching (Advisor, recorder): the chosen device, else every
    instance, unprotected ones first. Nothing is tapped, so a protected instance may be watched."""
    choice = choice or settings.device
    if choice:
        return config.candidates(choice, settings.bluestacks_conf)
    protected = config.serials_of(settings.protect, settings.bluestacks_conf)
    every = config.candidates(None, settings.bluestacks_conf)
    return sorted(every, key=lambda s: s in protected) or ["127.0.0.1:5555"]


def tap_candidates(choice: str | None, settings: config.Settings, main: bool) -> tuple[list[str], str | None]:
    """Serials the Collector may use, or an error. A protected instance only with --main;
    with --main and no device, the protected instances. Otherwise the chosen device, else the
    throwaway, else every unprotected instance."""
    conf = settings.bluestacks_conf
    protected = config.serials_of(settings.protect, conf)
    choice = choice or (None if main else settings.device)
    if choice:
        serials = config.candidates(choice, conf)
        if not serials:
            return [], f"no BlueStacks instance called {choice!r} (see `dsbot devices`)"
        if any(s in protected for s in serials) and not main:
            return [], f"{choice} is protected (dsbot.toml): pass --main to use it for this run"
        if main and not all(s in protected for s in serials):
            return [], f"--main is for a protected instance, and {choice} is not one"
        return serials, None
    if main:
        return (sorted(protected), None) if protected else ([], "--main needs protect = [...] in dsbot.toml")
    if settings.throwaway:
        return sorted(config.serials_of([settings.throwaway], conf) - protected), None
    return [s for s in config.candidates(None, conf) if s not in protected], None
