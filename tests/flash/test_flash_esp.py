# SPDX-License-Identifier: MIT
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest
from esptool import FatalError
from esptool.targets import CHIP_DEFS

from mpflash.flash.builtins.esp import _chip_params, flash_esp
from mpflash.remote_board import MPFRemoteBoard


@pytest.fixture
def mock_mcu():
    mcu = MagicMock(spec=MPFRemoteBoard)
    mcu.port = "esp32"
    mcu.board = "ESP32_DEV"
    mcu.serialport = "/dev/ttyUSB0"
    mcu.cpu = "ESP32"
    mcu.version = "v1.0"
    return mcu


@pytest.fixture
def mock_esptool(mocker):
    """Mock the esptool.cmds functions used by flash_esp."""
    mock_loader = MagicMock()
    mock_loader.change_baud = MagicMock()

    # detect_chip returns a context manager that yields mock_loader
    mock_cm = MagicMock()
    mock_cm.__enter__ = MagicMock(return_value=mock_loader)
    mock_cm.__exit__ = MagicMock(return_value=False)

    mocker.patch("mpflash.flash.builtins.esp.espcmds.detect_chip", return_value=mock_cm)
    mocker.patch("mpflash.flash.builtins.esp.espcmds.run_stub", return_value=mock_loader)
    mock_erase = mocker.patch("mpflash.flash.builtins.esp.espcmds.erase_flash")
    mock_write = mocker.patch("mpflash.flash.builtins.esp.espcmds.write_flash")

    return {"loader": mock_loader, "erase": mock_erase, "write": mock_write}


# ---------------------------------------------------------------------------
# _chip_params helper
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cpu, expected_chip, expected_addr, expected_baud",
    [
        ("ESP32", "esp32", "0x1000", 921_600),
        ("ESP32C2", "esp32c2", "0x0", 921_600),
        ("ESP32S2", "esp32s2", "0x1000", 460_800),
        ("ESP32S3", "esp32s3", "0x0", 921_600),
        ("ESP32-S3", "esp32s3", "0x0", 921_600),
        ("ESP32-S3FN8", "esp32s3", "0x0", 921_600),
        ("ESP32-S3RH2", "esp32s3", "0x0", 921_600),
        ("ESP32-S3R8", "esp32s3", "0x0", 921_600),
        ("ESP32-S3R16V", "esp32s3", "0x0", 921_600),
        ("ESP32-S3FH4R2", "esp32s3", "0x0", 921_600),
        ("ESP32C3", "esp32c3", "0x0", 921_600),
        ("ESP32-C3", "esp32c3", "0x0", 921_600),
        ("ESP32-C3FN4", "esp32c3", "0x0", 921_600),
        ("ESP32-C3FH4", "esp32c3", "0x0", 921_600),
        ("ESP32-C3FH4AZ", "esp32c3", "0x0", 921_600),
        ("ESP32-C3FH4X", "esp32c3", "0x0", 921_600),
        ("ESP32-C3FH8X", "esp32c3", "0x0", 921_600),
        ("ESP32C6", "esp32c6", "0x0", 460_800),
        ("ESP32-C6FH4", "esp32c6", "0x0", 460_800),
        ("ESP32-S2FH4", "esp32s2", "0x1000", 460_800),
        ("ESP32-D0WDQ6", "esp32", "0x1000", 921_600),
        ("ESP32P4", "esp32p4", "0x2000", 921_600),
        ("ESP32-P4", "esp32p4", "0x2000", 921_600),
        ("ESP8266", "esp8266", "0x0", 460_800),
        ("ESP8266EX", "esp8266", "0x0", 460_800),
        pytest.param(
            "ESP32-S31",
            "esp32s31",
            "0x2000",
            921_600,
            marks=pytest.mark.skipif("esp32s31" not in CHIP_DEFS, reason="esptool lacks S31 support"),
        ),
    ],
)
def test_chip_params(cpu, expected_chip, expected_addr, expected_baud):
    chip, addr, baud = _chip_params(cpu)
    assert chip == expected_chip
    assert addr == expected_addr
    assert baud == expected_baud


