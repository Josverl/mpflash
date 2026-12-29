# SPDX-License-Identifier: MIT

from pathlib import Path
from unittest.mock import ANY, Mock

import pytest
from click.testing import CliRunner
from pytest_mock import MockerFixture

# # module under test :
from mpflash import cli_main
from mpflash.common import DownloadParams
from mpflash.db.models import Firmware
from mpflash.flash.worklist import FlashTask
from mpflash.remote_board import MPFRemoteBoard

# mark all tests
pytestmark = pytest.mark.mpflash


##########################################################################################
def fakeboard(serialport="COM99"):
    fake = MPFRemoteBoard(serialport)
    fake.connected = True
    fake.family = "micropython"
    fake.port = "esp32"
    fake.board_id = "ESP32_GENERIC"
    fake.version = "1.22.0"
    fake.cpu = "ESP32"
    return fake


def fake_ask_missing_params(params: DownloadParams) -> DownloadParams:
    # no input during tests
    return params


##########################################################################################
# flash


@pytest.mark.parametrize("version", ["1.29.0", "1.30.0-preview"])
@pytest.mark.parametrize("serial", ["COM99", "*"])
def test_flash_imported_external_board(version, serial, session_fx, tmp_path, mocker: MockerFixture):
    """Imported firmware can reach the writer without a board catalog entry."""
    from mpflash.db.models import Board

    board_id = "M5STACK_PAPERCOLOR"
    assert not Board.select().where(Board.board_id == board_id).exists()
    Firmware.delete().where(Firmware.board_id == board_id).execute()  # type: ignore[misc]
    firmware_file = tmp_path / f"{board_id}-{version}.bin"
    firmware_file.write_bytes(b"custom firmware")
    Firmware.create(
        board_id=board_id,
        version=f"v{version}",
        port="esp32",
        firmware_file=str(firmware_file),
        custom=True,
        custom_id=board_id,
    )
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM99"])
    writer = mocker.patch("mpflash.flash.flash_mcu", side_effect=lambda board, **kwargs: board)
    mocker.patch.object(MPFRemoteBoard, "get_board_info_toml")
    mocker.patch.object(MPFRemoteBoard, "set_board_info_toml")
    mocker.patch("mpflash.list.show_mcus")
    download = mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")

    result = CliRunner().invoke(
        cli_main.cli,
        [
            "--no-interactive",
            "flash",
            "--custom",
            "--board",
            board_id,
            "--port",
            "esp32",
            "--cpu",
            "esp32s3",
            "--serial",
            serial,
            "--version",
            version,
            "--method",
            "esptool",
        ],
    )

    assert result.exit_code == 0, result.output
    writer.assert_called_once()
    board = writer.call_args.args[0]
    assert (board.board_id, board.port, board.cpu, board.serialport) == (board_id, "esp32", "esp32s3", "COM99")
    assert writer.call_args.kwargs["fw_file"] == firmware_file
    assert writer.call_args.kwargs["erase"] is False
    download.assert_not_called()


