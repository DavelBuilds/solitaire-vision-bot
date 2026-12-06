"""Where the tests' recorded frames live.

Only throwaway-account frames are used. They sit in tests/frames/ (or the folder in
DSBOT_TEST_FRAMES), laid out as under runs/, and are copied there from runs/ by
tools/test_frames.py, which refuses any frame from the main account.
"""

import os
from pathlib import Path

FRAMES = Path(os.environ.get("DSBOT_TEST_FRAMES") or Path(__file__).resolve().parent / "frames")

# Recordings from the main account: never used by the tests, never copied into tests/frames.
MAIN_SOURCES = ("20261109-", "advisor/", "screenshots/20261124-")


def throwaway(key: str) -> bool:
    """A frame key ("20261108-194331/000612", "auto/<run>/<file>", "screenshots/<name>") or a crop
    id ("20261108-185140_00000") from the throwaway account."""
    return not any(key.startswith(m) for m in MAIN_SOURCES)


# ---- without the test data ----------------------------------------------------------------
# The recorded frames (tests/frames/) and the labelled sets (dataset/) are a separate download
# (see README, "Tests"). Without them, the tests that read them are skipped, not failed.

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HAVE_FRAMES = FRAMES.is_dir() and any(FRAMES.iterdir())
HAVE_DATASET = (ROOT / "dataset" / "screens.jsonl").exists()
MISSING = [name for name, ok in (("tests/frames", HAVE_FRAMES), ("dataset", HAVE_DATASET)) if not ok]

# These read dataset/ while being collected.
collect_ignore = [] if HAVE_DATASET else ["test_screens.py"]


def pytest_report_header(config):
    if MISSING:
        return f"test data not found ({', '.join(MISSING)}): tests that need it are skipped"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if MISSING and report.failed and call.excinfo is not None:
        report.outcome = "skipped"
        report.longrepr = (str(item.path), item.location[1] or 0, f"Skipped: needs the test data ({', '.join(MISSING)})")
