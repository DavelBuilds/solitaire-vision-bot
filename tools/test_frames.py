"""Build tests/frames/: the recorded frames the tests read, throwaway account only.

  python tools/test_frames.py           run the tests against runs/, note every frame they read,
                                        and copy those frames into tests/frames/ (same paths,
                                        PNG at full compression: the same pixels, ~70% the size)
  --check                               only list what would be copied, and any main-account frame

It stops without copying anything if a test reads a frame from the main account
(tests/conftest.py MAIN_SOURCES). Card crops in dataset/ are read in place, not copied;
tests/test_card_reader.py uses only the throwaway's.
"""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
OUT = ROOT / "tests" / "frames"
sys.path.insert(0, str(ROOT / "tests"))
from conftest import throwaway  # noqa: E402

TRACER = '''
import os, sys, cv2
_log = open(os.environ["DSBOT_FRAME_LOG"], "a")
_imread = cv2.imread
def imread(path, *a, **k):
    _log.write(str(path) + "\\n"); _log.flush()
    return _imread(path, *a, **k)
cv2.imread = imread
'''


def frames_read() -> set[Path]:
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "dsbot_frame_tracer.py").write_text(TRACER)
        log = Path(tmp) / "read.txt"
        env = {**os.environ, "DSBOT_TEST_FRAMES": str(RUNS), "DSBOT_FRAME_LOG": str(log),
               "PYTHONPATH": os.pathsep.join([tmp, os.environ.get("PYTHONPATH", "")])}
        result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "dsbot_frame_tracer", str(ROOT / "tests")],
                                cwd=ROOT, env=env)
        if result.returncode != 0:
            sys.exit("the tests failed against runs/: fix them first")
        paths = {Path(line) for line in log.read_text().splitlines()} if log.exists() else set()
    return {p.resolve() for p in paths if p.resolve().is_relative_to(RUNS.resolve())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    paths = sorted(frames_read())
    keys = [p.relative_to(RUNS.resolve()).as_posix() for p in paths]
    main_frames = [k for k in keys if not throwaway(k)]
    print(f"{len(keys)} frames read, {len(main_frames)} from the main account")
    for k in main_frames:
        print(f"  main account: {k}")
    if main_frames:
        print("not copying: change those tests to throwaway frames first", file=sys.stderr)
        return 1
    if args.check:
        return 0
    size = 0
    for path, key in zip(paths, keys):
        target = OUT / key
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            cv2.imwrite(str(target), cv2.imread(str(path)), [cv2.IMWRITE_PNG_COMPRESSION, 9])
        size += target.stat().st_size
    kept = set(keys)
    for old in OUT.rglob("*.png"):  # frames no test reads any more
        if old.relative_to(OUT).as_posix() not in kept:
            old.unlink()
    (OUT / "MANIFEST.txt").write_text("\n".join(keys) + "\n")
    print(f"tests/frames: {len(keys)} frames, {size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
