import json

import pytest
from click.testing import CliRunner
from pytest_mock import MockerFixture

# # module under test :
from mpflash import cli_main

# mark all tests
pytestmark = pytest.mark.mpflash


##########################################################################################
# list


@pytest.mark.parametrize(
    "id, ex_code, args",
    [
        ("1", 0, ["list"]),
        ("2", 0, ["list", "--json"]),
        ("3", 0, ["list", "--no-progress"]),
        ("4", 0, ["list", "--json", "--no-progress"]),
        ("5", 0, ["list", "--no-reset"]),
        ("6", 0, ["list", "--reset"]),
    ],
)
def test_mpflash_list(id, ex_code, args: list[str], mocker: MockerFixture):
    m_list_mcus = mocker.patch("mpflash.connected.list_mcus", return_value=[], autospec=True)
    m_show_mcus = mocker.patch("mpflash.list.show_mcus", return_value=None, autospec=True)

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, args, standalone_mode=True)
    assert result.exit_code == ex_code

    m_list_mcus.assert_called_once()
    if "--json" in args:
        assert json.loads(result.stdout) == []
    if "--no-progress" not in args and "--json" not in args:
        m_show_mcus.assert_called_once()
    else:
        m_show_mcus.assert_not_called()


def test_mpflash_list_probes_explicit_unenumerated_device(mocker: MockerFixture):
    mocker.patch("mpflash.common.platform.system", return_value="Linux")
    mocker.patch("mpflash.common.list_ports.comports", return_value=[])
    probe = mocker.patch("mpflash.connected.MPFRemoteBoard.get_mcu_info", autospec=True)

    result = CliRunner().invoke(cli_main.cli, ["list", "--serial", "/dev/pts/1", "--json", "--no-reset"])

    assert result.exit_code == 0
    assert json.loads(result.stdout)[0]["serialport"] == "/dev/pts/1"
    assert probe.call_count == 1
    assert probe.call_args.args[0].serialport == "/dev/pts/1"


def test_mpflash_list_reset_family_specific_commands(mocker: MockerFixture):
    class _Mcu:
        def __init__(self, family):
            self.family = family
            self.toml = {}
            self.run_command = mocker.Mock()

        def to_dict(self):
            return {"family": self.family}

    cp = _Mcu("circuitpython")
    unknown = _Mcu("unknown")
    mpy = _Mcu("micropython")

    mocker.patch("mpflash.connected.list_mcus", return_value=[cp, unknown, mpy], autospec=True)
    mocker.patch("mpflash.list.show_mcus", return_value=None, autospec=True)

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, ["list", "--no-progress", "--reset"], standalone_mode=True)

    assert result.exit_code == 0
    cp.run_command.assert_called_once_with(
        ["exec", "--no-follow", "import microcontroller,time;time.sleep(0.01);microcontroller.reset()"],
        soft_reset=True,
    )
    unknown.run_command.assert_not_called()
    mpy.run_command.assert_called_once_with("reset")


def test_mpflash_list_returns_one_when_all_ignored(mocker: MockerFixture):
    class _Mcu:
        family = "micropython"
        toml = {"mpflash": {"ignore": True}}

        def to_dict(self):
            return {}

    mocker.patch("mpflash.connected.list_mcus", return_value=[_Mcu()], autospec=True)
    mocker.patch("mpflash.list.show_mcus", return_value=None, autospec=True)

    runner = CliRunner()
    result = runner.invoke(cli_main.cli, ["list", "--no-progress", "--no-reset"], standalone_mode=False)

    assert result.exit_code == 0
    assert result.return_value == 1


@pytest.mark.parametrize("no_progress", [False, True])
def test_mpflash_list_json_preserves_metadata(mocker: MockerFixture, no_progress: bool) -> None:
    metadata = {
        "description": "source binding\nSHA256 " + "5" * 64 + '\t\r"quoted" \\path [bold] :smile:',
    }
    mcu = mocker.Mock()
    mcu.toml = metadata
    mcu.to_dict.return_value = {"toml": metadata}
    mocker.patch("mpflash.connected.list_mcus", return_value=[mcu], autospec=True)
    show_mcus = mocker.patch("mpflash.list.show_mcus", autospec=True)
    args = ["list", "--json", "--no-reset"]
    if no_progress:
        args.append("--no-progress")

    result = CliRunner().invoke(cli_main.cli, args)

    assert result.exit_code == 0
    assert json.loads(result.stdout) == [{"toml": metadata}]
    show_mcus.assert_not_called()
