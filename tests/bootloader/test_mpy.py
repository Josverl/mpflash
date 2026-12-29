# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Copyright (c) 2026 Jos Verlinde
"""MicroPython USB bootloader handover."""

import sys
from types import SimpleNamespace

import pytest
from esptool.targets import CHIP_DEFS

from mpflash.bootloader.builtins.mpy import enter_bootloader_mpy
from mpflash.remote_board import MPFRemoteBoard


@pytest.mark.parametrize("cpu", ["ESP32S3", "ESP32-S3", "ESP32-S3R8"])
def test_s3_detaches_usb_before_bootloader(mocker, monkeypatch, cpu):
    mcu = mocker.Mock(spec=MPFRemoteBoard, cpu=cpu, vid=0x303A, pid=0x4001, serialport="COM17")
    mcu.run_command = mocker.Mock(return_value=(0, []))

    assert enter_bootloader_mpy(mcu)

    cmd = mcu.run_command.call_args.args[0]
    assert cmd[:2] == ["exec", "--no-follow"]
    assert mcu.run_command.call_args.kwargs["soft_reset"] is True
    events: list[tuple[str, object] | str] = []
    usb = SimpleNamespace(BUILTIN_DEFAULT=1, active=lambda value: events.append(("usb", value)))
    machine = SimpleNamespace(USBDevice=lambda: usb, bootloader=lambda: events.append("bootloader"))
    monkeypatch.setitem(sys.modules, "machine", machine)
    monkeypatch.setitem(sys.modules, "time", SimpleNamespace(sleep_ms=lambda ms: events.append(("sleep", ms))))
    exec(cmd[2], {})  # noqa: S102 - run the generated device command against fake hardware.

    assert usb.builtin_driver == usb.BUILTIN_DEFAULT
    assert events == [("sleep", 500), ("usb", True), ("usb", False), ("sleep", 200), "bootloader"]


def test_s3_detach_command_failure_is_not_success(mocker):
    mcu = mocker.Mock(spec=MPFRemoteBoard, cpu="ESP32S3", vid=0x303A, pid=0x4001, serialport="COM17")
    mcu.run_command = mocker.Mock(return_value=(1, ["AttributeError: USBDevice"]))

    assert enter_bootloader_mpy(mcu) is False


@pytest.mark.parametrize(
    "cpu,vid,pid",
    [
        ("ESP32S2", 0x303A, 0x4001),
        ("ESP32S3", 0x10C4, 0xEA60),
        ("ESP32S3", 0x303A, 0x1001),
        pytest.param(
            "ESP32-S31",
            0x303A,
            0x4001,
            marks=pytest.mark.skipif("esp32s31" not in CHIP_DEFS, reason="esptool lacks S31 support"),
        ),
        ("RP2040", 0x2E8A, 0x0005),
    ],
)
def test_other_transports_keep_standard_bootloader_command(mocker, cpu, vid, pid):
    mcu = mocker.Mock(spec=MPFRemoteBoard, cpu=cpu, vid=vid, pid=pid, serialport="COM17")
    mcu.run_command = mocker.Mock()

    assert enter_bootloader_mpy(mcu)

    mcu.run_command.assert_called_once_with("bootloader", timeout=10)
