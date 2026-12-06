"""Build HUD digit templates from hand-read numbers and measure the reader.

  digit_templates.py build   write templates/digits/ from dataset/hud_numbers.jsonl
  digit_templates.py eval    read each recording with templates from the others

Each line of hud_numbers.jsonl is {"frame": "run/000123", "field": ..., "value": ...}.
A label is only used when the number of glyphs found matches its digits.
"value": null means no number is showing and the reader must return None.
"""

import json
import sys
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from dsbot.vision.digits import DigitReader, build_templates, glyph_boxes, normalise
from dsbot.vision.hud import NUMBER_FIELDS, number_mask

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "dataset" / "hud_numbers.jsonl"
OUTPUT = ROOT / "templates" / "digits"


def load() -> list[dict]:
    items = []
    for line in LABELS.read_text().splitlines():
        entry = json.loads(line)
        run, number = entry["frame"].split("/")
        image = cv2.imread(str(next((ROOT / "runs" / run).glob(f"{number}_*.png"))))
        mask = number_mask(image, entry["field"])
        height = NUMBER_FIELDS[entry["field"]].max_height
        items.append({**entry, "run": run, "mask": mask, "height": height, "boxes": glyph_boxes(mask, height)})
    return items


def glyphs_of(items: list[dict]) -> tuple[list[np.ndarray], list[str]]:
    glyphs, digits = [], []
    for item in items:
        if item["value"] is None:
            continue
        text = str(item["value"])
        if len(item["boxes"]) != len(text):
            continue
        for box, digit in zip(item["boxes"], text):
            glyphs.append(normalise(item["mask"], box))
            digits.append(digit)
    return glyphs, digits


def build() -> int:
    items = load()
    glyphs, digits = glyphs_of(items)
    skipped = sum(i["value"] is not None and len(i["boxes"]) != len(str(i["value"])) for i in items)
    templates = build_templates(glyphs, digits)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for d, t in templates.items():
        cv2.imwrite(str(OUTPUT / f"digit_{d}.png"), np.clip(t * 255, 0, 255).astype(np.uint8))
    print(f"{len(items)} numbers, {skipped} skipped, glyphs per digit: {dict(sorted(Counter(digits).items()))}")
    missing = set("0123456789") - set(templates)
    if missing:
        print(f"no examples of {sorted(missing)}")
        return 1
    return 0


def evaluate() -> int:
    items = load()
    tally = Counter()
    for run in sorted({i["run"] for i in items}):
        train = [i for i in items if i["run"] != run]
        reader = DigitReader(build_templates(*glyphs_of(train)))
        for item in (i for i in items if i["run"] == run):
            read = reader.read(item["mask"], item["height"])
            if item["value"] is None:
                key = "right" if read.value is None else "wrong"
                tally[key] += 1
                if read.value is not None:
                    print(f"WRONG {item['frame']} {item['field']}: {read.value}, labelled no number")
            elif read.value is None:
                tally["unknown"] += 1
                print(f"unknown {item['frame']} {item['field']}: {read.text!r}, labelled {item['value']}")
            elif read.value == item["value"]:
                tally["right"] += 1
            else:
                tally["wrong"] += 1
                print(f"WRONG {item['frame']} {item['field']}: {read.value}, labelled {item['value']}")
    print(dict(tally))
    return 1 if tally["wrong"] else 0


if __name__ == "__main__":
    commands = {"build": build, "eval": evaluate}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print(__doc__)
        sys.exit(2)
    sys.exit(commands[sys.argv[1]]())
