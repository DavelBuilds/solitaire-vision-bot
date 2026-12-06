"""The Advisor's live capture (dsbot.commands.advisor.frames_live)."""

import time

import numpy as np

from dsbot.commands.advisor import frames_live
from dsbot.device import AdbError


class Fake:
    def __init__(self, fail_after=None, broken=False):
        self.n, self.fail_after, self.broken = 0, fail_after, broken

    def screenshot(self):
        time.sleep(0.01)
        self.n += 1
        if self.broken:
            raise ValueError("not an image")
        if self.fail_after is not None and self.n > self.fail_after:
            raise AdbError("gone")
        return np.full((2, 2, 3), self.n, np.uint8)


def test_frames_come_newest_and_in_order():
    seen = []
    for _, image in frames_live(Fake(), 0.0):
        seen.append(int(image[0, 0, 0]))
        if len(seen) == 5:
            break
    assert seen == sorted(seen) and len(set(seen)) == 5


def test_five_errors_in_a_row_end_it(capsys):
    frames = [image for _, image in frames_live(Fake(fail_after=1), 0.0)]
    assert len(frames) <= 1
    assert "error (5/5)" in capsys.readouterr().err


def test_any_other_error_ends_it_too(capsys):
    # It once left the Advisor waiting forever: the capture thread died on a non-adb error.
    assert list(frames_live(Fake(broken=True), 0.0)) == []
    assert "not an image" in capsys.readouterr().err