@pytest.mark.parametrize("serialport", ["COM99"])
@pytest.mark.parametrize(
    "id, ex_code, args",
    [
        ("10", 0, ["flash"]),
        ("20", 0, ["flash", "--version", "1.22.0"]),
        ("21", 0, ["flash", "--version", "stable"]),
        ("30", 0, ["flash", "--board", "ESP32_GENERIC"]),
        ("31", 0, ["flash", "--board", "?"]),
        ("40", 0, ["flash", "--bootloader", "none"]),
        # faulty
        # ("81", -1, ["flash", "--board", "RPI_PICO", "--board", "ESP32_GENERIC"]),
        # ("82", -1, ["flash", "--version", "preview", "--version", "1.22.0"]),
    ],
)
@pytest.mark.skip(reason="TODO: Test too complex to run reliablely")
def test_mpflash_flash(id, ex_code, args: list[str], mocker: MockerFixture, serialport: str, session_fx):
    # fake COM99 as connected board
    fake = fakeboard(serialport)

    m_mpr_connected = mocker.patch("mpflash.flash.worklist.MPFRemoteBoard", return_value=fake)  # type: ignore
    m_mpr_connected = mocker.patch("mpflash.flash.worklist.MPFRemoteBoard.connected_comports", return_value=fake.serialport)  # type: ignore

    m_connected_ports_boards = mocker.patch(
        "mpflash.cli_flash.connected_ports_boards",
        return_value=(["esp32"], ["ESP32_GENERIC"], [MPFRemoteBoard("COM99")]),
        autospec=True,
    )

    m_flash_tasks = mocker.patch("mpflash.cli_flash.flash_tasks", return_value=None, autospec=True)
    m_ask_missing_params = mocker.patch(
        "mpflash.cli_flash.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    if "--board" not in args:
        m_connected_ports_boards.assert_called_once()

    m_ask_missing_params.assert_called_once()
    m_flash_tasks.assert_called_once()
    assert result.exit_code == ex_code
    # if "?" not in args:
    #     m_mpr_connected.assert_called_once()


# TODO : Add more tests scenarios for flash


@pytest.mark.parametrize(
    "id, serialports, ports, boards, variants",
    [
        ("one", ["COM99"], ["esp32"], ["ESP32_GENERIC"], []),
        ("multiple", ["COM99", "COM100"], ["esp32", "samd"], ["ESP32_GENERIC", "SEEED_WIO_TERMINAL"], []),
        ("None", [], [], [], []),
        ("linux", ["/dev/ttyusb0"], ["rp2"], ["ARDUINO_NANO_RP2040_CONNECT"], []),
    ],
)
@pytest.mark.parametrize("assume_yes", [False, True])
def test_mpflash_connected_comports(
    id,
    serialports: list[str],
    ports: list[str],
    boards: list[str],
    variants: list[str],
    mocker: MockerFixture,
    assume_yes: bool,
):
    # no boards specified - detect connected boards
    args = ["flash"]
    if assume_yes:
        args.append("--yes")

    fakes = [fakeboard(port) for port in serialports]  # type: ignore

    m_connected_ports_boards = mocker.patch(
        "mpflash.connected.connected_ports_boards_variants",
        return_value=(ports, boards, variants, [MPFRemoteBoard(p) for p in serialports]),
        autospec=True,
    )
    flashed = [MPFRemoteBoard(p) for p in serialports] if serialports else None
    m_flash_tasks = mocker.patch("mpflash.flash.flash_tasks", return_value=flashed, autospec=True)
    mocker.patch("mpflash.list.show_mcus", autospec=True)
    m_ask_missing_params = mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )

    m_create_worklist = mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[])

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    if serialports:
        # TODO: Improve test logic for worklist creation
        # These assertions are broken since both mocks point to the same function
        # m_full_auto_worklist.assert_called_once()
        # m_manual_worklist.assert_not_called()
        # m_manual_worklist.assert_called_once()
        # m_single_auto_worklist.assert_not_called()
        pass

    m_connected_ports_boards.assert_called_once()
    m_ask_missing_params.assert_called_once()

    # test exit code (standalone mode)
    assert result
    if serialports:
        assert result.exit_code == 0
        m_flash_tasks.assert_called_once()
        assert m_flash_tasks.call_args.kwargs["assume_yes"] is assume_yes
    else:
        assert result.exit_code == 2


## if no boards are connected , but there are serial port , then set serial --> ? and board to ? if not set
@pytest.mark.parametrize(
    "id, serialports, ports, boards",
    [
        ("One", ["COM99"], [], []),
        ("None", [], [], []),
    ],
)
def test_mpflash_no_detected_boards(
    id,
    serialports: list[str],
    ports: list[str],
    boards: list[str],
    mocker: MockerFixture,
):
    # no boards specified - detect connected boards
    args = ["flash"]

    # fakes = [fakeboard(port) for port in serialports]

    m_connected_ports_boards = mocker.patch(
        "mpflash.connected.connected_ports_boards_variants",
        return_value=(ports, boards, [], [MPFRemoteBoard(p) for p in serialports]),
        autospec=True,
    )
    m_flash_tasks = mocker.patch("mpflash.flash.flash_tasks", return_value=None, autospec=True)  # type: ignore
    m_ask_missing_params = mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )

    m_create_worklist = mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[])  # type: ignore

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)
    assert result
    m_connected_ports_boards.assert_called_once()
    m_ask_missing_params.assert_called_once()

    if serialports:
        ## if no boards are responding , but there are serial port , then set serial --> ? and board to ? if not set
        assert m_ask_missing_params.call_args.args[0].serial == ["?"]
        assert m_ask_missing_params.call_args.args[0].boards == ["?"]


def test_mpflash_uses_interactive_board_for_unresponsive_serial_port(
    mocker: MockerFixture,
):
    """Flash a new board without probing it for MicroPython metadata again."""
    mocker.patch(
        "mpflash.connected.connected_ports_boards_variants",
        return_value=([], [], [], []),
        autospec=True,
    )

    def select_new_board(params: DownloadParams) -> DownloadParams:
        params.serial = ["COM40"]
        params.ports = ["esp32"]
        params.boards = ["ESP32_GENERIC_C2"]
        params.variant = ""
        return params

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        side_effect=select_new_board,
        autospec=True,
    )
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM40"])
    create_worklist = mocker.patch(
        "mpflash.flash.worklist.create_worklist",
        return_value=[],
        autospec=True,
    )
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks", autospec=True)
    mocker.patch(
        "mpflash.flash.flash_tasks",
        return_value=[fakeboard("COM40")],
        autospec=True,
    )
    mocker.patch("mpflash.list.show_mcus", autospec=True)

    result = CliRunner().invoke(cli_main.cli, ["flash"], standalone_mode=True)

    assert result.exit_code == 0, result.output
    create_worklist.assert_called_once_with(
        ANY,
        serial_ports=["COM40"],
        board_id="ESP32_GENERIC_C2",
        custom_firmware=False,
        port="esp32",
        cpu=None,
    )


