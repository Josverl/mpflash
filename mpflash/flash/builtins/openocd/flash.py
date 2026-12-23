"""Flash a board from a MicroPython release package with Infineon OpenOCD.

The package from micropython.org is a ``.zip`` holding the firmware ``.hex``, a flash loader
(``.FLM``, e.g. ``PSE84_SMIF.FLM`` for PSOC Edge) and a ``.cfg`` with the external memory layout.
The chip description (``target/infineon/*.cfg``) and the KitProg3 probe configuration come
from the OpenOCD installation itself. Boards are listed in :mod:`.targets`.
"""

from __future__ import annotations

import re
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from mpflash.errors import MPFlashError
from mpflash.logger import log

from .download import ensure_openocd
from .runner import ProbeAccessError, run_openocd, scripts_dir
from .targets import PORT_TARGETS, target_for_board
from .udev import offer_install

if TYPE_CHECKING:
    from mpflash.remote_board import MPFRemoteBoard

ADAPTER_SPEED_KHZ = 12000
_SERIAL_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass(frozen=True)
class FirmwarePackage:
    """Files extracted from a firmware release package."""

    hex_file: Path
    flm_file: Path
    cfg_dir: Path


@contextmanager
def extracted_package(zip_path: Path) -> Iterator[FirmwarePackage]:
    """Extract the ``.hex``, ``.FLM`` and ``.cfg`` files of ``zip_path`` into a temporary directory."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as error:
        raise MPFlashError(f"{zip_path.name} is not a valid firmware package: {error}") from error

    with zf, tempfile.TemporaryDirectory(prefix="mpflash-openocd-") as tmp:
        dest = Path(tmp)
        found: dict[str, list[Path]] = {".hex": [], ".flm": [], ".cfg": []}
        for info in zf.infolist():
            name = Path(info.filename).name  # flatten: never trust archive paths
            suffix = Path(name).suffix.lower()
            if info.is_dir() or suffix not in found:
                continue
            target = dest / name
            with zf.open(info) as src, open(target, "wb") as out:
                out.write(src.read())
            found[suffix].append(target)

        if len(found[".hex"]) != 1 or len(found[".flm"]) != 1 or not found[".cfg"]:
            raise MPFlashError(
                f"{zip_path.name} must contain one .hex, one .FLM and at least one .cfg file "
                f"(found {len(found['.hex'])} .hex, {len(found['.flm'])} .FLM, {len(found['.cfg'])} .cfg)"
            )
        yield FirmwarePackage(found[".hex"][0], found[".flm"][0], dest)


def _tcl_path(path: Path) -> str:
    text = path.as_posix()
    if any(ch in text for ch in "{}"):
        raise MPFlashError(f"Unsupported character in path: {text}")
    return "{" + text + "}"


def build_args(
    package: FirmwarePackage,
    target_cfg: str,
    *,
    scripts: Path | None = None,
    serial: str | None = None,
) -> list[str]:
    """Build the OpenOCD argument list that programs, verifies and resets the board."""
    if not serial or not _SERIAL_RE.fullmatch(serial):
        raise MPFlashError(f"Invalid probe serial number: {serial!r}")

    commands = [
        f"set QSPI_FLASHLOADER {_tcl_path(package.flm_file)}",
        "source [find interface/kitprog3.cfg]",
        f"adapter serial {serial}",
        "transport select swd",
        f"source [find target/infineon/{target_cfg}]",
        "init",
        "reset init",
        f"adapter speed {ADAPTER_SPEED_KHZ}",
        f"flash write_image erase {_tcl_path(package.hex_file)}",
        f"verify_image {_tcl_path(package.hex_file)}",
        "reset run",
        "shutdown",
    ]
    args: list[str] = []
    if scripts:
        args += ["-s", str(scripts)]
    args += ["-s", str(package.cfg_dir)]
    for command in commands:
        args += ["-c", command]
    return args


def flash_openocd(
    mcu: MPFRemoteBoard,
    *,
    fw_file: Path,
    probe_id: str | None = None,
    assume_yes: bool = False,
    erase: bool = False,
    timeout: int = 180,
) -> None:
    """Flash ``fw_file`` (a release ``.zip``) to a board with OpenOCD.

    ``probe_id`` selects the KitProg3 probe; it defaults to the board's USB serial number
    and must be provided if that serial number cannot be determined.
    ``erase`` wipes the filesystem over serial, only after every other check has passed.

    Raises:
        MPFlashError: unknown board, bad package, no OpenOCD, or OpenOCD failure.
    """
    board_id = getattr(mcu, "board_id", "") or mcu.board or ""
    target_cfg = target_for_board(mcu.port, board_id)
    if target_cfg is None:
        supported = ", ".join(sorted(PORT_TARGETS.get(mcu.port, {}))) or "none"
        raise MPFlashError(f"No OpenOCD target known for {board_id or 'unknown board'} on port {mcu.port!r} (supported: {supported})")

    serial = probe_id or getattr(mcu, "usb_serial_number", "")
    if not serial:
        raise MPFlashError(f"Cannot identify the OpenOCD probe for {mcu.serialport}; specify its serial number with --probe.")
    openocd = ensure_openocd(assume_yes=assume_yes)

    log.info(f"Flashing {fw_file.name} to {mcu.board} on {mcu.serialport} using {openocd}")
    with extracted_package(fw_file) as package:
        args = build_args(package, target_cfg, scripts=scripts_dir(openocd), serial=serial)
        # Last step before programming: the erase is destructive and every check above can fail.
        if erase:
            from mpflash.flash.builtins.uf2.erase import erase_filesystem

            if not erase_filesystem(mcu):
                log.warning(f"Could not erase the filesystem on {mcu.serialport} over serial; continuing without erase")
        try:
            run_openocd(openocd, args, timeout=timeout)
        except ProbeAccessError:
            # Offer to install the udev rule, then retry once; the erase above is not repeated.
            if not offer_install():
                raise
            log.info("Retrying with the udev rule installed; if this fails, unplug and reconnect the board.")
            run_openocd(openocd, args, timeout=timeout)
    log.info("Done flashing, board has been reset ...")
