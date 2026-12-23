"""Identify a connected board from the output of `mpy_fw_info.py` (done for every board in `mpflash list`)."""

import pytest

from mpflash.remote_board import MPFRemoteBoard

# Output printed by mpy_fw_info.py on a board, without and with a board_id.
FW_INFO_BY_DESCRIPTION = (
    "{'family': 'micropython', 'version': '1.25.0', 'build': '', 'ver': 'v1.25.0', "
    "'port': 'rp2', 'board': 'Raspberry Pi Pico W with RP2040', 'cpu': 'RP2040', "
    "'mpy': 'v6.3', 'arch': 'armv6m'}"
)
FW_INFO_WITH_BOARD_ID = (
    "{'family': 'micropython', 'version': '1.24.1', 'build': '', 'ver': 'v1.24.1', "
    "'port': 'esp32', 'board': 'Generic ESP32 module with SPIRAM with ESP32', "
    "'board_id': 'ESP32_GENERIC-SPIRAM', 'variant': 'SPIRAM', 'cpu': 'ESP32', "
    "'mpy': 'v6.3', 'arch': 'xtensawin'}"
)
BOARD_INFO_TOML = ['description = "My test board"\n', "[mpflash]\n", 'name = "bench"\n']


def fake_board(fw_info: str) -> MPFRemoteBoard:
    board = MPFRemoteBoard("/dev/ttyBENCH0")

    def run_command(cmd, **kwargs):
        if cmd[0] == "run":
            return 0, ["\n", fw_info + "\n"]
        return 0, BOARD_INFO_TOML

    board.run_command = run_command  # type: ignore[method-assign]
    return board


@pytest.mark.parametrize("fw_info", [FW_INFO_BY_DESCRIPTION, FW_INFO_WITH_BOARD_ID], ids=["by_description", "with_board_id"])
def test_get_mcu_info(benchmark, board_db, fw_info):
    board = fake_board(fw_info)
    benchmark(board.get_mcu_info)
    assert board.connected
    assert board.board_id in {"RPI_PICO_W", "ESP32_GENERIC-SPIRAM"}