def test_mpflash_flash_no_matching_serial_ports_returns_usage_error(mocker: MockerFixture):
    """Show a user-friendly CLI error when no serial port matches the filter."""
    args = ["flash", "--board", "RPI_PICO2", "--bootloader", "none", "--serial", "COM99"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=[])

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 2
    assert "No serial ports matched" in result.output


def test_interactively_selected_board_uses_manual_worklist(mocker: MockerFixture):
    """Trust a board selected after auto-detection failed instead of probing it again."""
    args = ["flash", "--variant", "?"]

    mocker.patch(
        "mpflash.connected.connected_ports_boards_variants",
        return_value=([], [], [], []),
    )

    def select_board(params):
        params.ports = ["nrf"]
        params.boards = ["SEEED_XIAO_NRF52"]
        params.variant = ""
        params.serial = ["COM63"]
        return params

    mocker.patch("mpflash.ask_input.ask_missing_params", side_effect=select_board)
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM63"])
    m_remote_board = mocker.patch("mpflash.remote_board.MPFRemoteBoard")
    m_create_worklist = mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[])
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")
    mocker.patch("mpflash.flash.flash_tasks", return_value=[])

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 1, result.output
    m_remote_board.assert_not_called()
    assert m_create_worklist.call_args.kwargs["serial_ports"] == ["COM63"]
    assert m_create_worklist.call_args.kwargs["board_id"] == "SEEED_XIAO_NRF52"


def test_mpflash_flash_erase_and_format_are_mutually_exclusive(mocker: MockerFixture):
    """Reject using --erase and --format together with a user-friendly error."""
    args = ["flash", "--board", "RPI_PICO2", "--serial", "COM8", "--erase", "--format"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 2
    # rich-click may wrap the error message across panel lines, so assert on
    # individual tokens rather than the full contiguous phrase.
    assert "--erase" in result.output
    assert "--format" in result.output
    assert "together" in result.output


def test_mpflash_flash_format_option_passed_to_flash_tasks(mocker: MockerFixture):
    """The --format flag is forwarded to flash_tasks as format_fs=True."""
    args = ["flash", "--board", "RPI_PICO2", "--serial", "COM8", "--volume", "D:\\", "--format"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )

    board = MPFRemoteBoard("COM99")
    board.port = "rp2"
    board.board_id = "RPI_PICO2"
    fw = Firmware(board_id="RPI_PICO2", version="1.27.0", port="rp2", firmware_file="fw.uf2")
    task = FlashTask(board=board, firmware=fw)

    mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[task])
    m_flash_tasks = mocker.patch("mpflash.flash.flash_tasks", return_value=[board])
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")
    mocker.patch("mpflash.list.show_mcus")

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 0
    m_flash_tasks.assert_called_once()
    assert m_flash_tasks.call_args.kwargs["format_fs"] is True


def test_mpflash_flash_with_explicit_uf2_volume(mocker: MockerFixture):
    """Use --volume path for UF2 board already in boot mode."""
    from pathlib import Path

    args = ["flash", "--board", "RPI_PICO2", "--serial", "COM8", "--volume", "D:\\"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )

    board = MPFRemoteBoard("COM99")
    board.port = "rp2"
    board.board_id = "RPI_PICO2"
    fw = Firmware(board_id="RPI_PICO2", version="1.27.0", port="rp2", firmware_file="fw.uf2")
    task = FlashTask(board=board, firmware=fw)

    m_create_worklist = mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[task])
    m_flash_tasks = mocker.patch("mpflash.flash.flash_tasks", return_value=[board])
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")
    mocker.patch("mpflash.list.show_mcus")

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 0
    m_create_worklist.assert_called_once()
    # Paths are normalized to platform-native format via Path()
    expected_path = str(Path("D:\\"))
    assert m_create_worklist.call_args.kwargs["serial_ports"] == [expected_path]
    m_flash_tasks.assert_called_once()


def test_mpflash_flash_with_volume_rejects_non_uf2_ports(mocker: MockerFixture):
    """Reject --volume when the selected board does not support UF2 flashing."""
    args = ["flash", "--board", "ESP32_GENERIC", "--volume", "D:\\"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )

    board = MPFRemoteBoard("COM99")
    board.port = "esp32"
    board.board_id = "ESP32_GENERIC"
    fw = Firmware(board_id="ESP32_GENERIC", version="1.27.0", port="esp32", firmware_file="fw.bin")
    task = FlashTask(board=board, firmware=fw)
    mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[task])

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 2