# ---------------------------------------------------------------------------
# Guard-rail tests (no hardware mocking needed)
# ---------------------------------------------------------------------------


def test_flash_esp_unsupported_mcu(mock_mcu):
    mock_mcu.port = "unsupported"
    assert flash_esp(mock_mcu, Path("/path/to/firmware.bin")) is None


def test_flash_esp_unsupported_board(mock_mcu):
    mock_mcu.board = "ARDUINO_UNO"
    assert flash_esp(mock_mcu, Path("/path/to/firmware.bin")) is None


# ---------------------------------------------------------------------------
# Chip-specific parameter tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "port, cpu, expected_addr, expected_baud",
    [
        ("esp32", "ESP32", "0x1000", 921_600),
        ("esp32", "ESP32C2", "0x0", 921_600),
        ("esp32", "ESP32S2", "0x1000", 460_800),
        ("esp32", "ESP32S3", "0x0", 921_600),
        ("esp32", "ESP32-S3R8", "0x0", 921_600),
        ("esp32", "ESP32C3", "0x0", 921_600),
        ("esp32", "ESP32-C3FH4X", "0x0", 921_600),
        ("esp32", "ESP32C6", "0x0", 460_800),
        ("esp32", "ESP32P4", "0x2000", 921_600),
        ("esp8266", "ESP8266", "0x0", 460_800),
    ],
)
def test_flash_esp_chips(mock_mcu, mock_esptool, port, cpu, expected_addr, expected_baud):
    """All ESP32 variants and ESP8266 should use compress=True."""
    mock_mcu.port = port
    mock_mcu.cpu = cpu
    fw_path = Path("/path/to/firmware.bin")

    result = flash_esp(mock_mcu, fw_path, erase=False)

    assert result == mock_mcu
    mock_esptool["loader"].change_baud.assert_called_once_with(expected_baud)
    mock_esptool["write"].assert_called_once_with(
        mock_esptool["loader"],
        [(int(expected_addr, 16), str(fw_path))],
        flash_mode="keep",
        flash_size="detect",
        force=True,
        compress=True,
    )
    mock_esptool["loader"].hard_reset.assert_called_once_with()
    mock_esptool["loader"].watchdog_reset.assert_not_called()


# ---------------------------------------------------------------------------
# Erase flag
# ---------------------------------------------------------------------------


def test_flash_esp_erase(mock_mcu, mock_esptool):
    result = flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=True)
    assert result == mock_mcu
    mock_esptool["erase"].assert_called_once_with(mock_esptool["loader"])
    mock_esptool["write"].assert_called_once()


def test_flash_esp_no_erase(mock_mcu, mock_esptool):
    result = flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False)
    assert result == mock_mcu
    mock_esptool["erase"].assert_not_called()
    mock_esptool["write"].assert_called_once()


# ---------------------------------------------------------------------------
# Compression fallback
# ---------------------------------------------------------------------------


def test_flash_esp_compress_fallback(mock_mcu, mock_esptool):
    """If compressed write raises FatalError, retry with no_compress=True."""
    mock_esptool["write"].side_effect = [FatalError("compressed upload failed"), None]

    result = flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False)

    assert result == mock_mcu
    assert mock_esptool["write"].call_count == 2
    first_call, second_call = mock_esptool["write"].call_args_list
    assert first_call.kwargs.get("compress") is True
    assert first_call.kwargs.get("force") is True
    assert second_call.kwargs.get("no_compress") is True
    assert second_call.kwargs.get("force") is True


def test_flash_esp_compress_fallback_also_fails(mock_mcu, mock_esptool):
    """If both compressed and uncompressed writes fail (no retry), return None."""
    mock_esptool["write"].side_effect = [
        FatalError("compressed failed"),
        FatalError("uncompressed also failed"),
    ]

    result = flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False, retry_on_error=False)
    assert result is None


