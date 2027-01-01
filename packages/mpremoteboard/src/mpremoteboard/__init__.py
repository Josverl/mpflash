"""Core API for discovering and controlling MicroPython boards."""

import ast
import contextlib
import logging
import os
import re
import sys
import tempfile
import textwrap
import time
import warnings
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, ClassVar, Protocol, TypeVar

import serial.tools.list_ports

from .errors import MPRemoteBoardError
from .runner import run

if sys.version_info >= (3, 11):
    import tomllib  # type: ignore
else:
    import tomli as tomllib  # type: ignore

import tomli_w

log = logging.getLogger(__name__)

###############################################################################################
HERE = Path(__file__).parent

OK = 0
ERROR = -1
ON_WSL2: bool = (sys.platform == "linux" and Path("/proc/version").exists() and "microsoft" in Path("/proc/version").read_text().lower())

DEFAULT_TIMEOUT = 4 if ON_WSL2 else 2
# Compiling the info probe on a slow board (ESP8266) takes longer than other commands.
PROBE_TIMEOUT = 5
_T = TypeVar("_T")
###############################################################################################


class _UnsetType:
    pass


_UNSET = _UnsetType()


def _resolve_soft_reset(
    *,
    soft_reset: bool | _UnsetType,
    resume: bool | None | _UnsetType,
) -> bool:
    if not isinstance(resume, _UnsetType):
        if not isinstance(soft_reset, _UnsetType):
            raise TypeError("soft_reset and deprecated resume cannot be used together")
        warnings.warn("resume is deprecated; use soft_reset instead", DeprecationWarning, stacklevel=3)
        return False if resume is None else not resume
    return False if isinstance(soft_reset, _UnsetType) else soft_reset


class _BoardLogger(Protocol):
    def debug(self, message: Any, /) -> None: ...

    def info(self, message: Any, /) -> None: ...

    def warning(self, message: Any, /) -> None: ...

    def error(self, message: Any, /) -> None: ...


