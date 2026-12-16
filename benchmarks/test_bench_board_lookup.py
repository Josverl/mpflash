"""Board and firmware lookups that run for every board in `mpflash list`, `download` and `flash`."""

import pytest

from mpflash.downloaded import find_downloaded_firmware
from mpflash.mpboard_id import find_known_board, known_stored_boards
from mpflash.mpboard_id.alternate import alternate_board_names
from mpflash.mpboard_id.board_id import find_board_id_by_description
from mpflash.mpboard_id.known import best_matching_port, known_board_variants_dict
from mpflash.versions import clean_version

VERSIONS = [
    "v1.13.0-103-gb137d064e",
    "1.20.0",
    "v1.22.2",
    "v1.23.0-preview.236.g9b2d0e1f3",
    "1.24.0-preview",
    "v1.25.0",
    "1.19.1",
    "v1.26.0-preview.42",
]


@pytest.mark.benchmark
def test_clean_version():
    for v in VERSIONS:
        clean_version(v)
        clean_version(v, drop_v=True)
        clean_version(v, build=True)
        clean_version(v, flat=True)


@pytest.mark.benchmark
def test_alternate_board_names():
    for board_id, port in [
        ("GENERIC_SPIRAM", "esp32"),
        ("GENERIC_OTA", ""),
        ("PICO_W", "rp2"),
        ("RPI_PICO2", "rp2"),
        ("ESP32_GENERIC_S3", "esp32"),
        ("PYBV11", "stm32"),
    ]:
        alternate_board_names(board_id, port)


@pytest.mark.parametrize(
    "board_id, version, port",
    [
        ("RPI_PICO_W", "v1.25.0", ""),
        ("ESP32_GENERIC-SPIRAM", "v1.24.1", "esp32"),
        # Renamed board: resolved through alternate names.
        ("GENERIC", "v1.22.2", "esp8266"),
    ],
)
def test_find_known_board(benchmark, board_db, board_id, version, port):
    board = benchmark(find_known_board, board_id, version=version, port=port)
    assert board.board_id


@pytest.mark.parametrize(
    "descr, short_descr, version",
    [
        ("Raspberry Pi Pico W with RP2040", "Raspberry Pi Pico W", "v1.25.0"),
        # Unknown version: falls back to a search over every version.
        ("Generic ESP32 module with ESP32", "Generic ESP32 module", "v1.99.0"),
    ],
    ids=["exact_version", "any_version"],
)
def test_find_board_id_by_description(benchmark, board_db, descr, short_descr, version):
    board_id = benchmark(find_board_id_by_description, descr, short_descr, version=version)
    assert board_id


def test_best_matching_port(benchmark, board_db):
    assert benchmark(best_matching_port, "esp32s3") is not None


def test_known_stored_boards(benchmark, board_db):
    """Board list shown by the interactive board selection prompt."""
    boards = benchmark(known_stored_boards, "esp32", ["v1.24.1", "v1.25.0"])
    assert boards


def test_known_board_variants_dict(benchmark, board_db):
    assert benchmark(known_board_variants_dict, "rp2", ["v1.25.0"])


@pytest.mark.parametrize(
    "board_id, version, port",
    [
        ("ESP32_GENERIC", "v1.24.1", "esp32"),
        ("RPI_PICO_W", "preview", "rp2"),
        # Old board name: resolved through alternate names.
        ("PICO_W", "v1.25.0", "rp2"),
    ],
)
def test_find_downloaded_firmware(benchmark, board_db, board_id, version, port):
    if version == "preview":
        # Keep the benchmark offline: the preview version is normally read from GitHub.
        version = "v1.26.0-preview"
    assert benchmark(find_downloaded_firmware, board_id, version=version, port=port)
