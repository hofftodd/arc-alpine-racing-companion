"""The release check that the shipped search embeddings are the ones iPhones will use."""

from __future__ import annotations

import json
import sqlite3
import struct
from pathlib import Path

import pytest

import check_embeddings as ce

MODEL = "5C45D94E-BAB4-4927-94B6-8B5745C46289-r1"
INDEX = "891ff968d3161720"


def write_bin(path: Path, passages: int, dimension: int) -> None:
    """The SemanticIndex cache layout: count, dimension, ids, then float32 vectors."""
    data = struct.pack("<qq", passages, dimension)
    data += struct.pack(f"<{passages}q", *range(1, passages + 1))
    data += struct.pack(f"<{passages * dimension}f", *([0.5] * passages * dimension))
    path.write_bytes(data)


@pytest.fixture
def release(tmp_path: Path):
    """A good release: index, vectors, stamp and pin that all agree. Returns their paths."""
    db = tmp_path / "rulebook.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO meta VALUES ('index_version', ?)", (INDEX,))
    con.commit()
    con.close()

    embeddings = tmp_path / "Embeddings"
    embeddings.mkdir()
    file = f"embeddings-{INDEX}-{MODEL}.bin"
    write_bin(embeddings / file, passages=3, dimension=4)
    stamp = {"format": 1, "index_version": INDEX, "model": MODEL, "dimension": 4, "passages": 3, "file": file}
    (embeddings / ce.STAMP).write_text(json.dumps(stamp))

    pin = tmp_path / "ios-embedding-model.txt"
    pin.write_text(f"# comment\n\n{MODEL}\n")
    return embeddings, db, pin


def edit_stamp(embeddings: Path, **changes) -> None:
    path = embeddings / ce.STAMP
    path.write_text(json.dumps(json.loads(path.read_text()) | changes))


def test_matching_release_passes(release, capsys):
    embeddings, db, pin = release
    assert ce.problems(embeddings, db, pin) == []
    assert ce.main(["--embeddings", str(embeddings), "--db", str(db), "--expect", str(pin)]) == 0
    assert MODEL in capsys.readouterr().out


def test_model_other_than_the_iphones_fails(release, capsys):
    embeddings, db, pin = release
    pin.write_text("0D1E2F30-0000-0000-0000-000000000000-r2\n")
    found = ce.problems(embeddings, db, pin)
    assert len(found) == 1 and "iPhones use 0D1E2F30" in found[0] and MODEL in found[0]
    assert ce.main(["--embeddings", str(embeddings), "--db", str(db), "--expect", str(pin)]) == 1
    assert "Preparing smart search" in capsys.readouterr().err


def test_same_model_other_revision_fails(release):
    embeddings, db, pin = release
    edit_stamp(embeddings, model=MODEL.replace("-r1", "-r2"))
    assert any("iPhones use" in p for p in ce.problems(embeddings, db, pin))


def test_missing_stamp_fails(release):
    embeddings, db, pin = release
    (embeddings / ce.STAMP).unlink()
    assert "missing" in ce.problems(embeddings, db, pin)[0]


def test_unreadable_stamp_fails(release):
    embeddings, db, pin = release
    (embeddings / ce.STAMP).write_text("{")
    assert "can't be read" in ce.problems(embeddings, db, pin)[0]


def test_stale_index_fails(release):
    embeddings, db, pin = release
    edit_stamp(embeddings, index_version="0000000000000000")
    assert any("computed for index 0000000000000000" in p for p in ce.problems(embeddings, db, pin))


def test_missing_or_truncated_vectors_fail(release):
    embeddings, db, pin = release
    vectors = next(embeddings.glob("*.bin"))
    vectors.write_bytes(vectors.read_bytes()[:-4])
    assert any("doesn't hold" in p for p in ce.problems(embeddings, db, pin))
    vectors.unlink()
    assert any("is missing" in p for p in ce.problems(embeddings, db, pin))


def test_pin_without_a_model_fails(release):
    embeddings, db, pin = release
    pin.write_text("# nothing yet\n")
    assert any("names no model" in p for p in ce.problems(embeddings, db, pin))
    pin.unlink()
    assert any("names no model" in p for p in ce.problems(embeddings, db, pin))


def test_committed_pin_names_a_model():
    assert ce.read_pin(ce.ROOT / "App/Config/ios-embedding-model.txt")