def test_mpflash_board_detection_respects_explicit_serial_filter(mocker: MockerFixture):
    args = ["flash", "--serial", "COM77"]

    board = MPFRemoteBoard("COM77")
    board.port = "esp32"
    board.board_id = "ESP32_GENERIC"
    fw = Firmware(board_id="ESP32_GENERIC", version="v1.28.0", port="esp32", firmware_file="esp32/fw.bin")
    task = FlashTask(board=board, firmware=fw)

    m_connected = mocker.patch(
        "mpflash.connected.connected_ports_boards_variants",
        return_value=(["esp32"], ["ESP32_GENERIC"], [], [board]),
        autospec=True,
    )
    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[task])
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")
    mocker.patch("mpflash.flash.flash_tasks", return_value=[board])
    mocker.patch("mpflash.list.show_mcus")

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code in (0, 1)
    assert m_connected.call_args.kwargs["include"] == ["COM77"]


def test_mpflash_board_detection_uses_ports_when_serial_wildcard(mocker: MockerFixture):
    args = ["flash", "--port", "rp2", "--serial", "*"]

    board = MPFRemoteBoard("/dev/ttyUSB0")
    board.port = "rp2"
    board.board_id = "RPI_PICO2"
    fw = Firmware(board_id="RPI_PICO2", version="v1.28.0", port="rp2", firmware_file="rp2/fw.uf2")
    task = FlashTask(board=board, firmware=fw)

    m_connected = mocker.patch(
        "mpflash.connected.connected_ports_boards_variants",
        return_value=(["rp2"], ["RPI_PICO2"], [], [board]),
        autospec=True,
    )
    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[task])
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")
    mocker.patch("mpflash.flash.flash_tasks", return_value=[board])
    mocker.patch("mpflash.list.show_mcus")

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code in (0, 1)
    assert m_connected.call_args.kwargs["include"] == ["rp2"]


def test_mpflash_flash_with_build_unavailable_returns_error(mocker: MockerFixture):
    args = ["flash", "--board", "ESP8266_GENERIC", "--build"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    m_is_available = mocker.patch("mpflash.build.is_build_available", return_value=False)
    m_reason = mocker.patch("mpflash.build.get_build_unavailable_reason", return_value="mpbuild not installed")
    m_create_worklist = mocker.patch("mpflash.flash.worklist.create_worklist")

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 0
    m_is_available.assert_called_once()
    m_reason.assert_called_once()
    m_create_worklist.assert_not_called()


def test_mpflash_flash_with_build_imports_firmware_and_flashes(mocker: MockerFixture):
    args = ["flash", "--board", "ESP8266_GENERIC", "--serial", "COM99", "--build", "--bootloader", "none"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    m_clean_version = mocker.patch(
        "mpflash.cli_flash.clean_version",
        side_effect=lambda v: "v1.29.0-preview" if v == "preview" else v,
    )
    mocker.patch("mpflash.build.is_build_available", return_value=True)

    fw_paths = [Path("/tmp/ESP8266_GENERIC-v1.26.0.bin")]
    m_build = mocker.patch("mpflash.build.build_firmware", return_value=fw_paths)
    m_import = mocker.patch("mpflash.build.import_firmware_to_database", return_value=1)

    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM99"])

    board = MPFRemoteBoard("COM99")
    board.port = "esp8266"
    board.board_id = "ESP8266_GENERIC"
    fw = Firmware(
        board_id="ESP8266_GENERIC",
        version="stable",
        port="esp8266",
        firmware_file="esp8266/ESP8266_GENERIC-v1.26.0.bin",
    )
    task = FlashTask(board=board, firmware=fw)

    m_create_worklist = mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[task])
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")
    mocker.patch("mpflash.list.show_mcus")
    m_flash_tasks = mocker.patch("mpflash.flash.flash_tasks", return_value=[board])

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 0
    m_clean_version.assert_called_once_with("preview")
    m_build.assert_called_once()
    built_board, built_version = m_build.call_args.args
    assert built_board == "ESP8266_GENERIC"
    assert built_version == "v1.29.0-preview"
    assert m_build.call_args.kwargs["force"] is True
    assert m_build.call_args.kwargs["preferred_suffixes"] == {".bin"}
    m_import.assert_called_once_with(
        fw_paths,
        "ESP8266_GENERIC",
        built_version,
        port="esp8266",
    )
    assert "To flash this built firmware again without rebuilding:" in result.output
    assert "mpflash flash --board ESP8266_GENERIC --version v1.29.0-preview" in result.output
    m_create_worklist.assert_called_once()
    m_flash_tasks.assert_called_once()


def test_mpflash_flash_with_build_and_clean_runs_clean_before_build(mocker: MockerFixture):
    args = ["flash", "--board", "ESP8266_GENERIC", "--serial", "COM99", "--build", "--clean", "--bootloader", "none"]

    mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    mocker.patch("mpflash.build.is_build_available", return_value=True)

    call_order = []

    def _clean_side_effect(*args, **kwargs):
        call_order.append("clean")

    m_clean = mocker.patch("mpflash.build.clean_firmware", side_effect=_clean_side_effect)
    fw_paths = [Path("/tmp/ESP8266_GENERIC-v1.26.0.bin")]

    def _build_side_effect(*args, **kwargs):
        call_order.append("build")
        return fw_paths

    m_build = mocker.patch("mpflash.build.build_firmware", side_effect=_build_side_effect)
    mocker.patch("mpflash.build.import_firmware_to_database", return_value=1)

    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM99"])

    board = MPFRemoteBoard("COM99")
    board.port = "esp8266"
    board.board_id = "ESP8266_GENERIC"
    fw = Firmware(
        board_id="ESP8266_GENERIC",
        version="stable",
        port="esp8266",
        firmware_file="esp8266/ESP8266_GENERIC-v1.26.0.bin",
    )
    task = FlashTask(board=board, firmware=fw)

    mocker.patch("mpflash.flash.worklist.create_worklist", return_value=[task])
    mocker.patch("mpflash.download.jid.ensure_firmware_downloaded_tasks")
    mocker.patch("mpflash.list.show_mcus")
    m_flash_tasks = mocker.patch("mpflash.flash.flash_tasks", return_value=[board])

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    assert result.exit_code == 0
    m_clean.assert_called_once_with("ESP8266_GENERIC")
    m_build.assert_called_once()
    assert m_build.call_args.kwargs["force"] is True
    assert call_order == ["clean", "build"]
    assert m_flash_tasks.called


@pytest.mark.skip("TODO: Test Broken")
def test_flash_triggers_just_in_time_download(mocker: MockerFixture, session_fx):
    """
    If firmware is missing, ensure_firmware_downloaded triggers a download before flashing.
    """

    # Simulate no firmware found on first check, then present after download
    # Patch in both mpflash.downloaded and mpflash.cli_flash in case of direct import
    mocker.patch(
        "mpflash.downloaded.find_downloaded_firmware",
        side_effect=[[], [mocker.Mock()]],
    )
    # Do not patch ensure_firmware_downloaded, as it is not a top-level symbol
    # Patch download to simulate download action
    m_download = mocker.patch("mpflash.download.download", return_value=1)
    # Patch flash_tasks to simulate flashing
    m_flash_tasks = mocker.patch("mpflash.cli_flash.flash_tasks", return_value=None)
    # Patch ask_missing_params to avoid user input
    m_ask_missing_params = mocker.patch(
        "mpflash.ask_input.ask_missing_params",
        Mock(side_effect=fake_ask_missing_params),
    )
    # Patch connected_ports_boards to simulate a connected board
    m_connected_ports_boards = mocker.patch(
        "mpflash.cli_flash.connected_ports_boards",
        return_value=(["esp32"], ["ESP32_GENERIC"], [MPFRemoteBoard("COM99")]),
        autospec=True,
    )

    runner = CliRunner()
    args = ["flash", "--board", "ESP32_GENERIC", "--version", "1.24.1"]
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)

    # download should be triggered (since firmware was missing)
    m_download.assert_called()
    # flash_tasks should be called to proceed with flashing
    m_flash_tasks.assert_called_once()
    # CLI should succeed
    assert result.exit_code == 0


