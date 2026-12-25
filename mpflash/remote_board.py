"""MPFlash-specific board matching and configuration hooks."""

from __future__ import annotations

import logging
from typing import ClassVar

from mpremoteboard import MPRemoteBoard as _MPRemoteBoard
from mpremoteboard import MPRemoteBoardError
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


# Bridge the standalone package's stdlib logs, including child loggers, to Loguru.
# The named logger is process-wide; avoid adding another handler of this type.
_mpremoteboard_stdlib = logging.getLogger("mpremoteboard")
if not any(isinstance(handler, _MPFlashLogHandler) for handler in _mpremoteboard_stdlib.handlers):
    _mpremoteboard_stdlib.addHandler(_MPFlashLogHandler())
# Let DEBUG records reach the handlers; Loguru's configured sinks still filter output.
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

    def mip_install(self, name: str) -> bool:
        """Install a package with retries on exceptions."""
        return Retrying(stop=stop_after_attempt(RETRIES), wait=wait_fixed(1))(super().mip_install, name)

    def _usbipd_enabled(self) -> bool:
        from mpflash.config import config

        return super()._usbipd_enabled() and config.usbipd


__all__ = ["RETRIES", "MPFRemoteBoard"]
