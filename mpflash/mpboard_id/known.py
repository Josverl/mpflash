"""Query known ports and boards from the bundled SQLite board database.

Board records are sourced from the MicroPython repository and imported into the
``boards`` table, which is used for board/port resolution during flashing.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import List, Optional, Tuple, cast

from peewee import ModelSelect, fn

from mpflash.errors import MPFlashError
from mpflash.logger import log
from mpflash.versions import clean_version

from mpflash.db.models import Board, database


def _ensure_database() -> None:
    """Initialise the shared board database on first use.

    Library consumers (e.g. ``get_mcu_info`` via ``best_matching_port``) can reach the
    board database without importing ``mpflash.db.core``, which is what normally
    initialises the deferred ``SqliteDatabase``.
    """
    if database.database is None:
        from mpflash.db.core import _init_database

        _init_database()


def known_ports(version: str = "") -> list[str]:
    """Return a list of known ports for a given version."""
    _ensure_database()
    version = clean_version(version) if version else "%%"
    # ORM query (respects the currently bound database) rather than raw SQL on the
    # module-level connection, so it stays consistent with the other query helpers.
    qry = Board.select(Board.port).distinct().where(Board.version**version).order_by(Board.port)
    rows = cast(Iterable[tuple[str]], qry.tuples())
    return [port for (port,) in rows]


def best_matching_port(
    port: str,
    family: str = "micropython",
) -> Optional[str]:
    """Resolve a reported platform name to a known MicroPython port.

    Firmware can report a more specific platform name than the corresponding
    folder in ``micropython/ports``. Exact matches are preferred; otherwise,
    the longest known port prefix is returned.
    """
    if family != "micropython":
        return None
    ports = known_ports()
    if port in ports:
        return port
    prefixes = [known_port for known_port in ports if port.startswith(known_port)]
    return max(prefixes, key=len) if prefixes else None


def known_versions(port: str = "", *, board_id: str | None = None) -> list[str]:
    """Return known versions, optionally restricted to a port and board."""
    _ensure_database()
    port = port.strip() if port else "%%"
    qry = Board.select(Board.version).distinct().where(Board.port**port).order_by(Board.version)
    if board_id is not None:
        qry = qry.where(Board.board_id == board_id)
    rows = cast(Iterable[tuple[str]], qry.tuples())
    return [version for (version,) in rows]


def _known_boards_query(port: str, versions: list[str] | None = None) -> ModelSelect[Board]:
    _ensure_database()
    versions = [clean_version(v) for v in versions] if versions else []
    qry = Board.select().where(Board.port**port)  # ** is LIKE in Peewee
    if versions:
        qry = qry.where(Board.version.in_(versions))
    return qry


def get_known_boards_for_port(port: str = "", versions: List[str] = []) -> list[Board]:
    """
    Returns a list of boards for the given port and version(s)

    port: The Micropython port to filter for
    versions:  Optional, The Micropython versions to filter for (actual versions required)
    """
    return list(_known_boards_query(port, versions))


def known_stored_boards(port: str, versions: List[str] = []) -> List[Tuple[str, str]]:
    """
    Returns a list of tuples with the description and board name for the given port and version

    port : str : The Micropython port to filter for
    versions : List[str] : The Micropython versions to filter for (actual versions required)
    """
    qry = _known_boards_query(port, versions).select(Board.version, Board.board_id, Board.description)

    rows = cast(Iterable[tuple[str, str, str]], qry.tuples())
    return sorted({(f"{version} {board_id:<30} {description}", board_id) for version, board_id, description in rows})


def known_board_variants_dict(port: str, versions: List[str] = []) -> dict[str, str]:
    """
    Build a ``{board_id: variant_hint}`` dict for all boards matching port+versions.

    The dict is designed for use with ``richui.Richui().input(completion=dict)``.
    Keys are full board_ids in ``board[-variant]`` format (e.g. ``ESP32_GENERIC-SPIRAM``);
    values are the variant part shown as a hint (e.g. ``SPIRAM``), or an empty string
    for boards without a variant.

    Args:
        port: MicroPython port to filter for (e.g. ``esp32``).
        versions: Actual version strings to filter for (cleaned).

    Returns:
        Ordered dict mapping board_id → variant hint string.
    """
    qry = _known_boards_query(port, versions).select(Board.board_id, Board.variant)
    rows = cast(Iterable[tuple[str, str]], qry.tuples())
    seen: dict[str, str] = {}
    for board_id, variant in sorted(rows, key=lambda row: row[0]):
        if board_id not in seen:
            seen[board_id] = variant or ""
    return seen


def board_id_ports(board_id: str) -> set[tuple[str, str]]:
    """Return distinct catalog board IDs and ports matching an exact ID."""
    _ensure_database()
    qry = Board.select(Board.board_id, Board.port).where(fn.UPPER(Board.board_id) == board_id.upper()).distinct()
    return set(cast(Iterable[tuple[str, str]], qry.tuples()))


def find_known_board(board_id: str, version="", port="") -> Board:
    """
    Find the board for the given BOARD_ID or 'board description'.
    If a port is provided, prefer boards matching that port.
    If the board_id is not found, it will try alternate names (e.g. GENERIC → ESP32_GENERIC).
    If the board_id contains an @, it will split it and use the first part as the board_id.

    Returns the board info as a Board object.
    """
    from mpflash.mpboard_id.alternate import alternate_board_names

    _ensure_database()
    lookup_id = board_id.split("@")[0]

    qry = Board.select().where(Board.board_id == lookup_id)
    if version:
        qry = qry.where(Board.version == version)
    candidates = list(qry)
    if candidates:
        if port:
            # Prefer the board whose port matches the user-specified port
            matching = [b for b in candidates if b.port == port]
            if matching:
                return matching[0]
            # No port match among candidates — fall through to alternate name lookup
        else:
            return candidates[0]

    # Try alternate names (e.g. GENERIC → ESP32_GENERIC when port="esp32")
    alt_names = alternate_board_names(lookup_id, port)
    for alt_id in alt_names[1:]:  # skip the first (already tried above)
        qry = Board.select().where(Board.board_id == alt_id)
        if port:
            qry = qry.where(Board.port == port)
        if version:
            qry = qry.where(Board.version == version)
        board = qry.first()
        if board:
            log.debug(f"Resolved board {board_id!r} → {alt_id!r} (port={board.port})")
            return board

    # Fall back to description search
    qry = Board.select().where(Board.description == lookup_id)
    if version:
        qry = qry.where(Board.version == version)
    if port:
        qry = qry.where(Board.port == port)
    board = qry.first()
    if board:
        return board

    # Last resort: return first candidate ignoring port mismatch
    if candidates:
        log.warning(f"Board {board_id!r} not found for port {port!r}; falling back to {candidates[0].port!r} board from earlier match")
        return candidates[0]

    raise MPFlashError(f"Board {board_id} not found")
