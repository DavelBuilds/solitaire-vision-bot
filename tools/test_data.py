"""Pack the test data into one zip for a GitHub release (throwaway account only).

  python tools/test_data.py [OUT.zip]     default: dsbot-test-data.zip

The zip holds tests/frames/ as it is (built by tools/test_frames.py, throwaway only) and
dataset/ with every row, index entry and card crop from the main account left out
(tests/conftest.py MAIN_SOURCES; crop ids start with the recording's name). Unzip it at the
top of the project; without it the tests that need it are skipped.
"""

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from conftest import throwaway  # noqa: E402

DATASET = ROOT / "dataset"
FRAMES = ROOT / "tests" / "frames"


def keep(row: dict) -> bool:
    key = row.get("frame") or row.get("id") or row.get("run")
    return key is None or throwaway(key)


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "dsbot-test-data.zip")
    dropped = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:  # PNGs are compressed already
        for path in sorted(FRAMES.rglob("*")):
            if path.is_file():
                key = path.relative_to(FRAMES).as_posix()
                if not throwaway(key):
                    sys.exit(f"main-account frame in tests/frames: {key}")
                z.write(path, path.relative_to(ROOT).as_posix())
        for path in sorted(DATASET.glob("*.jsonl")):
            rows = [line for line in path.read_text().splitlines() if line.strip()]
            kept = [line for line in rows if keep(json.loads(line))]
            dropped += len(rows) - len(kept)
            z.writestr(path.relative_to(ROOT).as_posix(), "\n".join(kept) + "\n")
        index = json.loads((DATASET / "index.json").read_text())
        kept_index = [e for e in index if keep(e)]
        dropped += len(index) - len(kept_index)
        z.writestr("dataset/index.json", json.dumps(kept_index, indent=0))
        for path in sorted((DATASET / "crops").rglob("*")):
            if path.is_file():
                if throwaway(path.name):
                    z.write(path, path.relative_to(ROOT).as_posix())
                else:
                    dropped += 1
    print(f"wrote {out} ({out.stat().st_size / 1e6:.0f} MB); left out {dropped} main-account rows and crops")
    return 0


if __name__ == "__main__":
    sys.exit(main())
