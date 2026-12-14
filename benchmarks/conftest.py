"""Shared fixtures for the mpflash performance benchmarks.

The benchmarks run offline: they use the reference board/firmware database from
``tests/data`` and synthetic web pages, so no network or hardware is needed.
"""

import sqlite3
from pathlib import Path

import pytest
from loguru import logger

# Importing mpflash.db.core opens the user's database. Do it before the fixtures
# replace that connection, so a later import cannot switch it back.
import mpflash.db.core  # noqa: F401

HERE = Path(__file__).parent
TEST_DATA = HERE.parent / "tests" / "data"


@pytest.fixture(scope="session", autouse=True)
def _quiet_logging():
    """Drop log sinks so terminal output does not add noise to the measurements."""
    logger.remove()
    yield


def reset_database():
    """Point the shared Peewee database at a fresh, empty in-memory SQLite database."""
    from mpflash.db.models import Board, Firmware, Metadata, database

    if not database.is_closed():
        database.close()
    database.init(":memory:")
    database.connect()
    database.create_tables([Metadata, Board, Firmware], safe=True)
    return database


@pytest.fixture
def reset_db():
    """Setup function for `benchmark.pedantic`, for benchmarks that fill an empty database."""

    def setup(*_args):
        # pedantic passes the target's arguments to setup, and would use a returned value as new arguments.
        reset_database()

    yield setup
    from mpflash.db.models import database

    database.close()


@pytest.fixture(scope="module")
def board_db():
    """In-memory copy of the reference database: 2515 boards and 110 firmwares."""
    from mpflash.db.models import database

    if not database.is_closed():
        database.close()
    database.init(":memory:")
    database.connect()
    src = sqlite3.connect(str(TEST_DATA / "mpflash.db"))
    try:
        src.backup(database.connection())
    finally:
        src.close()
    yield database
    database.close()
