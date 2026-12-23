# SPDX-License-Identifier: MIT

import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import List
from urllib.parse import unquote, urlparse

import rich_click as click
from loguru import logger as log

from mpflash.cli_group import cli
from mpflash.common import UF2_PORTS, BootloaderMethod, FlashMethod, FlashParams, filtered_comports
from mpflash.errors import MPFlashError
from mpflash.versions import clean_version

# #########################################################################################################
# CLI
# #########################################################################################################


@dataclass
class DirectFirmwareInfo:
    firmware_path: Path | None
    source_hint: str
    inferred_port: str
    inferred_board: str
    inferred_variant: str
    cleanup_path: Path | None = None


DOWNLOAD_CHUNK_SIZE = 64 * 1024
DOWNLOAD_TIMEOUT = (10, 120)


@cli.command(
    "flash",
    short_help="Flash one or all connected MicroPython boards with a specific firmware and version.",
)
@click.option(
    "--version",
    "-v",
    "version",  # single version
    default=None,
    multiple=False,
    show_default=False,
    help="The version of MicroPython to flash. Defaults to 'stable', or 'preview' with --build",
    metavar="SEMVER, 'stable', 'preview' or '?'",
)
@click.option(
    "--serial",
    "--serial-port",
    "-s",
    "serial",
    default=["*"],
    multiple=True,
    show_default=True,
    help="Which serial port(s) (or globs) to flash",
    metavar="SERIALPORT",
)
@click.option(
    "--volume",
    "volumes",
    multiple=True,
    default=[],
    show_default=True,
    help="Mounted UF2 boot volume path(s), e.g. D:\\, d:\\, or /Volumes/RPI-RP2 (Windows backslashes accepted)",
    metavar="PATH",
)
@click.option(
    "--ignore",
    "-i",
    is_eager=True,
    help="Serial port(s) to ignore. Defaults to MPFLASH_IGNORE.",
    multiple=True,
    default=[],
    envvar="MPFLASH_IGNORE",
    show_default=True,
    metavar="SERIALPORT",
)
@click.option(
    "--bluetooth/--no-bluetooth",
    "--bt/--no-bt",
    is_flag=True,
    default=False,
    show_default=True,
    help="""Include bluetooth ports in the list""",
)
@click.option(
    "--port",
    "-p",
    "ports",
    help="The MicroPython port to flash",
    metavar="PORT",
    default=[],
    multiple=True,
)
@click.option(
    "--board",
    "-b",
    "board",  # single board
    multiple=False,
    help="The MicroPython board ID to flash. If not specified will try to read the BOARD_ID from the connected MCU.",
    metavar="BOARD_ID or ?",
)
@click.option(
    "--variant",
    "--var",
    "variant",  # single board
    multiple=False,
    help="The board VARIANT to flash or '-'. If not specified will try to read the variant from the connected MCU.",
    metavar="VARIANT",
)
@click.option(
    "--cpu",
    "--chip",
    "cpu",
    help="The CPU type to flash. If not specified will try to read the CPU from the connected MCU.",
    metavar="CPU",
)
@click.option(
    "--erase/--no-erase",
    default=False,
    show_default=True,
    help="""Erase flash before writing new firmware.""",
)
@click.option(
    "--format/--no-format",
    "format_fs",
    default=False,
    show_default=True,
    help="""Reformat the board's filesystem after flashing (erases all files).""",
)
@click.option(
    "--bootloader",
    "--bl",
    "bootloader",
    type=click.Choice([e.value for e in BootloaderMethod]),
    default="auto",
    show_default=True,
    help="""How to enter the (MicroPython) bootloader before flashing.""",
)
@click.option(
    "--method",
    "--flash-method",
    "flash_method",
    type=click.Choice([e.value for e in FlashMethod]),
    default="auto",
    show_default=True,
    help="""Flash programming method. 'auto' selects the best compatible backend. Use 'pyocd' for SWD/JTAG programming via debug probe, 'openocd' for PSOC Edge.""",
)
@click.option(
    "--probe",
    "--probe-id",  # Keep as alias for backwards compatibility
    "probe_id",
    help="""Specific probe ID to use (pyOCD partial match, or OpenOCD adapter serial). Required when multiple probes are connected.""",
    metavar="PROBE_ID",
)
@click.option(
    "--auto-install-packs/--no-auto-install-packs",
    default=True,
    help="""Automatically install CMSIS packs for missing pyOCD targets. Default: enabled.""",
)
@click.option(
    "--target",
    "pyocd_target",
    default=None,
    help="""Explicit pyOCD target override (for --method pyocd), e.g. rp2040 or r7fa4m1ab.""",
    metavar="PYOCD_TARGET",
)
@click.option(
    "--file",
    "-f",
    "firmware_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    show_default=False,
    help="Flash directly from a local firmware file; infer the board from its filename or build path when possible.",
    metavar="FIRMWARE_FILE",
)
@click.option(
    "--url",
    "-u",
    "firmware_url",
    default="",
    show_default=False,
    help="Flash directly from a firmware URL.",
    metavar="URL",
)
@click.option(
    "--force",
    "-F",
    default=False,
    is_flag=True,
    show_default=True,
    help="""Force download of firmware even if it already exists (no short flag; -f is used by --file).""",
)
@click.option(
    "--build",
    default=False,
    is_flag=True,
    help="""Build MicroPython firmware locally using mpbuild before flashing. Generates all formats (.dfu, .hex, .bin, .elf). Requires Docker.""",
)
@click.option(
    "--clean",
    default=False,
    is_flag=True,
    help="""When used with --build, run 'mpbuild clean' for the selected board before building.""",
)
@click.option(
    "--flash_mode",
    "--fm",
    type=click.Choice(["keep", "qio", "qout", "dio", "dout"]),
    default="keep",
    show_default=True,
    help="""Flash mode for ESP boards. (default: keep)""",
)
@click.option(
    "--retry/--no-retry",
    "retry_on_error",
    default=True,
    show_default=True,
    help="""Retry with lower baud rate and different flash mode on failure (ESP boards only).""",
)
@click.option(
    "--retry-baud",
    "retry_baud",
    type=int,
    default=115_200,
    show_default=True,
    help="""Baud rate used for the retry attempt (ESP boards only).""",
)
@click.option(
    "--retry-flash-mode",
    "--rfm",
    "retry_flash_mode",
    type=click.Choice(["qio", "qout", "dio", "dout"]),
    default="dio",
    show_default=True,
    help="""Flash mode used for the retry attempt (ESP boards only).""",
)
@click.option(
    "--yes",
    "-y",
    "assume_yes",
    default=False,
    is_flag=True,
    help="""Do not ask before downloading a required flash tool (e.g. Infineon OpenOCD).""",
)
@click.option(
    "--custom",
    "-c",
    default=False,
    is_flag=True,
    show_default=True,
    help="""Flash a custom firmware""",
)
@click.pass_context
def cli_flash_board(ctx: click.Context, **kwargs) -> int:
    import mpflash.download.jid as jid
    import mpflash.mpboard_id as mpboard_id
    from mpflash.ask_input import ask_missing_params
    from mpflash.connected import connected_ports_boards_variants
    from mpflash.db.models import Board
    from mpflash.flash import flash_tasks
    from mpflash.flash.worklist import FlashTask, FlashTaskList, create_worklist
    from mpflash.list import show_mcus
    from mpflash.remote_board import MPFRemoteBoard

    def _create_worklist_or_fail(*create_args, **create_kwargs) -> FlashTaskList:
        """Create a worklist and raise a user-friendly CLI error on invalid input."""
        try:
            return create_worklist(*create_args, **create_kwargs)
        except ValueError as exc:
            raise click.UsageError(
                "Invalid flash option combination. "
                f"{exc}. "
                "Try specifying both --board and --serial, or use '--serial *' to auto-detect ports."
            ) from None

    def _split_board_variant(board_id: str, port: str = "") -> tuple[str, str]:
        """Split ESP32 board IDs into their base board and variant."""
        if port != "esp32" or "-" not in board_id:
            return board_id, ""
        board, variant = board_id.split("-", 1)
        return board, variant

    def _infer_port_board_variant(source_hint: str, selected_ports: list[str], infer_board: bool) -> tuple[str, str, str]:
        """Infer port, board, and variant from a firmware path or URL."""
        from mpflash.custom.naming import port_and_boardid_from_path
        from mpflash.mpboard_id.known import board_id_ports

        parsed = urlparse(source_hint)
        path = unquote(parsed.path) if parsed.scheme in {"http", "https"} else source_hint
        normalized = path.replace("\\", "/")

        build_match = re.search(r"/ports/([^/]+)/build-([^/]+)/", normalized, re.IGNORECASE)
        if build_match:
            port = build_match.group(1).lower()
            board, variant = _split_board_variant(build_match.group(2), port=port)
            return port, board, variant

        firmware_path = Path(normalized)
        detected_port, _ = port_and_boardid_from_path(firmware_path)
        if not infer_board:
            return detected_port or "", "", ""
        stem = re.sub(r"-(?:\d{8}(?:-|$)|v\d+\.\d+).*", "", firmware_path.stem, flags=re.IGNORECASE)
        matches = board_id_ports(stem)
        if selected_ports:
            matches = {(board_id, port) for board_id, port in matches if port in selected_ports}
        if len(matches) == 1:
            board_id, port = matches.pop()
            board, variant = _split_board_variant(board_id, port=port)
            return port, board, variant
        return detected_port or "", "", ""

    def _download_firmware_url(url: str) -> Path:
        """Download a URL to a temporary firmware file."""
        import requests

        suffix = Path(unquote(urlparse(url).path)).suffix or ".bin"
        temp_path: Path | None = None
        try:
            with NamedTemporaryFile(prefix="mpflash-fw-", suffix=suffix, delete=False) as temp_file:
                temp_path = Path(temp_file.name)
                response = requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT)
                response.raise_for_status()
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_SIZE):
                    if chunk:
                        temp_file.write(chunk)
            return temp_path
        except Exception as exc:
            if temp_path and temp_path.exists():
                temp_path.unlink(missing_ok=True)
            if isinstance(exc, requests.RequestException):
                raise click.UsageError(f"Failed to download firmware from URL: {exc}") from None
            raise

    def _prepare_direct_firmware(path: Path | None, url: str, selected_ports: list[str], infer_board: bool) -> DirectFirmwareInfo | None:
        """Validate a direct firmware source and infer its board metadata."""
        if not path and not url:
            return None
        if path and url:
            raise click.UsageError("Use either --file or --url, not both.")
        if path:
            firmware_path = path.expanduser().resolve()
            if not firmware_path.is_file():
                raise click.UsageError(f"Firmware file not found: {firmware_path}")
            source_hint = path.expanduser().absolute().as_posix()
            inferred_port, inferred_board, inferred_variant = _infer_port_board_variant(source_hint, selected_ports, infer_board)
            return DirectFirmwareInfo(firmware_path, source_hint, inferred_port, inferred_board, inferred_variant)

        if urlparse(url).scheme not in {"http", "https"}:
            raise click.UsageError("Invalid --url. Only http:// or https:// URLs are supported.")
        inferred_port, inferred_board, inferred_variant = _infer_port_board_variant(url, selected_ports, infer_board)
        return DirectFirmwareInfo(None, url, inferred_port, inferred_board, inferred_variant)

    def _attach_direct_firmware(
        tasks: FlashTaskList,
        firmware_path: Path,
        source: str,
        version: str,
        *,
        fallback_port: str = "",
        fallback_board: str = "",
        fallback_cpu: str = "",
    ) -> None:
        """Attach a direct firmware file to each flash task."""
        from mpflash.db.models import Firmware

        for task in tasks:
            if fallback_port and not task.board.port:
                task.board.port = fallback_port
            if fallback_board and not task.board.board_id:
                task.board.board_id = fallback_board
            if fallback_cpu and not task.board.cpu:
                task.board.cpu = fallback_cpu

            board_id = task.board.board_id or task.board.board or fallback_board or firmware_path.stem
            task.firmware = Firmware(
                board_id=board_id,
                version=version,
                port=task.board.port or fallback_port,
                firmware_file=firmware_path.as_posix(),
                source=source,
            )

    def _create_direct_firmware_tasks(params: FlashParams, detected_boards: list[MPFRemoteBoard]) -> FlashTaskList:
        """Create tasks for direct firmware without requiring a board database entry."""
        from fnmatch import fnmatch

        comports = filtered_comports(
            ignore=params.ignore,
            include=params.serial,
            bluetooth=params.bluetooth,
        )
        comports = [
            serial
            for serial in comports
            if any(fnmatch(serial, pattern) for pattern in (params.serial or ["*"]))
            and not any(fnmatch(serial, pattern) for pattern in params.ignore)
        ]
        if not comports:
            serial_filter = ", ".join(params.serial)
            raise click.UsageError(f"No serial ports matched: {serial_filter}. Check the port name, or use '--serial *' to auto-detect.")

        by_serial = {board.serialport: board for board in detected_boards}
        tasks: FlashTaskList = []

        for serial in comports:
            board = by_serial.get(serial) or MPFRemoteBoard(serial)
            if params.ports and not board.port:
                board.port = params.ports[0]
            if params.boards and params.boards[0] != "?" and not board.board_id:
                board.board_id = f"{params.boards[0]}-{params.variant}" if params.variant else params.boards[0]
            tasks.append(FlashTask(board=board, firmware=None))
        return tasks

    def _direct_board_metadata(params: FlashParams) -> Board | None:
        if not params.boards or params.boards[0] in {"?", "*"}:
            return None
        board_id = params.boards[0]
        if params.variant and params.variant not in {"?", "-"}:
            board_id = f"{board_id}-{params.variant}"
        try:
            info = mpboard_id.find_known_board(board_id, port=params.ports[0] if params.ports else "")
        except MPFlashError:
            log.debug(f"No catalog metadata for direct firmware board {board_id}")
            return None
        if params.ports and info.port not in params.ports:
            return None
        return info

    def _apply_direct_board_metadata(tasks: FlashTaskList, params: FlashParams, info: Board | None) -> None:
        for task in tasks:
            board = task.board
            if params.ports:
                board.port = params.ports[0]
            elif info and not board.port:
                board.port = info.port
            if params.cpu:
                board.cpu = params.cpu
            elif info and not board.cpu:
                board.cpu = info.mcu
            if info and not board.description:
                board.description = info.description

    firmware_file = kwargs.pop("firmware_file", None)
    firmware_url = kwargs.pop("firmware_url", "")

    # Track whether the board was explicitly provided on CLI.
    # This prevents mixed auto-detected board/variant state from multiple
    # connected devices when only --serial was specified.
    board_specified = kwargs.get("board") is not None

    # Extract mpbuild options early so default version can depend on --build.
    build_firmware = kwargs.pop("build", False)
    clean_build = kwargs.pop("clean", False)

    # version to versions, board to boards
    requested_version = kwargs.pop("version")
    if requested_version is None:
        requested_version = "preview" if build_firmware else "stable"
    kwargs["versions"] = [requested_version]
    if kwargs["board"] is None:
        kwargs["boards"] = []
        kwargs.pop("board")
    else:
        kwargs["boards"] = [kwargs.pop("board")]

    # Convert flash_method to method and convert to enum
    flash_method_str = kwargs.pop("flash_method", "auto")
    flash_method = FlashMethod(flash_method_str)

    # Extract pyOCD options
    probe_id = kwargs.pop("probe_id", None)
    auto_install_packs = kwargs.pop("auto_install_packs", True)
    pyocd_target = kwargs.pop("pyocd_target", None)
    assume_yes = kwargs.pop("assume_yes", False)

    params = FlashParams(**kwargs)
    params.versions = list(params.versions)
    params.ports = list(params.ports)
    params.boards = list(params.boards)
    params.serial = list(params.serial)
    params.ignore = list(params.ignore)
    params.volumes = list(params.volumes)
    params.bootloader = BootloaderMethod(params.bootloader)
    direct_firmware = _prepare_direct_firmware(firmware_file, firmware_url, params.ports, not params.boards)
    if direct_firmware:
        params.custom = True
        if not params.boards:
            if not direct_firmware.inferred_board or (params.ports and direct_firmware.inferred_port not in params.ports):
                params.boards = ["?"]
            else:
                params.boards = [direct_firmware.inferred_board]
                if direct_firmware.inferred_variant and not params.variant:
                    params.variant = direct_firmware.inferred_variant
                detected_id = direct_firmware.inferred_board
                if direct_firmware.inferred_variant:
                    detected_id += f"-{direct_firmware.inferred_variant}"
                log.info(f"Detected board ID {detected_id} from firmware path")
    reflash_commands: List[str] = []

    # --erase and --format are mutually exclusive; only one makes sense at a time.
    if params.erase and params.format_fs:
        raise click.UsageError("--erase and --format cannot be used together; specify only one.")

    # make it simple for the user to flash one board by asking for the serial port if not specified
    if params.boards == ["?"] or params.serial == "?":  #  or params.variant == "?":
        if not direct_firmware or params.serial == "?":
            params.serial = ["?"]
        # if params.variant == "?":
        #     params.boards = ["?"]  # trigger full interactive board+variant flow
        if params.boards == ["*"]:
            # No bard specified
            params.boards = ["?"]

    # Detect connected boards if not specified,
    # and ask for input if boards cannot be detected
    all_boards: list[MPFRemoteBoard] = []
    if not params.boards and not direct_firmware:
        # nothing specified - detect connected boards
        # Respect an explicit --serial filter instead of scanning all ports.
        include_ports = params.serial if params.serial != ["*"] else params.ports
        params.ports, params.boards, variants, all_boards = connected_ports_boards_variants(
            include=include_ports,
            ignore=params.ignore,
            bluetooth=params.bluetooth,
        )
        # Do not auto-pick a variant from a set of connected boards; this can
        # leak a variant from another attached device (e.g. ESP32 SPIRAM).
        if params.boards == []:
            # No MicroPython boards detected, but it could be unflashed or in bootloader mode
            # Ask for serial port and board_id to flash
            params.serial = ["?"]
            params.boards = ["?"]
            # assume manual mode if no board is detected
            params.bootloader = BootloaderMethod("manual")
    elif params.boards:
        mpboard_id.resolve_board_ids(params)

    direct_board_info = _direct_board_metadata(params) if direct_firmware else None
    if direct_firmware and not params.ports:
        direct_port = direct_board_info.port if direct_board_info and direct_board_info.port else direct_firmware.inferred_port
        if direct_port:
            params.ports = [direct_port]

    # If detection failed and the board is selected interactively, treat that
    # selection as an explicit manual target. Do not probe the same device
    # again after the user supplied its board and port.
    board_selected_interactively = params.boards == ["?"]

    # Ask for missing input if needed
    if direct_firmware:
        selected_params = ask_missing_params(
            params,
            ask_board=params.boards == ["?"] or params.variant == "?",
            ask_for_port=not params.ports,
            use_existing_port=True,
        )
    else:
        selected_params = ask_missing_params(params)
    if not selected_params:  # Cancelled by user
        ctx.exit(2)
    assert isinstance(selected_params, FlashParams)
    params = selected_params
    board_specified = board_specified or board_selected_interactively
    if direct_firmware:
        direct_board_info = _direct_board_metadata(params)

    if len(params.versions) > 1:
        log.error(f"Only one version can be flashed at a time, not {params.versions}")
        raise MPFlashError("Only one version can be flashed at a time")

    params.versions = [clean_version(v) for v in params.versions]

    # Handle --build flag: build firmware locally before flashing
    if build_firmware:
        from mpflash.build import (
            build_firmware as build_fw,
        )
        from mpflash.build import (
            clean_firmware,
            detect_port_from_board_id,
            get_build_unavailable_reason,
            get_port_preferred_suffixes,
            import_firmware_to_database,
            is_build_available,
        )

        if not is_build_available():
            reason = get_build_unavailable_reason()
            log.error(f"Build functionality not available: {reason}")
            return 1

        # Build firmware for each requested board
        for board_id in params.boards:
            full_board_id = f"{board_id}-{params.variant}" if params.variant else board_id
            version = params.versions[0] if params.versions else "latest"
            board_port = params.ports[0] if params.ports else detect_port_from_board_id(full_board_id)

            try:
                if clean_build:
                    clean_firmware(full_board_id)
                log.info(f"Building firmware for {full_board_id} version {version}")
                preferred_suffixes = set()
                if flash_method == FlashMethod.ESPTOOL:
                    preferred_suffixes = {".bin"}
                elif flash_method == FlashMethod.UF2:
                    preferred_suffixes = {".uf2"}
                elif flash_method == FlashMethod.DFU:
                    preferred_suffixes = {".dfu", ".bin"}
                elif flash_method == FlashMethod.PYOCD:
                    preferred_suffixes = {".bin", ".hex", ".elf", ".axf"}
                elif board_port:
                    preferred_suffixes = get_port_preferred_suffixes(board_port)

                firmware_files = build_fw(
                    full_board_id,
                    version,
                    force=True,
                    preferred_suffixes=preferred_suffixes or None,
                )

                # Import built firmware files into mpflash database
                if firmware_files:
                    imported_count = import_firmware_to_database(
                        firmware_files,
                        full_board_id,
                        version,
                        port=board_port,
                    )
                    log.info(f"Imported {imported_count} firmware files into database")
                    reflash_commands.append(f"mpflash flash --board {full_board_id} --version {version}")
                else:
                    log.warning(f"No firmware files generated for {full_board_id}")

            except Exception as e:
                log.error(f"Build failed for {full_board_id}: {e}")
                return 1
    elif clean_build:
        log.warning("--clean only applies when --build is enabled; ignoring --clean")

    tasks = []

    # Normalize volume paths: accept both Windows backslashes and POSIX forward slashes
    if params.volumes:
        params.volumes = [str(Path(v)) for v in params.volumes]

    if direct_firmware and not params.volumes:
        tasks = _create_direct_firmware_tasks(params, all_boards)
        _apply_direct_board_metadata(tasks, params, direct_board_info)
    elif params.volumes:
        # Explicit UF2 mount path(s) for boards already in bootloader mode.
        if not params.boards:
            raise click.UsageError("--volume requires --board so firmware can be selected")
        board_id = f"{params.boards[0]}-{params.variant}" if params.variant else params.boards[0]
        tasks = _create_worklist_or_fail(
            params.versions[0],
            serial_ports=params.volumes,
            board_id=board_id,
            custom_firmware=params.custom,
            port=params.ports[0] if params.ports else None,
            cpu=params.cpu,
        )
        if direct_firmware:
            _apply_direct_board_metadata(tasks, params, direct_board_info)
        if any(task.board.port not in UF2_PORTS for task in tasks):
            raise click.UsageError(f"--volume is only supported for UF2-capable ports ({', '.join(sorted(UF2_PORTS))})")
    elif len(params.versions) == 1 and len(params.boards) == 1 and params.serial == ["*"]:
        # One or more serial ports including the board / variant (auto-detect ports)
        comports = filtered_comports(
            ignore=params.ignore,
            include=params.serial,
            bluetooth=params.bluetooth,
        )
        board_id = f"{params.boards[0]}-{params.variant}" if params.variant else params.boards[0]
        log.info(f"Flashing {board_id} {params.versions[0]} to {len(comports)} serial ports")
        log.info(f"Target ports: {', '.join(comports)}")
        tasks = _create_worklist_or_fail(
            params.versions[0],
            serial_ports=comports,
            board_id=board_id,
            custom_firmware=params.custom,
            port=params.ports[0] if params.ports else None,
            cpu=params.cpu,
        )
    elif params.serial == ["*"] and params.boards:
        # Auto mode on detected boards with optional include/ignore filtering
        if not all_boards:
            log.trace("No boards detected yet, scanning for connected boards")
            _, _, _, all_boards = connected_ports_boards_variants(include=params.ports, ignore=params.ignore)
        if params.variant:
            for b in all_boards:
                b.variant = params.variant if (params.variant.lower() not in {"-", "none"}) else ""
        tasks = _create_worklist_or_fail(
            params.versions[0],
            connected_comports=all_boards,
            include_ports=params.serial,
            ignore_ports=params.ignore,
        )
    elif params.versions[0] and params.serial and not board_specified and all_boards:
        # Serial port(s) were explicitly provided, but board_id was not.
        # Build tasks from per-port auto-detection to avoid cross-device board/variant mixing.
        # IMPORTANT: honor explicit serial targets exactly. Do not broaden with
        # include/ignore set logic, otherwise unrelated attached boards can leak
        # into this run.
        # Exclude wildcard and interactive sentinel values. Passing "?" through
        # to pyserial's list_ports.grep() causes a regex parse error.
        specified = [p for p in params.serial if p and p not in {"*", "?"}]
        ignored = set(params.ignore or [])
        comports = [p for p in specified if p not in ignored]
        if not comports:
            serial_filter = ", ".join(params.serial)
            raise click.UsageError(f"No serial ports matched: {serial_filter}. Check the port name, or use '--serial *' to auto-detect.")
        connected_comports = [MPFRemoteBoard(port, update=True) for port in comports]
        tasks = _create_worklist_or_fail(
            params.versions[0],
            connected_comports=connected_comports,
        )
    elif params.versions[0] and params.boards and params.serial:
        # Manual specification of serial ports + board
        comports = filtered_comports(
            ignore=params.ignore,
            include=params.serial,
            bluetooth=params.bluetooth,
        )
        if not comports:
            serial_filter = ", ".join(params.serial)
            raise click.UsageError(f"No serial ports matched: {serial_filter}. Check the port name, or use '--serial *' to auto-detect.")
        board_id = f"{params.boards[0]}-{params.variant}" if params.variant else params.boards[0]
        tasks = _create_worklist_or_fail(
            params.versions[0],
            serial_ports=comports,
            board_id=board_id,
            custom_firmware=params.custom,
            port=params.ports[0] if params.ports else None,
            cpu=params.cpu,
        )
    else:
        # Single serial port auto-detection
        connected_comports = [MPFRemoteBoard(params.serial[0])]
        tasks = _create_worklist_or_fail(
            params.versions[0],
            connected_comports=connected_comports,
        )
    try:
        if direct_firmware:
            firmware_path = direct_firmware.firmware_path
            if firmware_path is None:
                firmware_path = _download_firmware_url(direct_firmware.source_hint)
                direct_firmware.firmware_path = firmware_path
                direct_firmware.cleanup_path = firmware_path
            _attach_direct_firmware(
                tasks,
                firmware_path,
                direct_firmware.source_hint,
                params.versions[0],
                fallback_port=params.ports[0] if params.ports else "",
                fallback_board=params.boards[0] if params.boards and params.boards[0] != "?" else "",
                fallback_cpu=params.cpu,
            )
        elif not params.custom:
            jid.ensure_firmware_downloaded_tasks(tasks, version=params.versions[0], force=params.force)

        if direct_firmware and flash_method != FlashMethod.AUTO:
            from mpflash.flash.registry import get_backend

            assert firmware_path is not None
            backend = get_backend(flash_method.value)
            if backend and backend.supported_formats and firmware_path.suffix.lower() not in backend.supported_formats:
                raise click.UsageError(
                    f"Backend {flash_method.value!r} cannot flash the explicitly supplied firmware "
                    f"{firmware_path.name!r}; supported formats: {list(backend.supported_formats)}."
                )

        flashed = flash_tasks(
            tasks,
            params.erase,
            params.bootloader,
            method=flash_method,
            format_fs=params.format_fs,
            probe_id=probe_id,
            auto_install_packs=auto_install_packs,
            target_override=pyocd_target,
            assume_yes=assume_yes,
            flash_mode=params.flash_mode,
            retry_on_error=params.retry_on_error,
            retry_baud=params.retry_baud,
            retry_flash_mode=params.retry_flash_mode,
        )
    finally:
        if direct_firmware and direct_firmware.cleanup_path and direct_firmware.cleanup_path.exists():
            direct_firmware.cleanup_path.unlink(missing_ok=True)

    if flashed:
        log.info(f"Flashed {len(flashed)} boards")
        show_mcus(flashed, title="Updated boards after flashing")
        if build_firmware and reflash_commands:
            click.echo()
            click.echo("To flash this built firmware again without rebuilding:")
            for command in dict.fromkeys(reflash_commands):
                click.echo(f"  {command}")
        ctx.exit(0)
    else:
        log.error("No boards were flashed")
        ctx.exit(1)