@pytest.mark.parametrize("interactive", [True, False])
def test_direct_file_uses_catalog_metadata_before_prompt_and_uf2_guard(
    interactive: bool, mocker: MockerFixture, tmp_path: Path, session_fx
):
    firmware_path = tmp_path / "firmware.uf2"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    mocker.patch("mpflash.list.show_mcus")
    ask_port = mocker.patch("mpflash.ask_input.ask_mp_port", side_effect=AssertionError("unexpected port prompt"))
    backend = mocker.Mock()
    backend.name = "uf2"
    backend.flash.side_effect = lambda ctx: mocker.Mock(success=True, mcu=ctx.mcu)
    select_backend = mocker.patch("mpflash.flash.select_backend", return_value=backend)

    result = CliRunner().invoke(
        cli_main.cli,
        [
            "--interactive" if interactive else "--no-interactive",
            "flash",
            "--file",
            str(firmware_path),
            "--board",
            "RPI_PICO2",
            "--serial",
            "COM8",
        ],
    )

    assert result.exit_code == 0, result.output
    ask_port.assert_not_called()
    board = select_backend.call_args.args[0]
    assert (board.board_id, board.port, board.cpu, board.description) == ("RPI_PICO2", "rp2", "rp2350", "Raspberry Pi Pico2")


@pytest.mark.parametrize(
    "board_id,extra_args,expected",
    [
        ("RPI_PICO2", ["--port", "rp2", "--cpu", "explicit-cpu"], ("rp2", "explicit-cpu", "Raspberry Pi Pico2")),
        ("RPI_PICO2", ["--port", "esp32", "--cpu", "explicit-cpu"], ("esp32", "explicit-cpu", "")),
        ("EXTERNAL_BOARD", ["--port", "esp32", "--cpu", "external-cpu"], ("esp32", "external-cpu", "")),
    ],
)
def test_direct_file_preserves_explicit_metadata(
    board_id: str, extra_args: list[str], expected: tuple[str, str, str], mocker: MockerFixture, tmp_path: Path, session_fx
):
    firmware_path = tmp_path / "firmware.bin"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")

    result = CliRunner().invoke(
        cli_main.cli, ["--no-interactive", "flash", "--file", str(firmware_path), "--board", board_id, "--serial", "COM8", *extra_args]
    )

    assert result.exit_code == 0, result.output
    board = m_flash.call_args.args[0][0].board
    assert (board.port, board.cpu, board.description) == expected


