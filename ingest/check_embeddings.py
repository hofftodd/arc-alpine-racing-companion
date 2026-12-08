#!/usr/bin/env python3
"""Stops a release whose search embeddings the iPhone app would throw away.

The embed-index tool (scripts/build_resources.sh) computes the vectors on the Mac and writes
embeddings.json beside them, naming the index and Apple embedding model they came from. The app
uses shipped vectors only when both match what it has; otherwise every device spends its first
minute on "Preparing smart search…". This check fails when:

- there are no vectors or no stamp (the Mac didn't compute them),
- the vectors were computed from another build of the rulebook index,
- the vectors file is missing or the wrong size, or
- the model is not the one iPhones use, as pinned in App/Config/ios-embedding-model.txt.

    python3 ingest/check_embeddings.py            # the app's own paths
    python3 ingest/check_embeddings.py --embeddings DIR --db rulebook.sqlite --expect FILE
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAMP = "embeddings.json"
PIN_HELP = (
    "To see which model an iPhone uses, open ARC on it: Settings → Smart search → Model on this "
    "device. Put that line in {pin}."
)


def read_pin(path: Path) -> str | None:
    """The first line of `path` that isn't blank or a # comment."""
    if not path.is_file():
        return None
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return None


def index_version(db: Path) -> str | None:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT value FROM meta WHERE key = 'index_version'").fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return row[0] if row else None


def problems(embeddings: Path, db: Path, pin_file: Path) -> list[str]:
    """Everything that would make the app ignore the shipped vectors; empty when they're good."""
    found: list[str] = []
    stamp_path = embeddings / STAMP
    if not stamp_path.is_file():
        return [
            f"{stamp_path} is missing, so the app would ship without search embeddings. "
            "Run scripts/build_resources.sh on a Mac with Xcode."
        ]
    try:
        stamp = json.loads(stamp_path.read_text())
        model, version, file = stamp["model"], stamp["index_version"], stamp["file"]
        dimension, passages = int(stamp["dimension"]), int(stamp["passages"])
    except (ValueError, KeyError, TypeError) as error:
        return [f"{stamp_path} can't be read ({error!r}). Run scripts/build_resources.sh again."]

    expected_version = index_version(db) if db.is_file() else None
    if expected_version is None:
        found.append(f"{db} has no index version. Run scripts/build_resources.sh.")
    elif version != expected_version:
        found.append(
            f"The embeddings were computed for index {version}, but {db.name} is index "
            f"{expected_version}. Run scripts/build_resources.sh again."
        )

    vectors = embeddings / file
    if Path(file).name != file or not vectors.is_file():
        found.append(f"{embeddings / file} (named in {STAMP}) is missing. Run scripts/build_resources.sh again.")
    else:
        data = vectors.read_bytes()[:16]
        header = struct.unpack("<qq", data) if len(data) == 16 else None
        size = vectors.stat().st_size
        if header != (passages, dimension) or size != 16 + passages * 8 + passages * dimension * 4:
            found.append(f"{vectors.name} doesn't hold the {passages} vectors {STAMP} describes. Run scripts/build_resources.sh again.")

    pin = read_pin(pin_file)
    if pin is None:
        found.append(f"{pin_file} names no model. " + PIN_HELP.format(pin=pin_file))
    elif model != pin:
        found.append(
            f"The embeddings were computed with Apple's model {model}, but iPhones use {pin} "
            f"({pin_file}). iPhones would ignore them and spend their first minute on "
            "\"Preparing smart search…\". Update this Mac (and Xcode) so its model matches the "
            "iPhones', then run scripts/build_resources.sh again. If the iPhones have moved to "
            f"{model} instead, check it on one and update {pin_file}. " + PIN_HELP.format(pin=pin_file)
        )
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--embeddings", type=Path, default=ROOT / "App/Resources/Embeddings")
    parser.add_argument("--db", type=Path, default=ROOT / "App/Resources/rulebook.sqlite")
    parser.add_argument("--expect", type=Path, default=ROOT / "App/Config/ios-embedding-model.txt")
    args = parser.parse_args(argv)

    found = problems(args.embeddings, args.db, args.expect)
    for problem in found:
        print(f"check_embeddings: {problem}", file=sys.stderr)
    if not found:
        print(f"Search embeddings match the iPhone model ({read_pin(args.expect)}) and this index.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
