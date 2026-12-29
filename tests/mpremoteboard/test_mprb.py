import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from mpremoteboard import OK, MPRemoteBoard
from mpremoteboard.runner import run
from pytest_mock import MockerFixture
from serial.tools.list_ports_common import ListPortInfo
from tenacity import RetryError

from mpflash.logger import log
from mpflash.remote_board import MPFRemoteBoard

HERE = Path(__file__).parent.resolve()

pytestmark = [pytest.mark.mpflash]


def test_mpremoteboard_new():
    # Make sure that the prompt is not called when interactive is False
    mprb = MPFRemoteBoard()
    assert mprb
    assert mprb.serialport == ""
    assert mprb.family == "unknown"


def test_override_hooks_accept_base_class_keyword_arguments(mocker: MockerFixture):
    base = MPRemoteBoard()
    assert base._resolve_port(port="esp", family="micropython") == "esp"
    assert base._resolve_board_identity(info={"board_id": "TEST_BOARD"}) is None

    board = MPFRemoteBoard()
    match = mocker.patch("mpflash.remote_board.best_matching_port", return_value="esp32")

    assert board._resolve_port(port="esp", family="micropython") == "esp32"
    match.assert_called_once_with("esp", "micropython")
    board._resolve_board_identity(info={"board_id": "TEST_BOARD"})
    assert board.board_id == "TEST_BOARD"


@pytest.mark.parametrize("failures", [1, 3])
def test_mip_install_retries_exceptions(mocker: MockerFixture, failures: int):
    board = MPFRemoteBoard()
    install = mocker.patch.object(MPRemoteBoard, "mip_install", side_effect=[ConnectionError("offline")] * failures + [True])
    sleep = mocker.patch("tenacity.nap.time.sleep")

    if failures == 3:
        with pytest.raises(RetryError):
            board.mip_install("example")
    else:
        assert board.mip_install("example") is True
    assert install.call_count == failures + (failures < 3)
    install.assert_called_with("example")
    assert sleep.call_args_list == [mocker.call(1.0)] * min(failures, 2)


def test_mip_install_does_not_retry_false_result(mocker: MockerFixture):
    install = mocker.patch.object(MPRemoteBoard, "mip_install", return_value=False)

    assert MPFRemoteBoard().mip_install("example") is False
    install.assert_called_once_with("example")


@pytest.mark.parametrize("serialport", ["COM40", "/dev/ttyACM0"])
def test_mpremoteboard_retains_pyserial_usb_descriptors(serialport: str, mocker: MockerFixture):
    port = MagicMock(
        device=serialport,
        vid=0x1D50,
        pid=0x6196,
        serial_number="ABC123",
        manufacturer="Black Magic Debug",
        product="Black Magic Probe",
        description="Black Magic Probe GDB Server (COM40)",
    )
    mocker.patch(
        "mpremoteboard.serial.tools.list_ports.grep",
        return_value=[port],
    )

    mprb = MPFRemoteBoard(serialport)

    assert mprb.vid == 0x1D50
    assert mprb.pid == 0x6196
    assert mprb.usb_manufacturer == "Black Magic Debug"
    assert mprb.usb_product == "Black Magic Probe"
    assert mprb.usb_description == "Black Magic Probe GDB Server (COM40)"
    assert mprb.serial_number == "ABC123"


def test_mpremoteboard_reads_usb_serial_number_of_posix_device(mocker: MockerFixture):
    # /dev/ttyACM0 is an absolute path but a serial port, not a UF2 volume.
    port = MagicMock(
        device="/dev/ttyACM0",
        vid=0x04B4,
        pid=0xF155,
        manufacturer="Cypress",
        product="KitProg3 CMSIS-DAP",
        description="KitProg3 CMSIS-DAP",
        serial_number="1D160D98012D2400",
    )
    grep = mocker.patch(
        "mpremoteboard.serial.tools.list_ports.grep",
        return_value=[port],
    )

    mprb = MPFRemoteBoard("/dev/ttyACM0")

    grep.assert_called_once_with("/dev/ttyACM0")
    assert (mprb.vid, mprb.pid) == (0x04B4, 0xF155)
    assert mprb.usb_serial_number == "1D160D98012D2400"