class MPRemoteBoard:
    """Raw MicroPython board connection and metadata API.

    Subclasses can configure ``retry_policies`` with operation names mapped to
    ``(attempts, delay_seconds)`` pairs, and override the package-neutral
    resolution and restart hooks. Instances can override the retry policies.
    """

    _logger: ClassVar[_BoardLogger] = log
    retry_policies: ClassVar[dict[str, tuple[int, float]]] = {}
    _restart_probe_exceptions: ClassVar[tuple[type[BaseException], ...]] = (ConnectionError, MPRemoteBoardError)
    _usbipd_executable: str | None = None
    _usbipd_result: bool | None = None

    def __init__(self, serialport: str = "", update: bool = False, *, location: str = "", usbipd: bool = True):
        """
        Initialize MPRemoteBoard object.

        Parameters:
        - serialport (str): The serial port to connect to. Default is an empty string.
        - update (bool): Whether to update the MCU information. Default is False.
        - usbipd (bool): Reattach a missing USB device on WSL2 when available.
        """
        self._log = self._logger
        self._board_id = ""
        self.instance_retry_policies: dict[str, tuple[int, float]] | None = None

        self.serialport: str = serialport
        self.firmware: dict[str, Any] = {}

        self.connected : bool = False
        self.path: Path | None = None
        self.family: str = "unknown"
        self.description: str = ""
        self.version: str = ""
        self.port: str = ""
        self.sys_platform: str = ""
        self.cpu: str = ""
        self.arch: str = ""
        self.mpy: str = ""
        self.build: str = ""
        self.softdevice: str = ""
        self.location: str = location  # USB location
        self.usbipd: bool = usbipd
        self.usb_manufacturer: str = ""
        self.usb_product: str = ""
        self.usb_description: str = ""
        self.usb_serial_number: str = ""
        self.serial_number: str = ""
        self.toml: dict[str, Any] = {}

        # For filesystem paths (UF2 volume paths), skip serial port lookup.
        # On POSIX, Windows-style drive roots like "D:\\" are not recognized
        # as Path.drive, so detect them explicitly.
        path_obj = Path(serialport)
        is_windows_drive_root = bool(re.match(r"^[A-Za-z]:[\\/]*$", serialport))
        if (path_obj.is_absolute() and path_obj.is_dir()) or path_obj.drive or is_windows_drive_root:
            # This is a filesystem path, not a serial port
            self.vid = 0x00
            self.pid = 0x00
        else:
            portinfo = [
                port
                for port in serial.tools.list_ports.grep(re.escape(serialport))
                if os.path.normcase(port.device) == os.path.normcase(serialport)
            ]
            if not portinfo or len(portinfo) != 1:
                self.vid = 0x00
                self.pid = 0x00
            else:
                try:
                    port = portinfo[0]
                    self.vid = port.vid or 0x00
                    self.pid = port.pid or 0x00
                    self.usb_manufacturer = port.manufacturer or ""
                    self.usb_product = port.product or ""
                    self.usb_description = port.description or ""
                    self.usb_serial_number = port.serial_number or ""
                    self.serial_number = port.serial_number or ""
                except Exception:
                    self.vid = 0x00
                    self.pid = 0x00
        if update:
            self.get_mcu_info()

    ###################################
    # board_id := board[-variant]
    @property
    def board_id(self) -> str:
        return self._board_id

    @board_id.setter
    def board_id(self, value: str) -> None:
        self._board_id = value.rstrip("-")

    @property
    def board(self) -> str:
        _board = self._board_id.split("-")[0]
        # Workaround for Pimoroni boards
        if "-" not in self._board_id:
            # match with the regex : (.*)(_\d+MB)$
            match = re.match(r"(.*)_(\d+MB)$", self._board_id)
            if match:
                _board = match.group(1)
        return _board

    @board.setter
    def board(self, value: str) -> None:
        self.board_id = f"{value}-{self.variant}" if self.variant else value

    @property
    def variant(self) -> str:
        _variant = self._board_id.split("-")[1] if "-" in self._board_id else ""
        if not _variant:
            # Workaround for Pimoroni boards
            # match with the regex : (.*)(_\d+MB)$
            match = re.match(r"(.*)_(\d+MB)$", self._board_id)
            if match:
                _variant = match.group(2)
        return _variant

    @variant.setter
    def variant(self, value: str) -> None:
        self.board_id = f"{self.board}-{value}"

    ###################################
    def __str__(self):
        """
        Return a string representation of the MPRemoteBoard object.

        Returns:
        - str: A human readable representation of the MCU.
        """
        return f"MPRemoteBoard({self.serialport}, {self.family} {self.port}, {self.board}{f'-{self.variant}' if self.variant else ''}, {self.version})"

    @staticmethod
    def connected_comports(bluetooth: bool = False, description: bool = False) -> list[str]:
        # TODO: rename to connected_comports
        """
        Get a list of connected comports.

        Parameters:
        - bluetooth (bool): Whether to include Bluetooth ports. Default is False.

        Returns:
        - List[str]: A list of connected board ports.
        """
        comports = serial.tools.list_ports.comports()

        if not bluetooth:
            # filter out bluetooth ports
            comports = [p for p in comports if "bluetooth" not in p.description.lower()]
            comports = [p for p in comports if "BTHENUM" not in p.hwid]
        if description:
            output = [
                f"{p.device} {(p.manufacturer + ' ') if p.manufacturer and not p.description.startswith(p.manufacturer) else ''}{p.description}"
                for p in comports
            ]
        else:
            output = [p.device for p in comports]

        if sys.platform == "win32":
            # Windows sort of comports by number - but fallback to device name
            return sorted(
                output,
                key=lambda x: int(x.split()[0][3:]) if x.split()[0][3:].isdigit() else x,
            )
        # sort by device name
        return sorted(output)

    def _refresh_serialport(self) -> bool:
        """Refresh a renamed serial device by stable USB identity."""
        portinfos = list(serial.tools.list_ports.comports())
        for portinfo in portinfos:
            if portinfo.device.casefold() == self.serialport.casefold():
                return True

        if self.serial_number:
            candidates = [portinfo for portinfo in portinfos if (portinfo.serial_number or "").casefold() == self.serial_number.casefold()]
        else:
            candidates = [
                portinfo for portinfo in portinfos if self.vid and self.pid and portinfo.vid == self.vid and portinfo.pid == self.pid
            ]
        if len(candidates) != 1:
            return False
        self.serialport = candidates[0].device
        return True

    def _with_retries(self, operation_name: str, operation: Callable[[], _T]) -> _T:
        """Run an operation under the board's effective retry policy."""
        policies = self.instance_retry_policies if self.instance_retry_policies is not None else self.retry_policies
        attempts, wait_seconds = policies.get(operation_name, (1, 0.0))
        if attempts < 1 or wait_seconds < 0:
            raise ValueError(f"Invalid retry policy for {operation_name!r}")

        for attempt in range(attempts):
            try:
                return operation()
            except Exception:
                if attempt + 1 == attempts:
                    raise
                if wait_seconds:
                    time.sleep(wait_seconds)
        raise AssertionError("retry loop exited without returning or raising")

    def get_mcu_info(
        self,
        timeout: int = PROBE_TIMEOUT,
        *,
        log_errors: bool = True,
        soft_reset: bool | _UnsetType = _UNSET,
        resume: bool | None | _UnsetType = _UNSET,
    ) -> None:
        """
        Get MCU information from the connected board.

        Parameters:
        - timeout (int): The timeout value in seconds. Default is 5.
        - log_errors (bool): Whether to log command stderr/error output.
        - soft_reset (bool): Reset the interpreter before probing. Default False.
        - resume (bool | None): Deprecated; use soft_reset instead.

        Raises:
        - ConnectionError: If failed to get mcu_info for the serial port.
        """
        resolved = _resolve_soft_reset(soft_reset=soft_reset, resume=resume)
        self._with_retries(
            "get_mcu_info",
            lambda: self._probe_mcu_info(
                timeout,
                log_errors=log_errors,
                soft_reset=resolved,
                read_toml=partial(self.get_board_info_toml, soft_reset=resolved),
                run_command=self.run_command,
            ),
        )

    def get_mcu_info_once(
        self,
        timeout: int = PROBE_TIMEOUT,
        *,
        log_errors: bool = True,
        soft_reset: bool = False,
    ) -> None:
        """Probe firmware metadata once without retrying commands or the probe."""
        self._probe_mcu_info(
            timeout,
            log_errors=log_errors,
            soft_reset=soft_reset,
            read_toml=partial(self.get_board_info_toml_once, soft_reset=soft_reset),
            run_command=self.run_command_once,
        )

    def _probe_mcu_info(
        self,
        timeout: int,
        *,
        log_errors: bool,
        soft_reset: bool,
        read_toml: Callable[[], None],
        run_command: Callable[..., tuple[int, list[str]]],
    ) -> None:
        """Probe firmware metadata once, then read board metadata using ``read_toml``."""
        probe_path: Path | None = None
        try:
            # Wrap in a function to keep the board's globals clean.
            # Not exec("<source>"): small heaps (ESP8266) cannot hold the source as one string.
            probe_code = textwrap.indent((HERE / "mpy_fw_info.py").read_text(), "    ")
            with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as wrapper:
                wrapper.write(f"def _mpf_probe():\n{probe_code}\n_mpf_probe()\ndel _mpf_probe\n")
                probe_path = Path(wrapper.name)
            rc, result = run_command(
                ["run", str(probe_path)],
                no_info=True,
                timeout=timeout,
                soft_reset=soft_reset,
                log_errors=log_errors,
            )
        except (TimeoutError, UnicodeDecodeError) as exc:
            self.connected = False
            raise ConnectionError(f"Failed to get mcu_info for {self.serialport}") from exc
        except OSError as exc:
            self.connected = False
            raise ConnectionError(f"Failed to prepare mcu_info probe for {self.serialport}") from exc
        finally:
            if probe_path is not None:
                with contextlib.suppress(OSError):
                    probe_path.unlink()
        if rc not in (0, 1):  ## WORKAROUND - SUDDEN RETURN OF 1 on success
            self._log.debug(f"rc: {rc}, result: {result}")
            raise ConnectionError(f"Failed to get mcu_info for {self.serialport}")
        # log raw output for debugging
        if result:
            self._log.debug(f"mpy_fw_info output for {self.serialport}:")
            for line in result:
                self._log.debug(f"  {line.rstrip()}")
        # Ok we have the info, now parse it — search all lines for the dict
        raw_info = ""
        for line in result:
            stripped = line.strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                raw_info = stripped
                break
        if not (raw_info.startswith("{") and raw_info.endswith("}")):
            self._log.debug(f"No mpy_fw_info payload found for {self.serialport}; result: {result}")
            self.connected = False
            raise ConnectionError(f"Failed to parse mcu_info for {self.serialport}")

        try:
            info = ast.literal_eval(raw_info)
            self.family = info["family"]
            self.version = info["version"]
            self.build = info["build"]
            self.sys_platform = info.get("sys_platform", info["port"])
            self.port = self._resolve_port(info["port"], self.family)
            self.cpu = info["cpu"]
            self.arch = info["arch"]
            self.mpy = info["mpy"]
            self.description = info.get("description") or info["board"]
            self.board_id = info.get("board_id") or f"{info['board']}-{info.get('variant', '')}".rstrip("-")
            self._resolve_board_identity(info)
            read_toml()
            self._apply_board_info_toml()
        except Exception as e:
            self.connected = False
            raise ConnectionError(f"Failed to parse mcu_info for {self.serialport}") from e
        # now we know the board is connected
        self.connected = True

    def _resolve_port(self, port: str, family: str) -> str:
        """Return a package-neutral port identifier."""
        return port

    def _resolve_board_identity(self, info: dict) -> None:
        """Hook for applications to enrich the board identity."""

    def _apply_board_info_toml(self) -> None:
        """Apply board identity metadata from board_info.toml."""
        mpflash_metadata = self.toml.get("mpflash")
        if not isinstance(mpflash_metadata, dict):
            return
        board_id = mpflash_metadata.get("board_id")
        if isinstance(board_id, str) and board_id.strip():
            self.board_id = board_id.strip()

    def get_board_info_toml(
        self,
        timeout: int = DEFAULT_TIMEOUT,
        *,
        soft_reset: bool | _UnsetType = _UNSET,
        resume: bool | None | _UnsetType = _UNSET,
    ) -> None:
        """Read optional board metadata under the configured retry policy."""
        resolved = _resolve_soft_reset(soft_reset=soft_reset, resume=resume)
        self._with_retries(
            "get_board_info_toml",
            lambda: self._read_board_info_toml(timeout, soft_reset=resolved, run_command=self.run_command),
        )

    def get_board_info_toml_once(self, timeout: int = DEFAULT_TIMEOUT, *, soft_reset: bool = False) -> None:
        """Read optional board metadata without retrying commands."""
        self._read_board_info_toml(timeout, soft_reset=soft_reset, run_command=self.run_command_once)

    def _read_board_info_toml(self, timeout: int, *, soft_reset: bool, run_command: Callable[..., tuple[int, list[str]]]) -> None:
        """
        Reads the content of the board_info.toml file from the connected board,
        and adds that to the board object.

        Parameters:
        - timeout (int): The timeout value in seconds.

        Raises:
        - ConnectionError: If failed to communicate with the serial port.
        """
        was_connected = self.connected
        try:
            rc, result = run_command(
                ["cat", ":board_info.toml"],
                no_info=True,
                timeout=timeout,
                log_errors=False,
                soft_reset=soft_reset,
            )
        except Exception as e:
            raise ConnectionError(f"Failed to get board_info.toml for {self.serialport}:") from e
        # this is optional - so only parse if we got the file
        self.toml = {}
        if rc in [OK]:  # sometimes we get an -9 ???
            try:
                self._log.debug(result)
                # Ok we have the info, now parse it
                self.toml = tomllib.loads("".join(result))
                with contextlib.suppress(Exception):
                    self._log.debug(f"board_info.toml: {self.toml['description']}")
            except Exception as e:
                self._log.error(f"Failed to parse board_info.toml: {e}")
        else:
            # board_info.toml is optional; failure to read it should not flip
            # an otherwise healthy connection to disconnected.
            if was_connected:
                self.connected = True
            self._log.debug(f"Did not find a board_info.toml: {result}")

    def set_board_info_toml(self, timeout: int = DEFAULT_TIMEOUT):
        """
        Writes the current board information to the board_info.toml file on the connected board.

        Parameters:
        - timeout (int): The timeout value in seconds.
        """
        if not self.connected:
            raise MPRemoteBoardError("Board is not connected")
        if not self.toml:
            self._log.warning("No board_info.toml to write")
            return
        toml_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".toml", delete=False) as f:
                toml_path = Path(f.name)
                tomli_w.dump(self.toml, f)

            self._log.debug(f"Writing board_info.toml to {self.serialport}")
            self.run_command(
                ["cp", str(toml_path), ":board_info.toml"],
                no_info=True,
                timeout=timeout,
                log_errors=False,
            )
        except Exception as e:
            raise MPRemoteBoardError(f"Failed to write board_info.toml for {self.serialport}: {e}") from e
        finally:
            if toml_path is not None and toml_path.exists():
                toml_path.unlink()

    def disconnect(self) -> bool:
        """
        Disconnect from a board.

        Returns:
        - bool: True if successfully disconnected, False otherwise.
        """
        if not self.connected:
            return True
        if not self.serialport:
            self._log.error("No port connected")
            self.connected = False
            return False
        self._log.info(f"Disconnecting from {self.serialport}")
        result = self.run_command(["disconnect"])[0] == OK
        self.connected = False
        return result

    def run_command(
        self,
        cmd: str | list[str],
        *,
        log_errors: bool = True,
        no_info: bool = False,
        timeout: int = 60,
        soft_reset: bool | _UnsetType = _UNSET,
        resume: bool | None | _UnsetType = _UNSET,
        **kwargs,
    ) -> tuple[int, list[str]]:
        """
        Run mpremote with the given command.

        Parameters:
        - cmd (Union[str, List[str]]): The command to run, either a string or a list of strings.
        - log_errors (bool): Whether to log errors. Default is True.
        - no_info (bool): Whether to skip printing info. Default is False.
        - timeout (int): The timeout value in seconds. Default is 60.
        - soft_reset (bool): Reset the interpreter before running the command. Default False.
        - resume (bool | None): Deprecated; use soft_reset instead.
        Returns:
        - bool: True if the command succeeded, False otherwise.
        """
        resolved = _resolve_soft_reset(soft_reset=soft_reset, resume=resume)
        return self._with_retries(
            "run_command",
            lambda: self.run_command_once(
                cmd,
                log_errors=log_errors,
                no_info=no_info,
                timeout=timeout,
                soft_reset=resolved,
                **kwargs,
            ),
        )

    def run_command_once(
        self,
        cmd: str | list[str],
        *,
        log_errors: bool = True,
        no_info: bool = False,
        timeout: int = 60,
        soft_reset: bool = False,
        **kwargs,
    ) -> tuple[int, list[str]]:
        """Run one mpremote command attempt without retrying."""
        if isinstance(cmd, str):
            cmd = cmd.split(" ")
        prefix = [sys.executable, "-m", "mpremote"]
        if self.serialport:
            prefix += ["connect", self.serialport]
        if soft_reset:
            prefix += ["soft-reset"]
        cmd = prefix + cmd
        self._log.debug(" ".join(cmd))
        result = self._run(cmd, timeout, log_errors, no_info, **kwargs)
        self.connected = result[0] == OK
        return result

    def _run(self, cmd: list[str], timeout: int, log_errors: bool, no_info: bool, **kwargs):
        """Execute one mpremote attempt, converting timeouts to a failed result."""
        try:
            return run(cmd, timeout, log_errors, no_info, **kwargs)
        except TimeoutError as exc:
            self._log.debug(str(exc))
            return ERROR, []

    def mip_install(self, name: str) -> bool:
        """
        Install a micropython package.

        Parameters:
        - name (str): The name of the package to install.

        Returns:
        - bool: True if the installation succeeded, False otherwise.
        """
        # install createstubs to the board
        cmd = ["mip", "install", name]

        def install() -> bool:
            result = self.run_command(cmd)[0] == OK
            self.connected = True
            return result

        return self._with_retries("mip_install", install)

    def wait_for_restart(self, timeout: int = 10) -> bool:
        """Wait for the board to restart, using one probe per second."""
        self._prepare_restart_wait()
        for _ in range(timeout):
            time.sleep(1)
            port_available = self._refresh_serialport()
            self._on_restart_port_status(port_available)
            try:
                self.get_mcu_info_once(log_errors=False, soft_reset=False)
                return True
            except self._restart_probe_exceptions:
                continue
        self._on_restart_wait_timeout()
        return False

    def _prepare_restart_wait(self) -> None:
        """Hook for integrations to prepare board-specific restart handling."""
        self._usbipd_executable = None
        self._usbipd_result = None
        if ON_WSL2 and self._usbipd_enabled():
            from .usbipd import find_usbipd

            self._usbipd_executable = find_usbipd()

    def _usbipd_enabled(self) -> bool:
        """Return whether automatic WSL2 reattachment is enabled."""
        return self.usbipd

    def _on_restart_port_status(self, port_available: bool) -> None:
        """Hook called after checking whether the serial port has returned."""
        if self._usbipd_executable and not port_available and self._usbipd_result is None:
            from .usbipd import reattach_usbipd_device

            self._usbipd_result = reattach_usbipd_device(
                vid=self.vid,
                pid=self.pid,
                serial_number=self.serial_number,
                executable=self._usbipd_executable,
            )

    def _on_restart_wait_timeout(self) -> None:
        """Hook called when the board does not return before the timeout."""
        if self._usbipd_executable and not self._refresh_serialport():
            identity = f"{self.vid:04x}:{self.pid:04x}"
            if self.serial_number:
                identity += f" serial {self.serial_number}"
            self._log.warning(
                f"USB device {identity} did not return to WSL2. Run 'usbipd list', then 'usbipd attach --wsl --busid <BUSID>'."
            )

    def to_dict(self) -> dict:
        """
        Serialize board attributes and readable properties.

        Returns:
        - dict: Board data suitable for JSON serialization.
        """

        def get_properties(obj):
            """Helper function to get all readable properties."""
            return {name: getattr(obj, name) for name in dir(obj.__class__) if isinstance(getattr(obj.__class__, name, None), property)}

        # Combine instance attributes, readable properties, and private attributes
        data = {**self.__dict__, **get_properties(self)}
        data.pop("_log", None)
        data.pop("instance_retry_policies", None)
        data.pop("usbipd", None)

        # remove the path and firmware attibutes from the json output as they are always empty
        del data["_board_id"]  # dup of board_id
        del data["connected"]
        del data["path"]
        del data["firmware"]

        return data
