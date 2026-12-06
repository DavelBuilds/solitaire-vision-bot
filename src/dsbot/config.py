"""Where BlueStacks is, which instance to use, and which instances are protected.

Settings come from the first `dsbot.toml` found: the path in DSBOT_CONFIG, the current
folder, the project folder, then ~/.config/dsbot/. Every key is optional:

    device = "BlueStacks App Player 1"   # instance to watch or collect on: display name,
                                         # instance name (Pie64_1) or serial (127.0.0.1:5565)
    protect = ["Pie64_1"]                # instances nothing may tap without an explicit flag
    throwaway = "Pie64"                  # the only instance Auto mode may play on
    adb = "C:/Program Files/BlueStacks_nxt/HD-Adb.exe"
    bluestacks_conf = "C:/ProgramData/BlueStacks_nxt/bluestacks.conf"

BlueStacks moves an instance's ADB port between restarts, so instances are found by
name in BlueStacks' own config, never by a fixed port.
"""

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _is_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def _default_paths() -> tuple[str, Path]:
    """BlueStacks 5's adb and config, from Windows itself or from WSL."""
    if sys.platform == "win32":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_data = os.environ.get("ProgramData", r"C:\ProgramData")
        return (str(Path(program_files) / "BlueStacks_nxt" / "HD-Adb.exe"),
                Path(program_data) / "BlueStacks_nxt" / "bluestacks.conf")
    if _is_wsl():
        return ("/mnt/c/Program Files/BlueStacks_nxt/HD-Adb.exe",
                Path("/mnt/c/ProgramData/BlueStacks_nxt/bluestacks.conf"))
    return ("adb", Path.home() / "bluestacks.conf")  # elsewhere: adb on PATH, set the config path


@dataclass(frozen=True)
class Settings:
    adb: str
    bluestacks_conf: Path
    device: str | None = None
    protect: tuple[str, ...] = ()
    throwaway: str | None = None
    source: Path | None = None  # the dsbot.toml read, if any


def config_path() -> Path | None:
    candidates = []
    if os.environ.get("DSBOT_CONFIG"):
        candidates.append(Path(os.environ["DSBOT_CONFIG"]))
    candidates += [Path.cwd() / "dsbot.toml", ROOT / "dsbot.toml", Path.home() / ".config" / "dsbot" / "dsbot.toml"]
    return next((p for p in candidates if p.is_file()), None)


def load(path: Path | None = None) -> Settings:
    path = path or config_path()
    data = tomllib.loads(path.read_text()) if path else {}
    adb, conf = _default_paths()
    protect = data.get("protect", [])
    if isinstance(protect, str):
        protect = [protect]
    return Settings(
        adb=os.environ.get("DSBOT_ADB_PATH") or data.get("adb") or adb,
        bluestacks_conf=Path(os.environ.get("DSBOT_BLUESTACKS_CONF") or data.get("bluestacks_conf") or conf),
        device=os.environ.get("DSBOT_DEVICE") or data.get("device"),
        protect=tuple(protect),
        throwaway=data.get("throwaway"),
        source=path,
    )


@dataclass
class Instance:
    name: str  # BlueStacks' internal name, e.g. Pie64_1
    display_name: str  # what its window is called, e.g. BlueStacks App Player 1
    serials: set[str] = field(default_factory=set)

    def matches(self, choice: str) -> bool:
        c = choice.strip().lower()
        return c in (self.name.lower(), self.display_name.lower()) or _serial(choice) in self.serials


def _serial(choice: str) -> str:
    choice = choice.strip()
    return f"127.0.0.1:{choice}" if choice.isdigit() else choice


def instances(conf: Path) -> list[Instance]:
    """Each BlueStacks instance with its display name and ADB serials (set and current)."""
    found: dict[str, Instance] = {}
    try:
        lines = conf.read_text(errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        key, _, value = line.partition("=")
        parts = key.split(".")
        if len(parts) < 4 or parts[0] != "bst" or parts[1] != "instance":
            continue
        value = value.strip().strip('"')
        item = found.setdefault(parts[2], Instance(parts[2], parts[2]))
        if parts[-1] == "adb_port" and value.isdigit():
            item.serials.add(f"127.0.0.1:{value}")
        elif len(parts) == 4 and parts[3] == "display_name" and value:
            item.display_name = value
    return sorted(found.values(), key=lambda i: i.name)


def serials_of(names: tuple[str, ...] | list[str], conf: Path) -> frozenset[str]:
    """The serials of the named instances; a name that is itself a serial or port counts as one."""
    known = instances(conf)
    out: set[str] = set()
    for name in names:
        hits = [i for i in known if i.matches(name)]
        for i in hits:
            out |= i.serials
        if not hits and (":" in name or name.strip().isdigit()):
            out.add(_serial(name))
    return frozenset(out)


def candidates(choice: str | None, conf: Path) -> list[str]:
    """Serials to try for a device choice, in order. No choice: every instance BlueStacks knows."""
    known = instances(conf)
    if choice is None:
        return [s for i in known for s in sorted(i.serials)]
    hits = [i for i in known if i.matches(choice)]
    if hits:
        return [s for i in hits for s in sorted(i.serials)]
    return [_serial(choice)] if (":" in choice or choice.strip().isdigit()) else []