@pytest.mark.parametrize("board_args", [["--board", "TEST_VARIANT", "--variant", "SPECIAL"], ["--board", "TEST_VARIANT-SPECIAL"]])
def test_direct_file_uses_variant_specific_catalog_metadata(board_args: list[str], mocker: MockerFixture, tmp_path: Path, session_fx):
    from mpflash.db.models import Board

    Board.insert_many(
        [
            {"board_id": "TEST_VARIANT", "version": "v9.98.0", "port": "esp32", "mcu": "base"},
            {"board_id": "TEST_VARIANT-SPECIAL", "version": "v9.98.0", "port": "esp32", "mcu": "variant", "description": "special"},
        ]
    ).on_conflict_ignore().execute()
    firmware_path = tmp_path / "firmware.bin"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")

    result = CliRunner().invoke(cli_main.cli, ["--no-interactive", "flash", "--file", str(firmware_path), "--serial", "COM8", *board_args])

    assert result.exit_code == 0, result.output
    board = m_flash.call_args.args[0][0].board
    assert (board.board_id, board.port, board.cpu, board.description) == ("TEST_VARIANT-SPECIAL", "esp32", "variant", "special")


def test_direct_file_populates_metadata_for_interactively_selected_board(mocker: MockerFixture, tmp_path: Path, session_fx):
    firmware_path = tmp_path / "firmware.uf2"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")
    mocker.patch("mpflash.ask_input.ask_port_board_variant", return_value=("rp2", ["RPI_PICO2"], ""))

    result = CliRunner().invoke(cli_main.cli, ["--interactive", "flash", "--file", str(firmware_path), "--serial", "COM8"])

    assert result.exit_code == 0, result.output
    board = m_flash.call_args.args[0][0].board
    assert (board.board_id, board.port, board.cpu, board.description) == ("RPI_PICO2", "rp2", "rp2350", "Raspberry Pi Pico2")


def test_direct_file_populates_metadata_for_inferred_board(mocker: MockerFixture, tmp_path: Path, session_fx):
    from mpflash.db.models import Board

    Board.insert(
        board_id="TEST_INFERRED", version="v9.98.0", port="esp32", mcu="esp32c6", description="Inferred board"
    ).on_conflict_ignore().execute()
    firmware_path = tmp_path / "TEST_INFERRED-v1.30.0.bin"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")

    result = CliRunner().invoke(cli_main.cli, ["--no-interactive", "flash", "--file", str(firmware_path), "--serial", "COM8"])

    assert result.exit_code == 0, result.output
    board = m_flash.call_args.args[0][0].board
    assert (board.board_id, board.port, board.cpu, board.description) == ("TEST_INFERRED", "esp32", "esp32c6", "Inferred board")


def test_direct_file_explicit_board_takes_precedence_over_filename_port(mocker: MockerFixture, tmp_path: Path, session_fx):
    firmware_path = tmp_path / "ESP32_GENERIC_C6-v1.30.0.bin"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")

    result = CliRunner().invoke(
        cli_main.cli, ["--no-interactive", "flash", "--file", str(firmware_path), "--board", "RPI_PICO2", "--serial", "COM8"]
    )

    assert result.exit_code == 0, result.output
    board = m_flash.call_args.args[0][0].board
    assert (board.board_id, board.port, board.cpu) == ("RPI_PICO2", "rp2", "rp2350")


def test_direct_file_with_volume_uses_catalog_metadata(mocker: MockerFixture, tmp_path: Path, session_fx):
    firmware_path = tmp_path / "firmware.uf2"
    firmware_path.write_bytes(b"firmware")
    volume = tmp_path / "volume"
    volume.mkdir()
    mocker.patch("mpflash.flash.worklist.find_downloaded_firmware", return_value=[])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard(str(volume))])
    mocker.patch("mpflash.list.show_mcus")

    result = CliRunner().invoke(
        cli_main.cli, ["--no-interactive", "flash", "--file", str(firmware_path), "--board", "RPI_PICO2", "--volume", str(volume)]
    )

    assert result.exit_code == 0, result.output
    board = m_flash.call_args.args[0][0].board
    assert (board.port, board.cpu, board.description) == ("rp2", "rp2350", "Raspberry Pi Pico2")