# ---------------------------------------------------------------------------
# General exception handling
# ---------------------------------------------------------------------------


def test_flash_esp_exception(mock_mcu, mock_esptool):
    mock_esptool["write"].side_effect = Exception("Flashing error")
    assert flash_esp(mock_mcu, Path("/path/to/firmware.bin")) is None


# ---------------------------------------------------------------------------
# Retry on error
# ---------------------------------------------------------------------------


def test_flash_esp_retry_succeeds(mock_mcu, mock_esptool):
    """First attempt fails; retry with lower baud and different mode succeeds."""
    mock_esptool["write"].side_effect = [Exception("first attempt failed"), None]

    result = flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False)

    assert result == mock_mcu
    assert mock_esptool["write"].call_count == 2
    # First attempt uses default baud, retry uses 115200
    baud_calls = mock_esptool["loader"].change_baud.call_args_list
    assert baud_calls[0].args[0] == 921_600
    assert baud_calls[1].args[0] == 115_200


def test_flash_esp_retry_uses_retry_flash_mode(mock_mcu, mock_esptool):
    """Retry attempt must use the retry_flash_mode, not the original flash_mode."""
    mock_esptool["write"].side_effect = [Exception("first attempt failed"), None]

    flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False, flash_mode="keep", retry_flash_mode="dio")

    first_call, second_call = mock_esptool["write"].call_args_list
    assert first_call.kwargs["flash_mode"] == "keep"
    assert second_call.kwargs["flash_mode"] == "dio"


def test_flash_esp_retry_custom_baud(mock_mcu, mock_esptool):
    """Retry uses the caller-supplied retry_baud."""
    mock_esptool["write"].side_effect = [Exception("first attempt failed"), None]

    flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False, retry_baud=9_600)

    baud_calls = mock_esptool["loader"].change_baud.call_args_list
    assert baud_calls[1].args[0] == 9_600


def test_flash_esp_retry_also_fails(mock_mcu, mock_esptool):
    """Both attempts fail → return None."""
    mock_esptool["write"].side_effect = Exception("always fails")

    result = flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False)

    assert result is None
    assert mock_esptool["write"].call_count == 2


def test_flash_esp_no_retry(mock_mcu, mock_esptool):
    """With retry_on_error=False, a single failure returns None without retry."""
    mock_esptool["write"].side_effect = Exception("Flashing error")

    result = flash_esp(mock_mcu, Path("/path/to/firmware.bin"), erase=False, retry_on_error=False)

    assert result is None
    mock_esptool["write"].assert_called_once()


@pytest.mark.parametrize("retry", [False, True])
def test_usb_bootloader_preserves_reset_strategy_on_retry(mock_mcu, mock_esptool, mocker, retry):
    detect = mocker.patch("mpflash.flash.builtins.esp.espcmds.detect_chip")
    detect.return_value.__enter__.return_value = mock_esptool["loader"]
    reset = mocker.patch("mpflash.flash.builtins.esp.espcmds.reset_chip")
    sleep = mocker.patch("mpflash.flash.builtins.esp.time.sleep")
    if retry:
        mock_esptool["write"].side_effect = [OSError("interrupted"), None]

    serialport = mock_mcu.serialport
    assert flash_esp(mock_mcu, Path("firmware.bin"), erase=False, usb_bootloader=True) is mock_mcu

    assert detect.call_args_list == [call(port=serialport, connect_mode="no-reset")] * (2 if retry else 1)
    reset.assert_called_once_with(mock_esptool["loader"], "watchdog-reset")
    sleep.assert_called_once_with(3)


def test_usb_bootloader_reports_failed_repl_return(mock_mcu, mock_esptool, mocker):
    mocker.patch("mpflash.flash.builtins.esp.time.sleep")
    mock_mcu.wait_for_restart.return_value = False

    assert flash_esp(mock_mcu, Path("firmware.bin"), erase=False, usb_bootloader=True) is None
    mock_esptool["write"].assert_called_once()
