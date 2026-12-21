# SPDX-License-Identifier: MIT
from pathlib import Path
from types import SimpleNamespace

import pytest
from esptool.targets import CHIP_DEFS

from mpflash.common import BootloaderMethod
from mpflash.flash.builtins.esptool_backend import (
    EsptoolBackend,
    _serial_devices,
    _wait_for_native_usb_bootloader,
)
from mpflash.flash.context import FlashContext


@pytest.fixture(autouse=True)
def accessible_ports(mocker):
    return mocker.patch("mpflash.flash.builtins.esptool_backend.os.access", return_value=True)


def _mcu(*, serialport: str, vid: int, pid: int = 0x4001):
    return SimpleNamespace(
        board="ESP32_GENERIC_S2",
        cpu="ESP32S2",
        pid=pid,
        port="esp32",
        serialport=serialport,
        serial_number="F412FA813B8C0000",
        vid=vid,
    )


def _context(mcu, services, tmp_path: Path) -> FlashContext:
    firmware = tmp_path / "firmware.bin"
    firmware.write_bytes(b"firmware")
    return FlashContext(
        mcu=mcu,
        fw_file=firmware,
        bootloader=BootloaderMethod.AUTO,
        services=services,
    )


def test_serial_devices_snapshots_usb_identity(mocker):
    port = SimpleNamespace(
        device="COM25",
        pid=0x4001,
        serial_number="F412FA813B8C0000",
        vid=0x303A,
    )
    mocker.patch("serial.tools.list_ports.comports", return_value=[port])

    assert _serial_devices() == {"com25": (0x303A, 0x4001, "F412FA813B8C0000")}


def test_wait_for_native_usb_bootloader_selects_changed_espressif_port(mocker):
    bootloader = SimpleNamespace(
        device="COM61",
        pid=0x0002,
        serial_number="0",
        vid=0x303A,
    )
    mocker.patch("serial.tools.list_ports.comports", return_value=[bootloader])

    port = _wait_for_native_usb_bootloader({"com17": (0x303A, 0x4001, "7CDFA11AB25E0000")})

    assert port == "COM61"


def test_wait_for_native_usb_bootloader_refuses_ambiguous_ports(mocker):
    ports = [
        SimpleNamespace(device="COM61", pid=0x0002, serial_number="0", vid=0x303A),
        SimpleNamespace(device="COM62", pid=0x0002, serial_number="0", vid=0x303A),
    ]
    mocker.patch("serial.tools.list_ports.comports", return_value=ports)
    mocker.patch(
        "mpflash.flash.builtins.esptool_backend.time.monotonic",
        side_effect=[0.0, 0.0, 1.0],
    )
    mocker.patch("mpflash.flash.builtins.esptool_backend.time.sleep")

    assert _wait_for_native_usb_bootloader({}, timeout=0.5) is None


def test_native_usb_flash_enters_bootloader_and_uses_new_port(mocker, tmp_path):
    backend = EsptoolBackend()
    mcu = _mcu(serialport="COM17", vid=0x303A)
    services = mocker.Mock()
    services.enter_bootloader.return_value = True
    mocker.patch(
        "mpflash.flash.builtins.esptool_backend._serial_devices",
        return_value={"com17": (0x303A, 0x4001, "7CDFA11AB25E0000")},
    )
    mocker.patch(
        "mpflash.flash.builtins.esptool_backend._wait_for_native_usb_bootloader",
        return_value="COM61",
    )
    flash_esp = mocker.patch(
        "mpflash.flash.builtins.esp.flash_esp",
        return_value=mcu,
    )

    result = backend.flash(_context(mcu, services, tmp_path))

    assert result.success is True
    assert mcu.serialport == "COM61"
    services.enter_bootloader.assert_called_once_with(
        mcu,
        BootloaderMethod.AUTO,
        wait_after=0,
        backend=backend,
    )
    flash_esp.assert_called_once()