def test_flash_direct_file_infers_esp32_board_variant(mocker: MockerFixture, tmp_path: Path, session_fx):
    firmware_path = tmp_path / "micropython" / "ports" / "esp32" / "build-ESP32_GENERIC-SPIRAM" / "micropython.bin"
    firmware_path.parent.mkdir(parents=True)
    firmware_path.write_bytes(b"firmware")

    board = MPFRemoteBoard("COM8")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[board])
    mocker.patch("mpflash.list.show_mcus")

    result = CliRunner().invoke(
        cli_main.cli,
        ["flash", "--serial", "COM8", "--file", str(firmware_path)],
        standalone_mode=True,
    )

    assert result.exit_code == 0, result.output
    task = m_flash.call_args.args[0][0]
    assert task.board.port == "esp32"
    assert task.board.board_id == "ESP32_GENERIC-SPIRAM"
    assert task.firmware.firmware_file == firmware_path.as_posix()


@pytest.mark.parametrize(
    "relative_path,board_id",
    [
        ("ESP32_GENERIC_C6-20261216-v1.30.0-preview.478.g2c0bd59892.bin", "ESP32_GENERIC_C6"),
        ("micropython/ports/esp32/build-ESP32_GENERIC_C5/firmware.bin", "ESP32_GENERIC_C5"),
        ("ESP32_GENERIC-SPIRAM-20261216-v1.30.0.bin", "ESP32_GENERIC-SPIRAM"),
    ],
)
def test_flash_direct_file_uses_clear_board_match(relative_path: str, board_id: str, mocker: MockerFixture, tmp_path: Path, session_fx):
    from mpflash.db.models import Board

    Board.insert_many(
        [
            {"board_id": name, "version": "v9.99.0", "port": "esp32"}
            for name in ("ESP32_GENERIC", "ESP32_GENERIC_C6", "ESP32_GENERIC-SPIRAM")
        ]
    ).on_conflict_ignore().execute()
    firmware_path = tmp_path / relative_path
    firmware_path.parent.mkdir(parents=True, exist_ok=True)
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")
    ask = mocker.patch("mpflash.ask_input.ask_missing_params", side_effect=lambda params, **kwargs: params)
    info = mocker.patch("mpflash.cli_flash.log.info")

    result = CliRunner().invoke(cli_main.cli, ["flash", "--serial", "COM8", "--file", str(firmware_path)])

    assert result.exit_code == 0, result.output
    assert ask.call_args.kwargs["ask_board"] is False
    info.assert_any_call(f"Detected board ID {board_id} from firmware path")
    task = m_flash.call_args.args[0][0]
    assert task.board.board_id == board_id
    assert task.board.port == "esp32"
    assert task.firmware.firmware_file == firmware_path.as_posix()


def test_flash_direct_file_prompts_for_unknown_board(mocker: MockerFixture, tmp_path: Path, session_fx):
    firmware_path = tmp_path / "ESP32_UNKNOWN-20261216-v1.30.0.bin"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")
    ask = mocker.patch("mpflash.ask_input.ask_missing_params", side_effect=lambda params, **kwargs: params)

    result = CliRunner().invoke(cli_main.cli, ["flash", "--serial", "COM8", "--file", str(firmware_path)])

    assert result.exit_code == 0, result.output
    assert ask.call_args.kwargs["ask_board"] is True


def test_flash_direct_file_board_prompt_uses_selected_port(mocker: MockerFixture, tmp_path: Path, session_fx):
    firmware_path = tmp_path / "unknown.bin"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")
    mocker.patch("mpflash.ask_input._resolve_versions", return_value=[])
    mocker.patch("mpflash.ask_input.known_board_variants_dict", return_value={"RPI_PICO": ""})
    mocker.patch("mpflash.ask_input._board_availability_notice", return_value="")
    ask = mocker.patch("mpflash.ask_input._ask_with_completion", return_value="RPI_PICO")

    result = CliRunner().invoke(cli_main.cli, ["flash", "--serial", "COM8", "--port", "rp2", "--file", str(firmware_path)])

    assert result.exit_code == 0, result.output
    ask.assert_called_once_with("RP2 board to flash?", ["RPI_PICO"])
    task = m_flash.call_args.args[0][0]
    assert (task.board.port, task.board.board_id) == ("rp2", "RPI_PICO")


def test_flash_direct_file_rejects_unsupported_method(mocker: MockerFixture, tmp_path: Path, session_fx):
    firmware_path = tmp_path / "firmware.bin"
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks")
    mocker.patch("mpflash.ask_input.ask_missing_params", side_effect=lambda params, **kwargs: params)

    args = ["flash", "--serial", "COM8", "--board", "RPI_PICO", "--port", "rp2", "--method", "uf2", "--file", str(firmware_path)]
    result = CliRunner().invoke(cli_main.cli, args, terminal_width=200)

    assert result.exit_code == 2, result.output
    assert "cannot flash" in result.output
    m_flash.assert_not_called()