@pytest.mark.parametrize(
    "selected, other",
    [("COM8", "COM88"), ("/dev/ttyACM1", "/dev/ttyACM10"), ("/dev/tty.usb[1]", "/dev/ttyXusb1")],
)
def test_mpremoteboard_matches_exact_serial_device(mocker: MockerFixture, selected: str, other: str):
    target = ListPortInfo(selected)
    target.vid, target.pid, target.serial_number = 0x04B4, 0xF155, "TARGET"
    unrelated = ListPortInfo(other)
    unrelated.vid, unrelated.pid, unrelated.serial_number = 0x04B4, 0xF155, "OTHER"
    mocker.patch("serial.tools.list_ports.comports", return_value=[target, unrelated])

    board = MPFRemoteBoard(selected)

    assert board.usb_serial_number == "TARGET"
    assert (board.vid, board.pid) == (0x04B4, 0xF155)


def test_mpremoteboard_does_not_use_a_similar_serial_device(mocker: MockerFixture):
    other = ListPortInfo("COM88")
    other.vid, other.pid, other.serial_number = 0x04B4, 0xF155, "OTHER"
    mocker.patch("serial.tools.list_ports.comports", return_value=[other])

    board = MPFRemoteBoard("COM8")

    assert board.usb_serial_number == ""
    assert (board.vid, board.pid) == (0, 0)


def test_mpremoteboard_skips_usb_lookup_for_volume_directory(mocker: MockerFixture, tmp_path: Path):
    grep = mocker.patch("mpremoteboard.serial.tools.list_ports.grep")

    mprb = MPFRemoteBoard(str(tmp_path))

    grep.assert_not_called()
    assert (mprb.vid, mprb.pid) == (0, 0)
    assert mprb.usb_serial_number == ""


@pytest.mark.parametrize(
    "comports, expected",
    [
        ([MagicMock(device="COM1")], ["COM1"]),
        ([MagicMock(device="COM1"), MagicMock(device="COM2")], ["COM1", "COM2"]),
        ([MagicMock(device="COM2"), MagicMock(device="COM1")], ["COM1", "COM2"]),
        ([MagicMock(device="COM3"), MagicMock(device="COM25", description="fancy bluetooth")], ["COM3"]),
    ],
)
def test_mpremoteboard_list(expected, comports, mocker: MockerFixture):
    # Make sure that the prompt is not called when interactive is False
    mprb = MPFRemoteBoard()
    # mock serial.tools.list_ports.comports()
    mocker.patch(
        "mpremoteboard.serial.tools.list_ports.comports",
        return_value=comports,
    )
    assert mprb.connected_comports() == expected


@pytest.mark.parametrize(
    "port",
    [
        ("COM20"),
        ("AUTO"),
        ("/dev/pts/1"),
        (""),
    ],
)
@pytest.mark.parametrize(
    "command",
    [
        (["run", "mpy_fw_info.py"]),
        ("run mpy_fw_info.py"),
    ],
)
def test_mpremoteboard_run(port: str, command: str | list[str], mocker: MockerFixture):
    m_run = mocker.patch("mpremoteboard.run", return_value=(OK, ["output", "more output"]))

    mprb = MPFRemoteBoard(port)
    assert not mprb.connected
    expected_command = command.split(" ") if isinstance(command, str) else command.copy()
    mprb.run_command(command)

    assert mprb.connected
    assert m_run.called
    assert m_run.call_count == 1

    # 1st command is python executable
    assert m_run.mock_calls[0].args[0][0] == sys.executable
    # should en in the command
    assert m_run.mock_calls[0].args[0][-2:] == expected_command
    # if port specified should start with connectbut not otherwise
    assert ("connect" in m_run.mock_calls[0].args[0]) == (port != "")
    assert (port in m_run.mock_calls[0].args[0]) == (port != "")
    assert "resume" not in m_run.mock_calls[0].args[0]
    assert "soft-reset" not in m_run.mock_calls[0].args[0]

    # Subsequent commands also preserve interpreter state by default.
    mprb.run_command(command)
    assert "resume" not in m_run.mock_calls[1].args[0]
    assert "soft-reset" not in m_run.mock_calls[1].args[0]
    assert command == (" ".join(expected_command) if isinstance(command, str) else expected_command)


