"""MPFlash-specific board matching and configuration hooks."""

from __future__ import annotations

import logging
from typing import ClassVar

import mpremoteboard as _core
from mpremoteboard import DEFAULT_TIMEOUT, MPRemoteBoardError
from mpremoteboard import MPRemoteBoard as _MPRemoteBoard
from tenacity import Retrying, stop_after_attempt, wait_fixed

from mpflash.errors import MPFlashError
from mpflash.logger import log
from mpflash.mpboard_id.board_id import find_board_id_by_description
from mpflash.mpboard_id.known import best_matching_port

RETRIES = 3


class _MPFlashLogHandler(logging.Handler):
    """Forward the standalone package's standard logging to MPFlash."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            log.log(record.levelname, record.getMessage())
        except Exception:
            self.handleError(record)


_mpremoteboard_stdlib = logging.getLogger("mpremoteboard")
if not any(isinstance(handler, _MPFlashLogHandler) for handler in _mpremoteboard_stdlib.handlers):
    _mpremoteboard_stdlib.addHandler(_MPFlashLogHandler())
_mpremoteboard_stdlib.setLevel(logging.DEBUG)


class MPFRemoteBoard(_MPRemoteBoard):
    """MicroPython board API with MPFlash-specific identity and configuration."""

    _logger = log
    retry_policies: ClassVar[dict[str, tuple[int, float]]] = {
        "get_mcu_info": (RETRIES, 1),
        "get_board_info_toml": (RETRIES, 0.2),
        "run_command": (RETRIES, 2),
    }
    _restart_probe_exceptions = (ConnectionError, MPRemoteBoardError, MPFlashError)
    _usbipd_executable: str | None = None
    _usbipd_result: bool | None = None

    def _resolve_port(self, port: str, family: str) -> str:
        return best_matching_port(port, family) or port

    def _resolve_board_identity(self, info: dict) -> None:
        if info.get("board_id"):
            self.board_id = info["board_id"]
            return

        description = self.description
        position = description.rfind(" with")
        short_description = description[:position].strip() if position != -1 else ""
        self.board_id = f"{info['board']}-{info.get('variant', '')}"
        try:
            self.board_id = find_board_id_by_description(description, short_description, version=self.version) or "UNKNOWN_BOARD"
        except MPFlashError:
            log.warning(f"Could not resolve board_id for description: {description!r}")
            self.board_id = self.board_id or "UNKNOWN_BOARD"

    def _apply_board_info_toml(self) -> None:
        toml_board_id = self.toml.get("mpflash", {}).get("board_id", "")
        if toml_board_id:
            log.debug(f"Using board_id from board_info.toml: {toml_board_id!r}")
            self.board_id = toml_board_id

    def get_mcu_info(
        self,
        timeout: int = DEFAULT_TIMEOUT,
        *,
        log_errors: bool = True,
        resume: bool | None = False,
    ) -> None:
        """Read board metadata with MPFlash's historical reset default."""
        super().get_mcu_info(timeout, log_errors=log_errors, resume=resume)

    def get_board_info_toml(self, timeout: int = DEFAULT_TIMEOUT, *, resume: bool | None = False) -> None:
        """Read optional board metadata with MPFlash's historical reset default."""
        super().get_board_info_toml(timeout, resume=resume)

    def mip_install(self, name: str) -> bool:
        """Install a package with retries on exceptions."""
        return Retrying(stop=stop_after_attempt(RETRIES), wait=wait_fixed(1))(super().mip_install, name)

    def _prepare_restart_wait(self) -> None:
        self._usbipd_executable = None
        self._usbipd_result = None
        if _core.ON_WSL2:
            from mpflash.config import config

            if config.usbipd:
                from mpremoteboard.usbipd import find_usbipd

                self._usbipd_executable = find_usbipd()

    def _on_restart_port_status(self, port_available: bool) -> None:
        if self._usbipd_executable and not port_available and self._usbipd_result is None:
            from mpremoteboard.usbipd import reattach_usbipd_device

            self._usbipd_result = reattach_usbipd_device(
                vid=self.vid,
                pid=self.pid,
                serial_number=self.serial_number,
                executable=self._usbipd_executable,
            )

    def _on_restart_wait_timeout(self) -> None:
        if self._usbipd_executable and not self._refresh_serialport():
            identity = f"{self.vid:04x}:{self.pid:04x}"
            if self.serial_number:
                identity += f" serial {self.serial_number}"
            log.warning(f"USB device {identity} did not return to WSL2. Run 'usbipd list', then 'usbipd attach --wsl --busid <BUSID>'.")


__all__ = ["RETRIES", "MPFRemoteBoard"]
