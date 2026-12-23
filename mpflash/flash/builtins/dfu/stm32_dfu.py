import platform
from pathlib import Path
from typing import Optional

from loguru import logger as log
from mpflash.common import udev_rules_error_message
from mpflash.remote_board import MPFRemoteBoard

# Module-level cached backend for Windows libusb
_libusb_backend = None


def init_libusb_windows():
    """
    Initializes the libusb backend on Windows and caches it module-wide.

    Uses libusb_package, which bundles pre-built libusb shared libraries and
    exposes a ready-to-use pyusb backend, removing the need to locate the DLL.

    Returns:
        The usb backend object if successful, None otherwise.
    """
    global _libusb_backend
    if _libusb_backend is not None:
        return _libusb_backend
    try:
        import libusb_package  # type: ignore
    except ImportError:
        log.error("libusb_package not found, please install it with 'pip install libusb-package'")
        return None

    _libusb_backend = libusb_package.get_libusb1_backend()
    return _libusb_backend


try:
    from mpflash.vendor import pydfu as pydfu
except ImportError:
    pydfu = None


def dfu_init():
    """
    Initializes the DFU (Device Firmware Upgrade) process.

    Returns:
        The usb backend on Windows, or None on other platforms.
    """
    if not pydfu:
        log.error("pydfu not found")
        return None
    if platform.system() == "Windows":
        log.debug("Initializing libusb backend on Windows...")
        return init_libusb_windows()
    return None


def flash_stm32_dfu(
    mcu: MPFRemoteBoard,
    fw_file: Path,
    *,
    erase: bool = True,
    address: int = 0x08000000,
) -> Optional[MPFRemoteBoard]:
    """
    Flashes the STM32 microcontroller using DFU (Device Firmware Upgrade).

    Args:
        mcu (MPFRemoteBoard): The remote board to flash.
        fw_file (Path): The path to the firmware file (.dfu or .bin).
        erase (bool, optional): Whether to erase the memory before flashing. Defaults to True.
        address (int, optional): Target memory address for .bin files. Defaults to 0x08000000.

    Returns:
        Optional[MPFRemoteBoard]: The flashed remote board if successful, None otherwise.
    """
    log.info("Using pydfu to flash STM32 boards")

    if not pydfu:
        log.error("pydfu not found, please install it with 'pip install pydfu' if supported")
        return None

    if not fw_file.exists():
        log.error(f"File {fw_file} not found")
        return None

    if fw_file.suffix not in (".dfu", ".bin"):
        log.error(f"File {fw_file} is not a .dfu or .bin file")
        return None

    backend = dfu_init()
    kwargs: dict[str, object] = {"idVendor": 0x0483, "idProduct": 0xDF11}
    if backend is not None:
        kwargs["backend"] = backend

    import time

    max_wait = 3.0  # seconds
    poll_interval = 0.25
    waited = 0.0
    while True:
        try:
            log.debug(f"Polling for DFU device (waited {waited:.1f}s)...")
            pydfu.list_dfu_devices(**kwargs)
            break  # Device found
        except ValueError as e:
            if waited >= max_wait:
                log.error(
                    udev_rules_error_message(
                        "mpflash.udev_rules",
                        "65-mpflash-stm32-dfu.rules",
                        device_label="STM32 DFU USB devices",
                        next_step="Then replug your STM32 board or re-enter DFU mode.",
                    )
                    + f"\nDetails: {e}"
                )
                return None
            time.sleep(poll_interval)
            waited += poll_interval

    # Needs to be a list of serial ports
    log.debug("Initialize pydfu...")
    pydfu.init(**kwargs)

    if erase:
        log.info("Mass erase...")
        pydfu.mass_erase()

    if fw_file.suffix == ".bin":
        log.debug(f"Read .bin file at address 0x{address:08x}...")
        elements = pydfu.read_bin_file(fw_file, address)
    else:
        log.debug("Read DFU file...")
        elements = pydfu.read_dfu_file(fw_file)
    if not elements:
        log.error("No data in firmware file")
        return None
    log.info("Writing memory...")
    pydfu.write_elements(elements, False, progress=pydfu.cli_progress)

    log.debug("Exiting DFU...")
    pydfu.exit_dfu()
    log.success("Done flashing, resetting the board and wait for it to restart")
    return mcu
