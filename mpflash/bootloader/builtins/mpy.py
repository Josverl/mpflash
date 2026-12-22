# SPDX-License-Identifier: MIT
"""Enter bootloader via MicroPython."""

from __future__ import annotations

from mpflash.bootloader.base import BootloaderActivator
from mpflash.bootloader.registry import register
from mpflash.logger import log
from mpflash.remote_board import MPFRemoteBoard


def enter_bootloader_mpy(mcu: MPFRemoteBoard, timeout: int = 10):
    """Enter the bootloader mode for the board using mpremote and micropython on the board."""
    from mpflash.flash.builtins.esp import _chip_params

    if mcu.vid == 0x303A and mcu.pid != 0x1001 and _chip_params(mcu.cpu)[0] == "esp32s3":
        log.info(f"Detaching ESP32-S3 TinyUSB before bootloader entry on {mcu.serialport}")
        # Close the host transport before detaching, then allow USB disconnect to reach the host.
        script = (
            "import machine, time; time.sleep_ms(500); "
            "u=machine.USBDevice(); u.builtin_driver=u.BUILTIN_DEFAULT; "
            "u.active(True); u.active(False); time.sleep_ms(200); machine.bootloader()"
        )
        rc, _ = mcu.run_command(["exec", "--no-follow", script], timeout=timeout, soft_reset=True)
        if rc != 0:
            log.error(f"ESP32-S3 USB detach/bootloader command failed on {mcu.serialport}")
        return rc == 0

    log.info(f"Attempting bootloader on {mcu.serialport} using 'mpremote bootloader'")
    mcu.run_command("bootloader", timeout=timeout)
    # todo: check if mpremote command was successful
    return True


class MicroPythonActivator(BootloaderActivator):
    """Send ``machine.bootloader()`` via mpremote."""

    name = "mpy"

    def activate(self, mcu: MPFRemoteBoard, *, timeout: int = 10) -> bool:
        return enter_bootloader_mpy(mcu, timeout=timeout)


register(MicroPythonActivator())