def test_mpremoteboard_run_soft_reset_false(mocker: MockerFixture):
    m_run = mocker.patch("mpremoteboard.run", return_value=(OK, ["output"]))

    MPFRemoteBoard("COM20").run_command(["exec", "pass"], soft_reset=False)

    assert "resume" not in m_run.call_args.args[0]
    assert "soft-reset" not in m_run.call_args.args[0]


def test_mpremoteboard_run_soft_reset_does_not_affect_next_command(mocker: MockerFixture):
    m_run = mocker.patch("mpremoteboard.run", return_value=(OK, ["output"]))
    board = MPFRemoteBoard("COM20")
    command = ["exec", "pass"]

    board.run_command(command, soft_reset=True)
    board.run_command(command)

    assert "soft-reset" in m_run.call_args_list[0].args[0]
    assert "soft-reset" not in m_run.call_args_list[1].args[0]
    assert all("resume" not in call.args[0] for call in m_run.call_args_list)
    assert command == ["exec", "pass"]


def test_mpremoteboard_run_soft_reset(mocker: MockerFixture):
    m_run = mocker.patch("mpremoteboard.run", return_value=(OK, ["output"]))

    mprb = MPFRemoteBoard("COM20")
    mprb.run_command(["exec", "import createstubs_db"], soft_reset=True)

    assert m_run.call_args.args[0] == [
        sys.executable,
        "-m",
        "mpremote",
        "connect",
        "COM20",
        "soft-reset",
        "exec",
        "import createstubs_db",
    ]


@pytest.mark.parametrize(
    ("resume", "expects_soft_reset"),
    [(None, False), (True, False), (False, True)],
)
def test_mpremoteboard_run_deprecated_resume(resume, expects_soft_reset, mocker: MockerFixture):
    m_run = mocker.patch("mpremoteboard.run", return_value=(OK, ["output"]))

    mprb = MPFRemoteBoard("COM20")
    with pytest.warns(DeprecationWarning, match="resume is deprecated") as warning:
        mprb.run_command(["run", "mpy_fw_info.py"], resume=resume)

    command = m_run.call_args.args[0]
    assert ("soft-reset" in command) is expects_soft_reset
    assert "resume" not in command
    assert Path(warning[0].filename).resolve() == Path(__file__).resolve()


@pytest.mark.parametrize("soft_reset", [False, True])
def test_mpremoteboard_run_rejects_both_reset_interfaces(soft_reset, mocker: MockerFixture):
    m_run = mocker.patch("mpremoteboard.run", return_value=(OK, ["output"]))

    with pytest.raises(TypeError, match="cannot be used together"):
        MPFRemoteBoard("COM20").run_command(["exec", "pass"], soft_reset=soft_reset, resume=True)

    m_run.assert_not_called()


def test_mpremoteboard_timeout_returns_error_without_retry(mocker: MockerFixture):
    m_run = mocker.patch("mpremoteboard.run", side_effect=TimeoutError("timed out"))
    mprb = MPFRemoteBoard("COM20")

    assert mprb.run_command(["exec", "pass"]) == (-1, [])
    assert m_run.call_count == 1


def test_mpremoteboard_forwards_mpremoteboard_logs(mocker: MockerFixture):
    log_method = mocker.patch("mpflash.remote_board.log.log")

    logging.getLogger("mpremoteboard.runner").warning("board warning")

    log_method.assert_called_once()
    assert log_method.call_args.args == ("WARNING", "board warning")


@pytest.mark.parametrize(
    "port",
    [
        ("COM20"),
        ("AUTO"),
        (""),
    ],
)
def test_mpremoteboard_disconnect(port, mocker: MockerFixture):
    # sourcery skip: remove-redundant-if
    # port = "COM20"

    m_run = mocker.patch("mpremoteboard.run", return_value=(OK, ["output", "more output"]))
    m_log_error = mocker.patch("mpflash.remote_board.log.error")

    mprb = MPFRemoteBoard(port)
    mprb.connected = True
    result = mprb.disconnect()
    assert not mprb.connected

    if not port:
        assert not result
        return

    assert result
    assert m_run.called
    assert m_run.call_count == 1

    # 1st command is python executable
    assert m_run.mock_calls[0].args[0][0] == sys.executable
    assert "disconnect" in m_run.mock_calls[0].args[0]
    assert (port in m_run.mock_calls[0].args[0]) == (port != "")

    if port:
        # No error
        m_log_error.assert_not_called()
    else:
        # should show error if no port
        m_log_error.assert_called_once()


