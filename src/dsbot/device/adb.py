"""ADB access to the BlueStacks Android instance.

Runs BlueStacks' own Windows adb through WSL interop, so 127.0.0.1 is the
Windows host and no WSL-to-Windows networking is needed.
"""

import gzip
import os
import subprocess

import cv2
import numpy as np

DEFAULT_SERIAL = "127.0.0.1:5555"


_GUARD_TOKEN: object | None = None  # set by dsbot.safety on import
GAME_PACKAGE = "com.superplaystudios.disneysolitairedreams"


class AdbError(RuntimeError):
    pass


class AdbDevice:
    def __init__(self, serial: str | None = None, adb_path: str | None = None):
        self.serial = serial or os.environ.get("DSBOT_ADB_SERIAL", DEFAULT_SERIAL)
        if adb_path is None:
            from dsbot import config  # dsbot.toml's adb, or BlueStacks' own for this system
            adb_path = config.load().adb
        self.adb_path = adb_path

    def _run(self, *args: str, timeout: float = 15) -> bytes:
        try:
            result = subprocess.run(
                [self.adb_path, *args], capture_output=True, timeout=timeout
            )
        except subprocess.TimeoutExpired as e:
            raise AdbError(f"adb {' '.join(args)} timed out after {timeout}s") from e
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).decode(errors="replace").strip()
            raise AdbError(f"adb {' '.join(args)} failed: {detail}")
        return result.stdout

    def connect(self) -> None:
        output = self._run("connect", self.serial).decode(errors="replace").strip()
        # adb connect exits 0 even when the connection is refused.
        if "connected to" not in output:
            raise AdbError(
                f"could not connect to {self.serial}: {output}\n"
                "Is BlueStacks running with Settings > Advanced > "
                "Android Debug Bridge turned on?"
            )

    def screenshot(self) -> np.ndarray:
        """Return the Android screen as a BGR image, without BlueStacks' window.

        The raw frame gzipped on the device takes about 0.55 s through WSL, against
        about 1.0 s for a PNG (2026-11-11), so that is tried first.
        """
        try:
            return self._raw_screenshot()
        except (AdbError, OSError, ValueError):
            return self._png_screenshot()

    def _raw_screenshot(self) -> np.ndarray:
        raw = gzip.decompress(self._run("-s", self.serial, "exec-out", "screencap | gzip -1"))
        width, height, fmt = (int(v) for v in np.frombuffer(raw[:12], np.uint32))
        if fmt != 1 or not (0 < width <= 4096 and 0 < height <= 4096):  # 1 is RGBA_8888
            raise ValueError(f"unexpected raw screencap {width}x{height} format {fmt}")
        pixels = np.frombuffer(raw[len(raw) - width * height * 4 :], np.uint8).reshape(height, width, 4)
        return cv2.cvtColor(pixels, cv2.COLOR_RGBA2BGR)

    def _png_screenshot(self) -> np.ndarray:
        png = self._run("-s", self.serial, "exec-out", "screencap", "-p")
        image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise AdbError(f"screencap returned {len(png)} bytes that are not a PNG")
        return image

    def tap(self, x: int, y: int) -> None:
        """Refused: every tap goes through dsbot.safety.Guard (DESIGN.md 3b)."""
        raise AdbError("taps go through dsbot.safety.Guard, which checks Rules 1-8 first")

    def _guarded_tap(self, x: int, y: int, token: object) -> None:
        """Tap a point in Android screen pixels. Only the guard holds the token."""
        if _GUARD_TOKEN is None or token is not _GUARD_TOKEN:
            raise AdbError("taps go through dsbot.safety.Guard")
        self._run("-s", self.serial, "shell", "input", "tap", str(int(x)), str(int(y)))

    def _guarded_back(self, token: object) -> None:
        if _GUARD_TOKEN is None or token is not _GUARD_TOKEN:
            raise AdbError("back goes through dsbot.safety.Guard")
        self._run("-s", self.serial, "shell", "input", "keyevent", "KEYCODE_BACK")

    def game_in_front(self) -> bool | None:
        """Read only. False when the game has crashed (no process), or another window has the
        focus (Android's launcher, an "isn't responding" dialog); None when nothing has it
        (a moment between windows) or ADB fails; True when the game's activity has it."""
        try:
            if not self._run("-s", self.serial, "shell", "pidof", GAME_PACKAGE).strip():
                return False
            out = self._run("-s", self.serial, "shell", "dumpsys", "window", timeout=30).decode(errors="replace")
        except AdbError:
            return None
        focus = next((line.strip() for line in out.splitlines() if "mCurrentFocus=" in line), None)
        if focus is None or focus.endswith("=null"):
            return None
        return f"{GAME_PACKAGE}/" in focus

    def _guarded_restart(self, token: object) -> None:
        """Force-stop the game and launch it again. Only the guard holds the token."""
        if _GUARD_TOKEN is None or token is not _GUARD_TOKEN:
            raise AdbError("restarting the game goes through dsbot.safety.Guard")
        self._run("-s", self.serial, "shell", "am", "force-stop", GAME_PACKAGE)
        self._run("-s", self.serial, "shell", "monkey", "-p", GAME_PACKAGE, "-c", "android.intent.category.LAUNCHER", "1")