@pytest.mark.parametrize("pid", [0x4001, 0x1001])
@pytest.mark.parametrize("cpu", ["ESP32S3", "ESP32-S3", "ESP32-S3R8"])
def test_s3_native_usb_uses_watchdog_return(mocker, tmp_path, pid, cpu):
    mcu = _mcu(serialport="COM17", vid=0x303A, pid=pid)
    mcu.cpu = cpu
    services = mocker.Mock()
    wait = mocker.patch("mpflash.flash.builtins.esptool_backend._wait_for_native_usb_bootloader", return_value="COM61")
    mocker.patch("mpflash.flash.builtins.esptool_backend._serial_devices", return_value={})
    flash = mocker.patch("mpflash.flash.builtins.esp.flash_esp", return_value=mcu)

    assert EsptoolBackend().flash(_context(mcu, services, tmp_path)).success

    assert flash.call_args.kwargs["usb_bootloader"] is True
    if pid == 0x4001:
        wait.assert_called_once_with({}, serial_number=mcu.serial_number)
    else:
        services.enter_bootloader.assert_not_called()
        wait.assert_not_called()


def test_s3_bootloader_wait_ignores_other_boards_and_runtime_usb(mocker):
    ports = [
        SimpleNamespace(device="COM17", vid=0x303A, pid=0x4001, serial_number="F412FA813B8C0000"),
        SimpleNamespace(device="COM18", vid=0x303A, pid=0x1001, serial_number="44:1B:F6:C1:33:3C"),
        SimpleNamespace(device="COM61", vid=0x303A, pid=0x1001, serial_number="F4:12:FA:81:3B:8C"),
    ]
    mocker.patch("serial.tools.list_ports.comports", return_value=ports)

    assert _wait_for_native_usb_bootloader({}, serial_number="f412fa813b8c0000") == "COM61"


def test_s3_bootloader_wait_never_selects_another_board(mocker):
    port = SimpleNamespace(device="COM61", vid=0x303A, pid=0x1001, serial_number="44:1B:F6:C1:33:3C")
    mocker.patch("serial.tools.list_ports.comports", return_value=[port])
    mocker.patch("mpflash.flash.builtins.esptool_backend.time.sleep")
    mocker.patch("mpflash.flash.builtins.esptool_backend.time.monotonic", side_effect=[0, 0, 1])

    assert _wait_for_native_usb_bootloader({}, timeout=0.5, serial_number="f412fa813b8c0000") is None


def test_s3_bootloader_waits_for_device_permissions(mocker, accessible_ports):
    port = SimpleNamespace(device="/dev/ttyACM0", vid=0x303A, pid=0x1001, serial_number="F4:12:FA:81:3B:8C")
    mocker.patch("serial.tools.list_ports.comports", return_value=[port])
    mocker.patch("mpflash.flash.builtins.esptool_backend.os.name", "posix")
    sleep = mocker.patch("mpflash.flash.builtins.esptool_backend.time.sleep")
    accessible_ports.side_effect = [False, True]

    assert _wait_for_native_usb_bootloader({}, serial_number="f412fa813b8c0000") == "/dev/ttyACM0"

    sleep.assert_called_once_with(0.2)


def test_s3_without_usb_identity_is_not_reset_or_flashed(mocker, tmp_path):
    mcu = _mcu(serialport="COM17", vid=0x303A)
    mcu.cpu = "ESP32S3"
    mcu.serial_number = ""
    services = mocker.Mock()
    mocker.patch("mpflash.flash.builtins.esptool_backend._serial_devices", return_value={})
    flash = mocker.patch("mpflash.flash.builtins.esp.flash_esp")

    result = EsptoolBackend().flash(_context(mcu, services, tmp_path))

    assert not result.success
    assert "USB serial" in result.message
    services.enter_bootloader.assert_not_called()
    flash.assert_not_called()


