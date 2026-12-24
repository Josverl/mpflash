import fnmatch
import glob
import os
import platform
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Union

from serial.tools import list_ports
from serial.tools.list_ports_common import ListPortInfo

from .logger import log

PORT_FWTYPES = {
    "stm32": [".dfu", ".bin"],  # , ".hex"],  # .dfu for pydfu.py, .bin also supported; .hex for pyOCD
    "esp32": [".bin"],
    "esp8266": [".bin"],
    "rp2": [".uf2"],
    "samd": [".uf2"],
    "psoc-edge": [".zip"],  # .hex + .cfg + .FLM package, flashed with Infineon OpenOCD
    # below this not yet implemented / tested
    "mimxrt": [".hex"],
    "nrf": [".uf2"],
    "renesas-ra": [".hex"],
}

UF2_PORTS = [port for port, exts in PORT_FWTYPES.items() if ".uf2" in exts]
SA_PORTS = {"windows", "unix", "webassembly"}
"""Stand alone ports that  have no boards, just variants"""


@dataclass
class Params:
    """Common parameters for downloading and flashing firmware"""

    ports: list[str] = field(default_factory=list)
    boards: list[str] = field(default_factory=list)
    variant: str = ""
    versions: list[str] = field(default_factory=list)
    serial: list[str] = field(default_factory=list)
    ignore: list[str] = field(default_factory=list)
    bluetooth: bool = False
    force: bool = False


@dataclass
class DownloadParams(Params):
    """Parameters for downloading firmware"""

    clean: bool = False
    destination: Path | None = None


class BootloaderMethod(Enum):
    AUTO = "auto"
    MANUAL = "manual"
    MPY = "mpy"
    TOUCH_1200 = "touch1200"
    NONE = "none"


class FlashMethod(Enum):
    AUTO = "auto"
    UF2 = "uf2"  # UF2 file copy method
    DFU = "dfu"  # STM32 DFU method
    ESPTOOL = "esptool"  # ESP32/ESP8266 esptool method
    PYOCD = "pyocd"  # SWD/JTAG programming via pyOCD
    OPENOCD = "openocd"  # SWD programming via Infineon OpenOCD (PSOC Edge)


@dataclass
class FlashParams(Params):
    """Parameters for flashing a board"""

    erase: bool = True
    format_fs: bool = False
    bootloader: BootloaderMethod = BootloaderMethod.NONE
    cpu: str = ""
    flash_mode: str = "keep"  # keep, qio, qout, dio, dout
    custom: bool = False
    volumes: list[str] = field(default_factory=list)
    retry_on_error: bool = True
    retry_baud: int = 115_200
    retry_flash_mode: str = "dio"  # qio, qout, dio, dout

    def __post_init__(self):
        if isinstance(self.bootloader, str):
            self.bootloader = BootloaderMethod(self.bootloader)


ParamType = Union[DownloadParams, FlashParams]


def udev_rules_error_message(
    rule_package: str,
    rule_name: str,
    *,
    device_label: str,
    destination_name: str | None = None,
    next_step: str = "Then reconnect the device and try again.",
) -> str:
    """Build a reusable Linux udev permissions help message.

    The rule path is resolved from the installed package when possible so the
    message works for both development checkouts and installed distributions.
    """
    try:
        import importlib.resources

        rules_path = str(importlib.resources.files(rule_package).joinpath(rule_name))
    except Exception:
        rules_path = f"<installed package>/{rule_name}"

    target_name = destination_name or rule_name
    return (
        f"Insufficient permissions to access {device_label}.\n\n"
        f"Install the udev rule:\n\n"
        f"sudo cp {rules_path} /etc/udev/rules.d/{target_name}\n"
        f"sudo udevadm control --reload-rules && sudo udevadm trigger\n\n"
        f"{next_step}"
    )


def filtered_comports(
    ignore: list[str] | None = None,
    include: list[str] | None = None,
    bluetooth: bool = False,
) -> list[str]:
    """
    Get a list of filtered comports using the include and ignore lists.
    both can be globs (e.g. COM*) or exact port names (e.g. COM1)
    """
    return [p.device for p in filtered_portinfos(ignore, include, bluetooth)]