def test_flash_direct_file_infers_board_from_symlink_name(mocker: MockerFixture, tmp_path: Path, session_fx):
    from mpflash.db.models import Board

    Board.insert(board_id="ESP32_GENERIC_C6", version="v9.99.0", port="esp32").on_conflict_ignore().execute()
    firmware_path = tmp_path / "firmware.bin"
    firmware_path.write_bytes(b"firmware")
    link = tmp_path / "ESP32_GENERIC_C6-v1.30.0.bin"
    try:
        link.symlink_to(firmware_path)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")
    ask = mocker.patch("mpflash.ask_input.ask_missing_params", side_effect=lambda params, **kwargs: params)

    result = CliRunner().invoke(cli_main.cli, ["flash", "--serial", "COM8", "--file", str(link)])

    assert result.exit_code == 0, result.output
    assert ask.call_args.kwargs["ask_board"] is False
    assert m_flash.call_args.args[0][0].board.board_id == "ESP32_GENERIC_C6"
    assert m_flash.call_args.args[0][0].firmware.firmware_file == firmware_path.as_posix()


@pytest.mark.parametrize(
    "filename,extra_args,expected_board,ask_board",
    [
        ("TEST_CONFLICT-v1.30.0.bin", [], None, True),
        ("TEST_CONFLICT-v1.30.0.bin", ["--port", "rp2"], "TEST_CONFLICT", False),
        ("ESP32_GENERIC_C6-v1.30.0.bin", ["--port", "rp2"], None, True),
        ("ESP32_GENERIC_C6-v1.30.0.bin", ["--board", "OVERRIDE", "--port", "esp32"], "OVERRIDE", False),
        ("ESP32_GENERIC_C6_EXTRA-v1.30.0.bin", [], None, True),
    ],
)
def test_flash_direct_file_ambiguity_and_explicit_selection(
    filename: str, extra_args: list[str], expected_board: str | None, ask_board: bool, mocker: MockerFixture, tmp_path: Path, session_fx
):
    from mpflash.db.models import Board

    Board.insert_many(
        [
            {"board_id": "TEST_CONFLICT", "version": "v9.99.0", "port": "esp32"},
            {"board_id": "TEST_CONFLICT", "version": "v9.99.1", "port": "rp2"},
            {"board_id": "ESP32_GENERIC_C6", "version": "v9.99.0", "port": "esp32"},
        ]
    ).on_conflict_ignore().execute()
    firmware_path = tmp_path / filename
    firmware_path.write_bytes(b"firmware")
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")
    ask = mocker.patch("mpflash.ask_input.ask_missing_params", side_effect=lambda params, **kwargs: params)

    result = CliRunner().invoke(cli_main.cli, ["flash", "--serial", "COM8", "--file", str(firmware_path), *extra_args])

    assert result.exit_code == 0, result.output
    assert ask.call_args.kwargs["ask_board"] is ask_board
    if expected_board:
        assert m_flash.call_args.args[0][0].board.board_id == expected_board


def test_flash_direct_url_infers_board_from_url_filename(mocker: MockerFixture, session_fx):
    from mpflash.db.models import Board

    Board.insert(board_id="ESP32_GENERIC_C6", version="v9.99.0", port="esp32").on_conflict_ignore().execute()
    response = mocker.Mock()
    response.iter_content.return_value = [b"firmware"]
    mocker.patch("requests.get", return_value=response)
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    m_flash = mocker.patch("mpflash.flash.flash_tasks", return_value=[MPFRemoteBoard("COM8")])
    mocker.patch("mpflash.list.show_mcus")
    ask = mocker.patch("mpflash.ask_input.ask_missing_params", side_effect=lambda params, **kwargs: params)

    result = CliRunner().invoke(
        cli_main.cli,
        ["flash", "--serial", "COM8", "--url", "https://example.com/ESP32_GENERIC_C6-v1.30.0.bin?download=1"],
    )

    assert result.exit_code == 0, result.output
    assert ask.call_args.kwargs["ask_board"] is False
    assert m_flash.call_args.args[0][0].board.board_id == "ESP32_GENERIC_C6"


def test_flash_direct_url_cleans_temporary_firmware_on_error(mocker: MockerFixture, session_fx):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size: int):
            yield b"firmware"

    mocker.patch("requests.get", return_value=FakeResponse())
    mocker.patch("mpflash.cli_flash.filtered_comports", return_value=["COM8"])
    mocker.patch("mpflash.remote_board.MPFRemoteBoard", return_value=MPFRemoteBoard("COM8"))
    m_flash = mocker.patch("mpflash.flash.flash_tasks", side_effect=RuntimeError("flash failed"))

    result = CliRunner().invoke(
        cli_main.cli,
        [
            "flash",
            "--board",
            "ESP32_GENERIC",
            "--port",
            "esp32",
            "--serial",
            "COM8",
            "--url",
            "https://example.com/micropython.bin",
        ],
        standalone_mode=True,
    )

    assert result.exit_code == 1
    firmware_path = Path(m_flash.call_args.args[0][0].firmware.firmware_file)
    assert firmware_path.name.startswith("mpflash-fw-")
    assert not firmware_path.exists()