# TODO; Add test for different micrpython boards / versions / variants with and withouth sys.implementation._build


def test_mpremoteboard_info(mocker: MockerFixture, session_fx):
    output = [
        "{'port': 'esp32', 'build': '236', 'arch': 'xtensawin', 'family': 'micropython', 'board': 'Generic ESP32 module with ESP32','_build': '', 'cpu': 'ESP32', 'version': '1.23.0-preview', 'mpy': 'v6.2', 'ver': 'v1.23.0-preview-236'}"
    ]

    m_run = mocker.patch("mpremoteboard.run", return_value=(0, output))

    mprb = MPFRemoteBoard("COM20")
    mprb.get_mcu_info()

    assert m_run.called
    assert m_run.call_count == 2
    assert all("soft-reset" not in call.args[0] for call in m_run.call_args_list)

    assert mprb.family == "micropython"
    assert mprb.version == "1.23.0-preview"
    assert mprb.build == "236"
    assert mprb.port == "esp32"
    assert mprb.sys_platform == "esp32"
    assert mprb.cpu == "ESP32"
    assert mprb.arch == "xtensawin"
    assert mprb.mpy == "v6.2"
    assert mprb.description == "Generic ESP32 module with ESP32"
    assert mprb.board == "ESP32_GENERIC"
    assert mprb.variant == ""


def test_mpremoteboard_info_uses_overridden_run_command(mocker: MockerFixture):
    board = MPFRemoteBoard("/dev/ttyBENCH0")
    info = (
        "{'family': 'micropython', 'version': '1.24.1', 'build': '', 'port': 'esp32', "
        "'board': 'ESP32', 'board_id': 'ESP32_GENERIC-SPIRAM', 'cpu': 'ESP32', "
        "'mpy': 'v6.3', 'arch': 'xtensawin'}"
    )
    run_command = mocker.patch.object(board, "run_command", side_effect=[(0, [info]), (0, ['description = "bench"\n'])])
    run_once = mocker.patch.object(board, "run_command_once", side_effect=AssertionError("unexpected device access"))

    board.get_mcu_info()

    assert board.connected
    assert board.board_id == "ESP32_GENERIC-SPIRAM"
    assert board.toml == {"description": "bench"}
    assert [call.args[0][0] for call in run_command.call_args_list] == ["run", "cat"]
    run_once.assert_not_called()


def test_mpremoteboard_info_once_bypasses_run_command(mocker: MockerFixture):
    board = MPFRemoteBoard("/dev/ttyBENCH0")
    info = (
        "{'family': 'micropython', 'version': '1.24.1', 'build': '', 'port': 'esp32', "
        "'board': 'ESP32', 'board_id': 'ESP32_GENERIC', 'cpu': 'ESP32', "
        "'mpy': 'v6.3', 'arch': 'xtensawin'}"
    )
    run_command = mocker.patch.object(board, "run_command", side_effect=AssertionError("unexpected retry"))
    run_once = mocker.patch.object(board, "run_command_once", side_effect=[(0, [info]), (0, ['description = "bench"\n'])])

    board.get_mcu_info_once()

    assert board.connected
    assert board.toml == {"description": "bench"}
    assert [call.args[0][0] for call in run_once.call_args_list] == ["run", "cat"]
    run_command.assert_not_called()


@pytest.mark.parametrize("soft_reset", [False, True])
def test_get_mcu_info_explicit_soft_reset(soft_reset: bool, mocker: MockerFixture):
    output = [
        "{'port': 'rp2', 'build': '', 'arch': 'armv6m', 'family': 'micropython', "
        "'board': 'RPI_PICO', 'board_id': 'RPI_PICO', 'cpu': 'RP2040', "
        "'version': '1.30.0-preview', 'mpy': 'v6.3', 'description': 'Raspberry Pi Pico'}"
    ]
    run = mocker.patch("mpremoteboard.run", side_effect=[(OK, output), (1, [])])

    MPFRemoteBoard("COM42").get_mcu_info(soft_reset=soft_reset)

    probe, read_toml = [call.args[0] for call in run.call_args_list]
    assert probe[-2] == "run"
    assert read_toml[-2:] == ["cat", ":board_info.toml"]
    assert all(("soft-reset" in command) is soft_reset for command in (probe, read_toml))
    assert all("resume" not in command for command in (probe, read_toml))