def filtered_portinfos(
    ignore: list[str] | None = None,
    include: list[str] | None = None,
    bluetooth: bool = False,
) -> list[ListPortInfo]:  # sourcery skip: assign-if-exp
    """
    Get a list of filtered comports using the include and ignore lists.
    both can be globs (e.g. COM*) or exact port names (e.g. COM1)
    """
    log.trace(f"filtered_portinfos: {ignore=}, {include=}, {bluetooth=}")
    if not ignore:
        ignore = []
    elif not isinstance(ignore, list):  # type: ignore
        ignore = list(ignore)
    if not include:
        include = ["*"]
    elif not isinstance(include, list):  # type: ignore
        include = list(include)

    if ignore == [] and platform.system() == "Darwin":
        # By default ignore some of the irrelevant ports on macOS
        ignore = [
            "/dev/*.debug-console",
        ]

    # remove ports that are to be ignored
    log.trace(f"{include=}, {ignore=}, {bluetooth=}")

    comports = [p for p in list_ports.comports() if not any(fnmatch.fnmatch(p.device, i) for i in ignore)]

    if platform.system() == "Linux":
        # use p.location to filter out the bogus ports on newer Linux kernels
        # filter out the bogus ports on newer Linux kernels
        comports = [p for p in comports if p.location]

    log.trace(f"comports: {[p.device for p in comports]}")
    # remove bluetooth ports

    if include != ["*"]:
        # if there are explicit ports to include, add them to the list
        explicit = [p for p in list_ports.comports() if any(fnmatch.fnmatch(p.device, i) for i in include)]
        if platform.system() == "Linux":
            # Pseudo-terminals and some device aliases are not enumerated by pySerial.
            devices = {p.device for p in explicit}
            for name in include:
                if name.startswith("/dev/") and not glob.has_magic(name) and name not in devices:
                    explicit.append(ListPortInfo(name, skip_link_detection=True))
                    devices.add(name)
        log.trace(f"explicit: {[p.device for p in explicit]}")
        if ignore == []:
            # if nothing to ignore, just use the explicit list as a sinple sane default
            comports = explicit
        else:
            # if there are ports to ignore, add the explicit list to the filtered list
            comports = list(set(explicit) | set(comports))
    if platform.system() == "Darwin":
        # Failsafe: filter out debug-console ports
        comports = [p for p in comports if not p.description.endswith(".debug-console")]

    if not bluetooth:
        # filter out bluetooth ports
        comports = [p for p in comports if "bluetooth" not in p.description.lower()]
        comports = [p for p in comports if "BTHENUM" not in p.hwid]
        if platform.system() == "Darwin":
            comports = [p for p in comports if ".Bluetooth" not in p.device]
            # filter out ports with no hwid
            comports = [p for p in comports if p.hwid != "n/a"]
    log.debug(f"filtered_comports: {[p.device for p in comports]}")
    # sort
    if platform.system() == "Windows":
        # Windows sort of comports by number - but fallback to device name
        return sorted(
            comports,
            key=lambda x: int(x.device.split()[0][3:]) if x.device.split()[0][3:].isdigit() else x,
        )
    # sort by device name
    return sorted(comports, key=lambda x: x.device)


def find_serial_by_path(target_port: str):
    """Find the symbolic link path of a serial port by its device path."""
    # sourcery skip: use-next

    if platform.system() == "Windows":
        return None
    # List all available serial ports
    available_ports = list_ports.comports()
    # Filter to get the device path of the target port
    target_device_path = None
    for port in available_ports:
        if port.device == target_port:
            target_device_path = port.device
            break

    if not target_device_path:
        return None  # Target port not found among available ports

    # Search for all symbolic links in /dev/serial/by-path/
    for symlink in glob.glob("/dev/serial/by-path/*"):
        # Resolve the symbolic link to its target
        if os.path.realpath(symlink) == target_device_path:
            return symlink  # Return the matching symlink path

    return None  # Return None if no match is found
