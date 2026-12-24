"""STM32 DFU flash implementation (pydfu).

This is the internal implementation behind
:class:`mpflash.flash.builtins.dfu_backend.DFUBackend`. Public callers should
invoke :func:`mpflash.flash.flash_mcu` with ``method=FlashMethod.DFU`` rather
than importing from here directly.
"""

from pathlib import Path

from loguru import logger as log

from mpflash.remote_board import MPFRemoteBoard

# from .flash_stm32_cube import flash_stm32_cubecli
from .stm32_dfu import dfu_init, flash_stm32_dfu


def flash_stm32(mcu: MPFRemoteBoard, fw_file: Path, *, erase: bool):
    # sourcery skip: lift-return-into-if
    dfu_init()
    if updated := flash_stm32_dfu(mcu, fw_file=fw_file, erase=erase):
        mcu.wait_for_restart()
        log.success(f"Flashed {mcu.board_id} {mcu.version} to {mcu.serialport}.")
    return updated