@pytest.mark.parametrize(
    ("resume", "expected_soft_reset"),
    [(None, False), (True, False), (False, True)],
)
def test_get_mcu_info_deprecated_resume(resume, expected_soft_reset, mocker: MockerFixture):
    output = [
        "{'port': 'esp32', 'build': '', 'arch': 'xtensa', 'family': 'micropython', "
        "'board': 'ESP32_GENERIC', 'cpu': 'ESP32', 'version': '1.30.0-preview', "
        "'mpy': 'v6.3', 'description': 'Generic ESP32'}"
    ]
    run_command = mocker.patch.object(MPFRemoteBoard, "run_command", return_value=(OK, output))
    mocker.patch.object(MPFRemoteBoard, "get_board_info_toml")

    with pytest.warns(DeprecationWarning, match="resume is deprecated"):
        MPFRemoteBoard("COM20").get_mcu_info(resume=resume)

    assert run_command.call_args_list[0].kwargs["soft_reset"] is expected_soft_reset
    assert "resume" not in run_command.call_args_list[0].kwargs


def test_get_mcu_info_rejects_both_reset_interfaces(mocker: MockerFixture):
    run_command = mocker.patch.object(MPFRemoteBoard, "run_command")

    with pytest.raises(TypeError, match="cannot be used together"):
        MPFRemoteBoard("COM20").get_mcu_info(soft_reset=False, resume=True)

    run_command.assert_not_called()


def test_mpremoteboard_info_resolves_reported_port(mocker: MockerFixture, session_fx):
    output = [
        "{'port': 'nrf52', 'sys_platform': 'nrf52', 'build': '', 'arch': "
        "'armv7emsp', 'family': 'micropython', 'board': 'SEEED_XIAO_NRF52', "
        "'board_id': 'SEEED_XIAO_NRF52', 'cpu': 'NRF52840', 'version': "
        "'1.28.0', 'mpy': 'v6.3', 'description': 'XIAO nRF52840 Sense'}"
    ]
    mocker.patch("mpremoteboard.run", return_value=(0, output))
    mocker.patch.object(MPFRemoteBoard, "get_board_info_toml")
    mocker.patch(
        "mpflash.remote_board.best_matching_port",
        return_value="nrf",
    )

    mprb = MPFRemoteBoard("COM8")
    mprb.get_mcu_info()

    assert mprb.port == "nrf"
    assert mprb.sys_platform == "nrf52"
    assert mprb.to_dict()["sys_platform"] == "nrf52"


def test_mpremoteboard_info_with_warning_prefix(mocker: MockerFixture, session_fx):
    """Board info dict is correctly parsed when a WARN line precedes it (Bug fix).

    mpy_fw_info.py emits 'WARN  : BOARD_ID not found' before the dict when
    the boardname.py file is absent.  The old code only checked result[0] and
    therefore missed the dict entirely.
    """
    info_dict = (
        "{'port': 'esp32', 'build': '', 'arch': 'rv32imc', 'family': 'micropython',"
        " 'board': '', 'board_id': '', 'variant': '', 'cpu': 'ESP32-C6',"
        " 'version': '1.27.0', 'mpy': 'v6.3', 'ver': '1.27.0',"
        " 'description': 'Custom ESP32-C6 board with ESP32-C6'}"
    )
    output = [
        "WARN  : BOARD_ID not found\n",
        info_dict + "\n",
    ]

    mocker.patch("mpremoteboard.run", return_value=(0, output))
    # get_board_info_toml is a separate method; stub it out
    mocker.patch.object(MPFRemoteBoard, "get_board_info_toml")

    mprb = MPFRemoteBoard("COM15")
    mprb.get_mcu_info()

    # Core fields that were previously empty must now be populated
    assert mprb.family == "micropython"
    assert mprb.version == "1.27.0"
    assert mprb.port == "esp32"
    assert mprb.cpu == "ESP32-C6"
    assert mprb.description == "Custom ESP32-C6 board with ESP32-C6"
    assert mprb.connected is True
    # board_id should be a non-empty fallback, not blank
    assert mprb.board_id != ""


