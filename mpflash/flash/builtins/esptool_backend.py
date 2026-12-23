# SPDX-License-Identifier: MIT
"""ESP32 / ESP8266 esptool flash backend."""

from __future__ import annotations

import os
import time
from typing import Any, Dict, Optional, Tuple

from mpflash.common import BootloaderMethod
from mpflash.flash.base import FlashBackend
from mpflash.flash.context import FlashContext, FlashResult, Platform
from mpflash.flash.registry import register
from mpflash.flash.services import default_services


_ESPRESSIF_USB_VID = 0x303A
_USB_ID = Tuple[Optional[int], Optional[int], Optional[str]]


def _serial_devices() -> Dict[str, _USB_ID]:
    from serial.tools.list_ports import comports

    return {port.device.casefold(): (port.vid, port.pid, port.serial_number) for port in comports()}


def _wait_for_native_usb_bootloader(
    previous: Dict[str, _USB_ID], timeout: float = 10, *, serial_number: str | None = None
) -> Optional[str]:
    """Return the changed Espressif port, optionally matching the S3's MAC serial."""
    from serial.tools.list_ports import comports

    expected_serial = serial_number.replace(":", "").casefold()[:12] if serial_number else None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        candidates = [
            port.device
            for port in comports()
            if port.vid == _ESPRESSIF_USB_VID
            and previous.get(port.device.casefold()) != (port.vid, port.pid, port.serial_number)
            and (serial_number is None or os.name == "nt" or os.access(port.device, os.R_OK | os.W_OK))
            and (
                serial_number is None
                or (port.pid == 0x1001 and expected_serial and (port.serial_number or "").replace(":", "").casefold() == expected_serial)
            )
        ]
        if len(candidates) == 1:
            return candidates[0]
        time.sleep(0.2)
    return None


class EsptoolBackend(FlashBackend):
    """esptool.py backend for ESP32 / ESP8266 ``.bin`` firmware.

    UART bridges and USB Serial/JTAG use esptool's automatic reset. USB-OTG
    devices first enter the ROM bootloader through MicroPython and re-enumerate.
    """

    name = "esptool"
    supported_ports = frozenset({"esp32", "esp8266"})
    supported_formats = (".bin",)
    supported_platforms = frozenset({Platform.LINUX, Platform.WINDOWS, Platform.MACOS, Platform.WSL2})
    requires_bootloader = False
    priority = 10

    def flash(self, ctx: FlashContext) -> FlashResult:
        from esptool.loader import ESPLoader

        from mpflash.flash.builtins.esp import _chip_params, flash_esp

        native_s3 = ctx.mcu.vid == _ESPRESSIF_USB_VID and _chip_params(ctx.mcu.cpu)[0] == "esp32s3"
        usb_bootloader = native_s3 and ctx.mcu.pid == ESPLoader.USB_JTAG_SERIAL_PID
        bootloader = ctx.bootloader or BootloaderMethod.AUTO
        if ctx.mcu.vid == _ESPRESSIF_USB_VID and ctx.mcu.pid != ESPLoader.USB_JTAG_SERIAL_PID and bootloader != BootloaderMethod.NONE:
            services = ctx.services or default_services
            previous = _serial_devices()
            serial_number = ctx.mcu.serial_number if native_s3 else None
            if native_s3 and not serial_number:
                return FlashResult(
                    success=False,
                    backend=self.name,
                    message=f"Cannot identify the selected ESP32-S3 USB serial on {ctx.mcu.serialport}",
                )
            if not services.enter_bootloader(
                ctx.mcu,
                bootloader,
                wait_after=0,
                backend=self,
            ):
                return FlashResult(
                    success=False,
                    backend=self.name,
                    message=f"Failed to enter the ROM bootloader on {ctx.mcu.serialport}",
                )
            bootloader_port = _wait_for_native_usb_bootloader(previous, serial_number=serial_number)
            if bootloader_port is None:
                return FlashResult(
                    success=False,
                    backend=self.name,
                    message="Could not identify the re-enumerated Espressif USB bootloader",
                )
            ctx.mcu.serialport = bootloader_port
            usb_bootloader = native_s3

        # Pull only the keys the esp backend understands from options to avoid
        # smuggling unrelated kwargs through.
        passthrough: dict[str, Any] = {
            k: ctx.options[k]
            for k in (
                "flash_mode",
                "flash_size",
                "retry_on_error",
                "retry_baud",
                "retry_flash_mode",
            )
            if k in ctx.options
        }
        if usb_bootloader:
            passthrough["usb_bootloader"] = True
        updated = flash_esp(ctx.mcu, fw_file=ctx.fw_file, erase=ctx.erase, **passthrough)
        return FlashResult(
            success=updated is not None,
            mcu=updated,
            backend=self.name,
        )


register(EsptoolBackend())