@pytest.mark.parametrize("cpu", ["ESP32S2", "ESP32S3"])
def test_bootloader_none_skips_runtime_usb_activation_and_wait(mocker, tmp_path, cpu):
    mcu = _mcu(serialport="COM17", vid=0x303A)
    mcu.cpu = cpu
    services = mocker.Mock()
    wait = mocker.patch("mpflash.flash.builtins.esptool_backend._wait_for_native_usb_bootloader")
    flash = mocker.patch("mpflash.flash.builtins.esp.flash_esp", return_value=mcu)
    ctx = _context(mcu, services, tmp_path)
    ctx.bootloader = BootloaderMethod.NONE

    assert EsptoolBackend().flash(ctx).success

    services.enter_bootloader.assert_not_called()
    wait.assert_not_called()
    assert "usb_bootloader" not in flash.call_args.kwargs


def test_native_usb_flash_stops_when_bootloader_entry_fails(mocker, tmp_path):
    backend = EsptoolBackend()
    mcu = _mcu(serialport="COM17", vid=0x303A)
    services = mocker.Mock()
    services.enter_bootloader.return_value = False
    mocker.patch(
        "mpflash.flash.builtins.esptool_backend._serial_devices",
        return_value={"com17": (0x303A, 0x4001, "7CDFA11AB25E0000")},
    )
    flash_esp = mocker.patch("mpflash.flash.builtins.esp.flash_esp")

    result = backend.flash(_context(mcu, services, tmp_path))

    assert result.success is False
    assert "Failed to enter" in result.message
    flash_esp.assert_not_called()


def test_native_usb_flash_stops_when_bootloader_port_is_not_found(mocker, tmp_path):
    backend = EsptoolBackend()
    mcu = _mcu(serialport="COM25", vid=0x303A)
    services = mocker.Mock()
    services.enter_bootloader.return_value = True
    mocker.patch(
        "mpflash.flash.builtins.esptool_backend._serial_devices",
        return_value={"com25": (0x303A, 0x4001, "F412FA813B8C0000")},
    )
    mocker.patch(
        "mpflash.flash.builtins.esptool_backend._wait_for_native_usb_bootloader",
        return_value=None,
    )
    flash_esp = mocker.patch("mpflash.flash.builtins.esp.flash_esp")

    result = backend.flash(_context(mcu, services, tmp_path))

    assert result.success is False
    assert "Could not identify" in result.message
    flash_esp.assert_not_called()


@pytest.mark.parametrize(
    "vid,pid,cpu",
    [
        (0x10C4, 0xEA60, "ESP32S3"),
        (0x303A, 0x1001, "ESP32C3"),
        pytest.param(
            0x303A,
            0x1001,
            "ESP32-S31",
            marks=pytest.mark.skipif("esp32s31" not in CHIP_DEFS, reason="esptool lacks S31 support"),
        ),
    ],
)
def test_uart_and_usb_serial_jtag_flash_keep_esptool_auto_reset(mocker, tmp_path, vid, pid, cpu):
    backend = EsptoolBackend()
    mcu = _mcu(serialport="COM27", vid=vid, pid=pid)
    mcu.cpu = cpu
    services = mocker.Mock()
    serial_devices = mocker.patch("mpflash.flash.builtins.esptool_backend._serial_devices")
    wait_for_bootloader = mocker.patch(
        "mpflash.flash.builtins.esptool_backend._wait_for_native_usb_bootloader",
        return_value=None,
    )
    flash_esp = mocker.patch(
        "mpflash.flash.builtins.esp.flash_esp",
        return_value=mcu,
    )

    result = backend.flash(_context(mcu, services, tmp_path))

    assert result.success is True
    assert mcu.serialport == "COM27"
    services.enter_bootloader.assert_not_called()
    serial_devices.assert_not_called()
    wait_for_bootloader.assert_not_called()
    flash_esp.assert_called_once()
    assert "usb_bootloader" not in flash_esp.call_args.kwargs