def test_mpremoteboard_info_unknown_board_id(mocker: MockerFixture, session_mem):
    """When board_id is empty and description has no DB match, fall back to UNKNOWN_BOARD.

    find_board_id_by_description raises MPFlashError for custom/unknown boards.
    The old code let that exception escape; the fix catches it and sets the
    board_id to UNKNOWN_BOARD so all other fields are still shown.

    session_mem provides an empty in-memory DB so find_board_id_by_description
    raises MPFlashError (no boards to match against), exercising the catch path.
    """
    info_dict = (
        "{'port': 'esp32', 'build': '', 'arch': 'rv32imc', 'family': 'micropython',"
        " 'board': '', 'board_id': '', 'variant': '', 'cpu': 'ESP32-C6',"
        " 'version': '1.27.0', 'mpy': 'v6.3', 'ver': '1.27.0',"
        " 'description': 'Custom ESP32-C6 board with ESP32-C6'}"
    )
    output = [
        "WARN  : BOARD_ID not found\n",
        info_dict + "\n",
    ]

    mocker.patch("mpremoteboard.run", return_value=(0, output))
    mocker.patch.object(MPFRemoteBoard, "get_board_info_toml")

    mprb = MPFRemoteBoard("COM15")
    mprb.get_mcu_info()

    # Should not raise; all readable fields must be populated
    assert mprb.family == "micropython"
    assert mprb.version == "1.27.0"
    assert mprb.port == "esp32"
    assert mprb.cpu == "ESP32-C6"
    assert mprb.connected is True
    # board_id must be a non-empty fallback
    assert mprb.board_id != ""


def test_mpremoteboard_info_board_id_from_toml(mocker: MockerFixture, session_mem):
    """board_id from board_info.toml overrides the UNKNOWN_BOARD fallback.

    When the device has a board_info.toml with [mpflash].board_id set (written
    there by a previous custom-firmware flash), that value should be used so
    the board is identified correctly even without a DB match.
    """
    info_dict = (
        "{'port': 'esp32', 'build': '', 'arch': 'rv32imc', 'family': 'micropython',"
        " 'board': '', 'board_id': '', 'variant': '', 'cpu': 'ESP32-C6',"
        " 'version': '1.27.0', 'mpy': 'v6.3', 'ver': '1.27.0',"
        " 'description': 'Custom ESP32-C6 board with ESP32-C6'}"
    )
    output = [
        "WARN  : BOARD_ID not found\n",
        info_dict + "\n",
    ]

    mocker.patch("mpremoteboard.run", return_value=(0, output))

    def _set_toml(self, timeout: int = 1, *, soft_reset: bool = True) -> None:
        self.toml = {"mpflash": {"board_id": "MY_CUSTOM_C6"}}

    mocker.patch.object(MPFRemoteBoard, "get_board_info_toml", _set_toml)

    mprb = MPFRemoteBoard("COM15")
    mprb.get_mcu_info()

    assert mprb.board_id == "MY_CUSTOM_C6"
    assert mprb.connected is True


def test_mpremoteboard_info_requires_payload(mocker: MockerFixture):
    """get_mcu_info must fail when no info dict is present in output.

    This prevents false-positive reconnect detection during reboot windows
    where mpremote can return rc=0/1 without a parsable payload.
    """
    mocker.patch("mpremoteboard.run", return_value=(0, []))

    mprb = MPFRemoteBoard("COM15")

    with pytest.raises(ConnectionError):
        mprb.get_mcu_info_once()

    assert mprb.connected is False


def test_refresh_serialport_follows_usb_serial_number(mocker: MockerFixture):
    board = MPFRemoteBoard("/dev/ttyACM0")
    board.serial_number = "TARGET"
    target = ListPortInfo("/dev/ttyACM2")
    target.serial_number = "TARGET"
    other = ListPortInfo("/dev/ttyACM1")
    other.serial_number = "OTHER"
    mocker.patch("serial.tools.list_ports.comports", return_value=[other, target])

    assert board._refresh_serialport() is True
    assert board.serialport == "/dev/ttyACM2"


