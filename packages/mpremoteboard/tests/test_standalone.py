"""Tests for the independently importable board API."""

import subprocess
import sys
from importlib.metadata import requires
from pathlib import Path
from typing import ClassVar
from unittest.mock import Mock

import mpremoteboard
import pytest
from mpremoteboard import usbipd
from packaging.requirements import Requirement


def test_package_import_does_not_import_mpflash():
    script = """
import importlib.abc
import sys

class BlockMPFlash(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "mpflash" or fullname.startswith("mpflash."):
            raise AssertionError(f"unexpected MPFlash import: {fullname}")
        return None

sys.meta_path.insert(0, BlockMPFlash())
import mpremoteboard
assert not any(name == "mpflash" or name.startswith("mpflash.") for name in sys.modules)
assert "sqlite3" not in sys.modules
assert "mpremoteboard.usbipd" not in sys.modules
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr


def test_package_metadata_has_only_core_dependencies():
    dependency_names = {Requirement(requirement).name for requirement in requires("mpremoteboard") or []}

    assert dependency_names == {"mpremote", "pyserial", "tomli", "tomli-w"}
    assert "mpflash" not in dependency_names


def test_raw_probe_keeps_reset_opt_in(monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    commands: list[list[str]] = []
    raw_info = (
        "{'family': 'micropython', 'version': '1.27.0', 'build': '', 'port': 'rp2', "
        "'cpu': 'RP2040', 'arch': 'armv6m', 'mpy': 'v6.3', 'board': 'RPI_PICO', "
        "'board_id': '', 'variant': '', 'description': 'Raspberry Pi Pico'}"
    )

    def fake_run(command: list[str], timeout: int, log_errors: bool, no_info: bool, **kwargs) -> tuple[int, list[str]]:
        commands.append(command)
        if command[-1].endswith(".py"):
            return 0, [raw_info]
        return 1, []

    def fail_on_local_file_access(*args, **kwargs):
        raise AssertionError(f"unexpected local file access: {args!r} {kwargs!r}")

    monkeypatch.setattr(board, "_run", fake_run)
    monkeypatch.setattr("builtins.open", fail_on_local_file_access)
    board.get_mcu_info()

    assert board.board_id == "RPI_PICO"
    assert board.port == "rp2"
    assert len(commands) == 2
    assert all("soft-reset" not in command and "resume" not in command for command in commands)


@pytest.mark.parametrize("method_name", ["get_mcu_info", "get_mcu_info_once"])
@pytest.mark.parametrize(
    ("toml", "expected"),
    [
        ('[mpflash]\nboard_id = "CUSTOM_PICO"\n', "CUSTOM_PICO"),
        ('[mpflash]\nboard_id = ""\n', "RPI_PICO"),
        ('description = "Pico"\n', "RPI_PICO"),
    ],
)
def test_raw_probe_applies_board_id_from_toml(method_name: str, toml: str, expected: str, monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    raw_info = (
        "{'family': 'micropython', 'version': '1.27.0', 'build': '', 'port': 'rp2', "
        "'cpu': 'RP2040', 'arch': 'armv6m', 'mpy': 'v6.3', 'board': 'RPI_PICO', "
        "'board_id': 'RPI_PICO', 'variant': ''}"
    )

    def fake_run(command: list[str], timeout: int, log_errors: bool, no_info: bool, **kwargs) -> tuple[int, list[str]]:
        return (0, [raw_info]) if command[-1].endswith(".py") else (0, [toml])

    monkeypatch.setattr(board, "_run", fake_run)
    getattr(board, method_name)()

    assert board.board_id == expected
    assert board.connected


@pytest.mark.parametrize("method_name", ["get_board_info_toml", "get_board_info_toml_once"])
def test_direct_toml_read_does_not_change_board_id(method_name: str, monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    board.board_id = "RPI_PICO"
    monkeypatch.setattr(board, "_run", Mock(return_value=(0, ['[mpflash]\nboard_id = "CUSTOM_PICO"\n'])))

    getattr(board, method_name)()

    assert board.toml["mpflash"]["board_id"] == "CUSTOM_PICO"
    assert board.board_id == "RPI_PICO"


def test_raw_probe_runs_in_private_namespace(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    board = mpremoteboard.MPRemoteBoard("COM42")
    probe_paths: list[str] = []
    namespace: dict = {}

    def fake_run(command: list[str], timeout: int, log_errors: bool, no_info: bool, **kwargs) -> tuple[int, list[str]]:
        if command[-2] != "run":
            return 1, []
        probe_paths.append(command[-1])
        source = Path(command[-1]).read_text()
        # exec("<source>") needs one huge allocation, which fails on small heaps (ESP8266)
        assert not source.startswith("exec(")
        exec(source, namespace)  # noqa: S102 - run the generated device script on the host.
        return 0, capsys.readouterr().out.splitlines()

    monkeypatch.setattr(board, "_run", fake_run)
    board.get_mcu_info()

    assert board.connected
    assert set(namespace) == {"__builtins__"}
    assert len(probe_paths) == 1
    assert not Path(probe_paths[0]).exists()


@pytest.mark.parametrize("soft_reset", [False, True])
def test_raw_command_resets_only_when_requested(soft_reset: bool, monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    commands: list[list[str]] = []

    def fake_run(command: list[str], timeout: int, log_errors: bool, no_info: bool, **kwargs) -> tuple[int, list[str]]:
        commands.append(command)
        return 0, []

    monkeypatch.setattr(board, "_run", fake_run)
    board.run_command(["exec", "pass"], soft_reset=soft_reset)

    assert ("soft-reset" in commands[0]) is soft_reset
    assert "resume" not in commands[0]


@pytest.mark.parametrize("method_name", ["get_mcu_info", "get_board_info_toml", "run_command"])
@pytest.mark.parametrize(("resume", "expected"), [(None, False), (True, False), (False, True)])
def test_raw_board_supports_deprecated_resume(method_name, resume, expected, monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    target = {"get_mcu_info": "_probe_mcu_info", "get_board_info_toml": "_read_board_info_toml", "run_command": "run_command_once"}[
        method_name
    ]
    operation = Mock(return_value=(0, []))
    monkeypatch.setattr(board, target, operation)
    method = getattr(board, method_name)
    args = (["exec", "pass"],) if method_name == "run_command" else ()

    with pytest.warns(DeprecationWarning, match="resume is deprecated") as warning:
        method(*args, resume=resume)

    assert Path(warning[0].filename).resolve() == Path(__file__).resolve()
    assert operation.call_args.kwargs["soft_reset"] is expected
    assert "resume" not in operation.call_args.kwargs


@pytest.mark.parametrize("method_name", ["get_mcu_info", "get_board_info_toml", "run_command"])
def test_raw_board_rejects_both_reset_interfaces(method_name, monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    run = Mock()
    monkeypatch.setattr(board, "_run", run)
    method = getattr(board, method_name)
    args = (["exec", "pass"],) if method_name == "run_command" else ()

    with pytest.raises(TypeError, match="cannot be used together"):
        method(*args, soft_reset=False, resume=True)
    run.assert_not_called()


@pytest.mark.parametrize("method_name", ["get_mcu_info", "get_mcu_info_once"])
def test_raw_probe_explicit_reset_applies_to_toml(method_name: str, monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    commands: list[list[str]] = []
    info = (
        "{'family': 'micropython', 'version': '1.27.0', 'build': '', 'port': 'rp2', "
        "'cpu': 'RP2040', 'arch': 'armv6m', 'mpy': 'v6.3', 'board': 'RPI_PICO'}"
    )

    def fake_run(command: list[str], timeout: int, log_errors: bool, no_info: bool, **kwargs) -> tuple[int, list[str]]:
        commands.append(command)
        return (0, [info]) if command[-1].endswith(".py") else (1, [])

    monkeypatch.setattr(board, "_run", fake_run)
    getattr(board, method_name)(soft_reset=True)

    assert "soft-reset" in commands[0]
    assert "soft-reset" in commands[1]


def test_retry_policy_can_be_configured_by_subclass(monkeypatch: pytest.MonkeyPatch):
    class RetryingBoard(mpremoteboard.MPRemoteBoard):
        retry_policies: ClassVar[dict[str, tuple[int, float]]] = {"get_mcu_info": (2, 0)}

    board = RetryingBoard("COM42")
    attempts = 0
    raw_info = (
        "{'family': 'micropython', 'version': '1.27.0', 'build': '', 'port': 'rp2', "
        "'cpu': 'RP2040', 'arch': 'armv6m', 'mpy': 'v6.3', 'board': 'RPI_PICO'}"
    )

    def fake_run(command: list[str], timeout: int, log_errors: bool, no_info: bool, **kwargs) -> tuple[int, list[str]]:
        nonlocal attempts
        if command[-1].endswith(".py"):
            attempts += 1
            return (2, []) if attempts == 1 else (0, [raw_info])
        return 1, []

    monkeypatch.setattr(board, "_run", fake_run)
    board.get_mcu_info()

    assert attempts == 2
    assert board.connected


def test_retry_policy_can_be_configured_per_instance(monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    other_board = mpremoteboard.MPRemoteBoard("COM43")
    board.instance_retry_policies = {"run_command": (2, 0)}
    attempts = 0

    def run_once(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ConnectionError("offline")
        return 0, []

    monkeypatch.setattr(board, "run_command_once", run_once)
    assert board.run_command(["exec", "pass"]) == (0, [])
    assert attempts == 2
    assert other_board.retry_policies == {}


def test_run_command_converts_timeouts_to_failed_results(monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    calls = 0

    def timeout(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr(mpremoteboard, "run", timeout)

    assert board.run_command(["exec", "pass"]) == (mpremoteboard.ERROR, [])
    assert calls == 1
    assert not board.connected


def test_normal_probe_reads_toml_through_public_method(monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("COM42")
    raw_info = (
        "{'family': 'micropython', 'version': '1.27.0', 'build': '', 'port': 'rp2', "
        "'cpu': 'RP2040', 'arch': 'armv6m', 'mpy': 'v6.3', 'board': 'RPI_PICO'}"
    )
    calls: list[bool] = []
    monkeypatch.setattr(board, "_run", lambda *args, **kwargs: (0, [raw_info]))
    monkeypatch.setattr(board, "get_board_info_toml", lambda *, soft_reset=False: calls.append(soft_reset))

    board.get_mcu_info()

    assert calls == [False]


def test_standalone_restart_reattaches_on_wsl(monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("/dev/ttyACM0")
    board.vid, board.pid, board.serial_number = 0x2E8A, 0x1002, "BOARD123"
    monkeypatch.setattr(mpremoteboard, "ON_WSL2", True)
    monkeypatch.setattr(mpremoteboard.time, "sleep", Mock())
    monkeypatch.setattr(board, "_refresh_serialport", Mock(return_value=False))
    probe = Mock(side_effect=[ConnectionError("not ready"), None])
    monkeypatch.setattr(board, "get_mcu_info_once", probe)
    find = Mock(return_value="usbipd.exe")
    attach = Mock(side_effect=[None, True])
    monkeypatch.setattr(usbipd, "find_usbipd", find)
    monkeypatch.setattr(usbipd, "reattach_usbipd_device", attach)

    assert board.wait_for_restart(timeout=2)
    find.assert_called_once_with()
    assert attach.call_count == 2
    attach.assert_called_with(vid=0x2E8A, pid=0x1002, serial_number="BOARD123", executable="usbipd.exe")
    assert probe.call_count == 2
    probe.assert_called_with(log_errors=False, soft_reset=False)


@pytest.mark.parametrize(("on_wsl", "enabled"), [(False, True), (True, False)])
def test_standalone_restart_skips_usbipd_when_inapplicable(on_wsl: bool, enabled: bool, monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("/dev/ttyACM0", usbipd=enabled)
    monkeypatch.setattr(mpremoteboard, "ON_WSL2", on_wsl)
    monkeypatch.setattr(mpremoteboard.time, "sleep", Mock())
    monkeypatch.setattr(board, "_refresh_serialport", Mock(return_value=False))
    monkeypatch.setattr(board, "get_mcu_info_once", Mock())
    find = Mock(return_value="usbipd.exe")
    monkeypatch.setattr(usbipd, "find_usbipd", find)

    assert board.wait_for_restart(timeout=1)
    find.assert_not_called()


def test_standalone_restart_skips_reattach_when_usbipd_missing(monkeypatch: pytest.MonkeyPatch):
    board = mpremoteboard.MPRemoteBoard("/dev/ttyACM0")
    monkeypatch.setattr(mpremoteboard, "ON_WSL2", True)
    monkeypatch.setattr(mpremoteboard.time, "sleep", Mock())
    monkeypatch.setattr(board, "_refresh_serialport", Mock(return_value=False))
    monkeypatch.setattr(board, "get_mcu_info_once", Mock())
    find = Mock(return_value=None)
    attach = Mock()
    monkeypatch.setattr(usbipd, "find_usbipd", find)
    monkeypatch.setattr(usbipd, "reattach_usbipd_device", attach)

    assert board.wait_for_restart(timeout=1)
    find.assert_called_once_with()
    attach.assert_not_called()


def test_board_serialization_omits_connection_policies():
    board = mpremoteboard.MPRemoteBoard("COM42", usbipd=False)
    board.instance_retry_policies = {"run_command": (2, 0)}

    assert "usbipd" not in board.to_dict()
    assert "instance_retry_policies" not in board.to_dict()


def test_standalone_restart_reports_failed_reattach_once_per_wait(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    board = mpremoteboard.MPRemoteBoard("/dev/ttyACM0")
    board.vid, board.pid, board.serial_number = 0x2E8A, 0x1002, "BOARD123"
    monkeypatch.setattr(mpremoteboard, "ON_WSL2", True)
    monkeypatch.setattr(mpremoteboard.time, "sleep", Mock())
    monkeypatch.setattr(board, "_refresh_serialport", Mock(return_value=False))
    monkeypatch.setattr(board, "get_mcu_info_once", Mock(side_effect=ConnectionError("not ready")))
    monkeypatch.setattr(usbipd, "find_usbipd", Mock(return_value="usbipd.exe"))
    attach = Mock(return_value=False)
    monkeypatch.setattr(usbipd, "reattach_usbipd_device", attach)

    assert not board.wait_for_restart(timeout=2)
    assert not board.wait_for_restart(timeout=2)
    assert attach.call_count == 2
    assert "USB device 2e8a:1002 serial BOARD123 did not return to WSL2" in caplog.text
