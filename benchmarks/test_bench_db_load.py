"""Fill the database: board list import (first run and upgrades) and firmware.jsonl migration."""

import csv
import io
import sqlite3
import zipfile
from pathlib import Path

import pytest

from mpflash.db.loader import load_data_from_zip, load_jsonl_to_db

TEST_DATA = Path(__file__).parent.parent / "tests" / "data"
CSV_COLUMNS = ["version", "board_id", "board_name", "mcu", "variant", "port", "path", "description", "family"]
# A fixed subset of the reference boards, so that updates of the bundled board list
# do not change what this benchmark measures.
ZIP_VERSIONS = ("v1.24.1", "v1.25.0")


@pytest.fixture(scope="module")
def boards_zip(tmp_path_factory):
    """A micropython_boards.zip built from the reference test database."""
    src = sqlite3.connect(str(TEST_DATA / "mpflash.db"))
    try:
        rows = src.execute(
            f"SELECT {', '.join(CSV_COLUMNS)} FROM boards WHERE version IN (?, ?) ORDER BY version, board_id",
            ZIP_VERSIONS,
        ).fetchall()
    finally:
        src.close()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    writer.writerows(rows)
    zip_path = tmp_path_factory.mktemp("boards") / "micropython_boards.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("micropython_boards.csv", buffer.getvalue())
    return zip_path, len(rows)


def test_load_boards_from_zip(benchmark, boards_zip, reset_db):
    zip_path, expected = boards_zip
    count = benchmark.pedantic(load_data_from_zip, args=(zip_path,), setup=reset_db, rounds=1)
    assert count == expected


def test_load_firmware_jsonl(benchmark, reset_db):
    count = benchmark.pedantic(load_jsonl_to_db, args=(TEST_DATA / "firmware.jsonl",), setup=reset_db, rounds=1)
    assert count > 100