def test_refresh_serialport_refuses_ambiguous_vid_pid(mocker: MockerFixture):
    board = MPFRemoteBoard("/dev/ttyACM0")
    board.vid, board.pid = 0x2E8A, 0x1002
    ports = [ListPortInfo("/dev/ttyACM1"), ListPortInfo("/dev/ttyACM2")]
    for port in ports:
        port.vid, port.pid = board.vid, board.pid
    mocker.patch("serial.tools.list_ports.comports", return_value=ports)

    assert board._refresh_serialport() is False
    assert board.serialport == "/dev/ttyACM0"


def test_wait_for_restart_uses_quiet_probe(mocker: MockerFixture):
    mprb = MPFRemoteBoard("COM15")
    m_get = mocker.patch.object(
        MPFRemoteBoard,
        "get_mcu_info_once",
        autospec=True,
        side_effect=[ConnectionError("not ready"), None],
    )
    mocker.patch("mpremoteboard.time.sleep")

    restarted = mprb.wait_for_restart(timeout=3)

    assert m_get.call_count == 2
    assert m_get.call_args_list[0].kwargs.get("log_errors") is False
    assert m_get.call_args_list[1].kwargs.get("log_errors") is False
    # polling must not reset the board on every probe
    assert m_get.call_args_list[0].kwargs.get("soft_reset") is False
    assert restarted is True


def test_wait_for_restart_does_not_multiply_get_info_retries(
    mocker: MockerFixture,
):
    mprb = MPFRemoteBoard("COM15")
    get_mcu_info = mocker.patch.object(
        MPFRemoteBoard,
        "get_mcu_info_once",
        autospec=True,
        side_effect=ConnectionError("not ready"),
    )
    mocker.patch("mpremoteboard.time.sleep")

    restarted = mprb.wait_for_restart(timeout=3)

    assert get_mcu_info.call_count == 3
    assert restarted is False


def test_wait_for_restart_reattaches_with_usbipd_on_wsl2(mocker: MockerFixture, monkeypatch):
    from mpflash.config import config

    mprb = MPFRemoteBoard("/dev/ttyACM0")
    mprb.vid = 0x2E8A
    mprb.pid = 0x1002
    mprb.serial_number = "E46024C7434C552A"
    monkeypatch.setattr("mpremoteboard.ON_WSL2", True)
    monkeypatch.setattr(config, "usbipd", True)
    mocker.patch.object(mprb, "_refresh_serialport", return_value=False)
    mocker.patch("mpremoteboard.time.sleep")
    mocker.patch("mpremoteboard.usbipd.find_usbipd", return_value="usbipd.exe")
    reattach = mocker.patch("mpremoteboard.usbipd.reattach_usbipd_device", return_value=True)
    mocker.patch.object(MPFRemoteBoard, "get_mcu_info_once", autospec=True)

    assert mprb.wait_for_restart(timeout=1) is True
    reattach.assert_called_once_with(
        vid=0x2E8A,
        pid=0x1002,
        serial_number="E46024C7434C552A",
        executable="usbipd.exe",
    )


@pytest.mark.parametrize(("config_enabled", "board_enabled"), [(False, True), (True, False)])
def test_wait_for_restart_respects_no_usbipd(mocker: MockerFixture, monkeypatch, config_enabled: bool, board_enabled: bool):
    from mpflash.config import config

    mprb = MPFRemoteBoard("/dev/ttyACM0", usbipd=board_enabled)
    monkeypatch.setattr("mpremoteboard.ON_WSL2", True)
    monkeypatch.setattr(config, "usbipd", config_enabled)
    find_usbipd = mocker.patch("mpremoteboard.usbipd.find_usbipd")
    mocker.patch("mpremoteboard.time.sleep")
    mocker.patch.object(MPFRemoteBoard, "get_mcu_info_once", autospec=True)

    assert mprb.wait_for_restart(timeout=1) is True
    find_usbipd.assert_not_called()


def test_get_board_info_toml_missing_file_preserves_connected(mocker: MockerFixture):
    mprb = MPFRemoteBoard("COM15")
    mprb.connected = True

    m_run = mocker.patch.object(mprb, "run_command_once", return_value=(1, []))

    mprb.get_board_info_toml()

    assert mprb.toml == {}
    assert m_run.call_args.kwargs.get("soft_reset") is False


def test_get_board_info_toml_accepts_resume(mocker: MockerFixture):
    mprb = MPFRemoteBoard("COM15")
    m_run = mocker.patch.object(mprb, "run_command_once", return_value=(1, []))

    with pytest.warns(DeprecationWarning, match="resume is deprecated"):
        mprb.get_board_info_toml(resume=True)

    assert m_run.call_args.kwargs["soft_reset"] is False


def test_mpy_fw_info_keeps_description(monkeypatch):
    from mpremoteboard import mpy_fw_info as mpy_info

    class FakeImplementation:
        def __init__(self):
            self._machine = "Test Board with MCU"
            self._build = "TEST-BOARD"
            self.version = (1, 26, 0, "")
            self._mpy = 0
            self.name = "MicroPython"

        def __getitem__(self, index):
            return ("MicroPython",)[index]

    monkeypatch.setattr(mpy_info.sys, "implementation", FakeImplementation())
    monkeypatch.setattr(mpy_info.sys, "platform", "esp32")

    def version_str(version: tuple) -> str:
        v_str = ".".join(str(n) for n in version[:3])
        if len(version) > 3 and version[3]:
            v_str += f"-{version[3]}"
        return v_str

    monkeypatch.setattr(mpy_info, "_version_str", version_str, raising=False)

    info = mpy_info._get_base_system_info()
    mpy_info._normalize_port_info(info)
    mpy_info._extract_version_info(info)
    mpy_info._extract_hardware_info(info)
    mpy_info._extract_build_info(info)
    mpy_info._detect_firmware_family(info)
    mpy_info._process_micropython_version(info)
    mpy_info._process_mpy_info(info)
    mpy_info._format_version_strings(info)

    assert info["description"] == "Test Board with MCU"
    assert info["board_id"] == "TEST-BOARD"
    assert info["board"] == "TEST"
    assert info["variant"] == "BOARD"


@pytest.mark.parametrize(
    "id, cmd, ret_code, exception",
    [
        (1, [sys.executable, "-m", "mpremote", "--help"], 0, None),
        (2, [sys.executable, str(HERE / "fake_output.py")], 0, None),
        (3, [sys.executable, str(HERE / "fake_slow_output.py")], 1, None),  # timeout
        (4, [sys.executable, str(HERE / "fake_reset.py")], 1, RuntimeError),
    ],
)
@pytest.mark.xfail(reason="Different error messages across platforms")
def test_runner_run(id, cmd: list[str], ret_code: int, exception: Exception | None):
    # Test the run function with different commands
    # and check the return code and output

    if exception:
        with pytest.raises(exception):  # type: ignore
            run(cmd, timeout=1, success_tags=["OK    :"], log_warnings=True)
        return
    ret, output = run(cmd, timeout=1, success_tags=["OK    :"], log_warnings=True)
    if id == 3:
        # timeout test behaves differently across platforms
        return
    assert ret == ret_code
    assert isinstance(output, list)


@pytest.mark.parametrize("method, public_calls, once_calls", [("get_mcu_info", 1, 0), ("get_mcu_info_once", 0, 1)])
def test_probe_toml_dispatch(mocker: MockerFixture, method: str, public_calls: int, once_calls: int):
    info = (
        "{'family': 'micropython', 'version': '1.27.0', 'build': '', 'port': 'rp2', 'cpu': 'RP2040', "
        "'arch': 'armv6m', 'mpy': 'v6.3', 'board': 'RPI_PICO', 'board_id': 'RPI_PICO'}"
    )
    mocker.patch("mpremoteboard.run", return_value=(0, [info]))
    public = mocker.patch.object(MPFRemoteBoard, "get_board_info_toml")
    once = mocker.patch.object(MPFRemoteBoard, "get_board_info_toml_once")

    getattr(MPFRemoteBoard("COM15"), method)()

    assert (public.call_count, once.call_count) == (public_calls, once_calls)


@pytest.mark.parametrize("level", ["debug", "info", "warning"])
def test_package_log_records_reach_loguru(level: str):
    messages: list[str] = []
    sink = log.add(messages.append, level="DEBUG", format="{level} {message}")
    try:
        getattr(logging.getLogger("mpremoteboard.runner"), level)("bridged {record}")
    finally:
        log.remove(sink)

    assert f"{level.upper()} bridged {{record}}\n" in messages
