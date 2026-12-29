from typing import Any
from unittest.mock import Mock

import pytest
from pytest_mock import MockerFixture

import mpflash.ask_input
from mpflash.ask_input import (
    _board_availability_notice,
    _make_completer,
    _port_meta,
    _split_board_variant,
    ask_missing_params,
    ask_mp_version,
    ask_port_board_variant,
    ask_serialport,
    filter_matching_boards,
)
from mpflash.common import DownloadParams, FlashParams

pytestmark = [pytest.mark.mpflash]


@pytest.mark.parametrize(
    "text, cursor",
    [("", 0), ("gEn", 3), ("GEN ignored", 3), ("A&B", 3), ("<", 1), ("\u0130", 1), ("line", 4), ("missing", 7)],
)
def test_literal_completions_preserve_questionary_rendering(text, cursor):
    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document
    from prompt_toolkit.formatted_text import HTML
    from questionary.prompts.autocomplete import WordCompleter

    choices = ["ESP32_GENERIC", "GENERIC-A&B", '<GENERIC> "quoted"', "\u0130_BOARD", "", "LINE\r\nBREAK"]
    meta = {"ESP32_GENERIC": "flash (.bin)", "GENERIC-A&B": "A&B <vendor>", "LINE\r\nBREAK": "line\r\nbreak"}
    expected = WordCompleter(
        choices,
        meta_information={choice: HTML("<text>{}</text>").format(value) for choice, value in meta.items()},
    )
    actual = _make_completer(choices, meta)
    document = Document(text, cursor_position=cursor)
    event = CompleteEvent(text_inserted=True)
    original = list(expected.get_completions(document, event))
    optimized = list(actual.get_completions(document, event))

    assert len(optimized) == len(original)
    for before, after in zip(original, optimized):
        assert after.text == before.text
        assert after.start_position == before.start_position
        assert after.display == before.display
        assert after.display_meta == before.display_meta
        assert after.style == before.style
        assert after.selected_style == before.selected_style


def test_autocomplete_still_rejects_empty_choices():
    with pytest.raises(ValueError, match="No choices"):
        mpflash.ask_input._ask_with_completion("Board?", [])


@pytest.mark.parametrize("ports", [["esp32", "custom-port"], []])
def test_port_metadata_reuses_supplied_choices(ports, mocker: MockerFixture):
    query = mocker.patch("mpflash.mpboard_id.known_ports", return_value=ports)
    expected = _port_meta()
    query.assert_called_once_with()
    query.reset_mock()

    assert _port_meta(ports) == expected

    query.assert_not_called()


@pytest.mark.parametrize("multi_select", [False, True])
def test_version_prompt_preserves_release_filtering_and_order(multi_select, session_fx, mocker: MockerFixture):
    versions = ["v1.24.1", "v9.99.0", "1.25.0", "v9.99.0-preview"]
    mocker.patch("mpflash.ask_input.micropython_versions", return_value=versions)
    completion = mocker.patch("mpflash.ask_input._ask_with_completion", return_value="v1.24.1")
    selection = mocker.patch("mpflash.ask_input._ask_select", return_value=["1.25.0", "v1.24.1"])

    result = ask_mp_version(multi_select, "download" if multi_select else "flash")

    expected_choices = ["v9.99.0-preview", "1.25.0", "v1.24.1"]
    if multi_select:
        selection.assert_called_once_with(expected_choices, prompt="Version(s) to download?", multi_select=True)
        assert result == ["1.25.0", "v1.24.1"]
        completion.assert_not_called()
    else:
        completion.assert_called_once_with("Version(s) to flash?", expected_choices)
        assert result == "v1.24.1"
        selection.assert_not_called()


@pytest.mark.parametrize("versions", [[], ["v9.99.0-preview"]])
def test_version_prompt_does_not_need_database_for_preview_only(versions, mocker: MockerFixture):
    mocker.patch("mpflash.ask_input.micropython_versions", return_value=versions)
    versions_query = mocker.patch("mpflash.ask_input.known_versions")
    completion = mocker.patch("mpflash.ask_input._ask_with_completion", return_value=None)

    assert ask_mp_version(False, "flash") is None

    completion.assert_called_once_with("Version(s) to flash?", versions)
    versions_query.assert_not_called()


@pytest.mark.parametrize(
    "detected_comports, expected_default",
    [
        (["COM40 wch.cn USB-SERIAL CH340 (COM40)"], "COM40 wch.cn USB-SERIAL CH340 (COM40)"),
        (["COM40 USB Serial", "COM41 USB Serial"], ""),
        ([], ""),
    ],
)
def test_ask_serialport_defaults_only_detected_port(
    detected_comports: list[str],
    expected_default: str,
    mocker: MockerFixture,
):
    mocker.patch.object(
        mpflash.ask_input.MPRemoteBoard,
        "connected_comports",
        return_value=detected_comports,
    )
    ask_with_completion = mocker.patch(
        "mpflash.ask_input._ask_with_completion",
        return_value=expected_default or "auto",
    )

    assert ask_serialport() == (expected_default or "auto")
    ask_with_completion.assert_called_once_with(
        "Serial port to use?",
        detected_comports + ["auto"],
        default=expected_default,
    )


def test_ask_port_board_variant_defaults_to_first_variant(
    mocker: MockerFixture,
):
    variants = ["ESP32_GENERIC", "ESP32_GENERIC-SPIRAM"]
    mocker.patch("mpflash.ask_input.known_ports", return_value=["esp32"])
    mocker.patch(
        "mpflash.ask_input.known_board_variants_dict",
        return_value={variant: "" for variant in variants},
    )
    mocker.patch("mpflash.ask_input._board_availability_notice", return_value="")
    ask_with_completion = mocker.patch(
        "mpflash.ask_input._ask_with_completion",
        side_effect=["esp32", "ESP32_GENERIC", variants[0]],
    )

    result = ask_port_board_variant(
        multi_select=False,
        action="flash",
        answers={"versions": ["stable"]},
    )

    assert result == ("esp32", ["ESP32_GENERIC"], "")
    assert ask_with_completion.call_args_list[-1] == mocker.call(
        "Variant to flash?",
        variants,
        default=variants[0],
    )


@pytest.mark.parametrize(
    "cancelled, kwargs",
    [
        ("ask_serialport", {}),
        ("ask_mp_version", {}),
        ("ask_mp_port", {"ask_board": False, "ask_for_port": True}),
    ],
)
def test_ask_missing_params_cancelled_prompt(cancelled, kwargs, mocker: MockerFixture):
    mocker.patch("mpflash.ask_input.config._interactive", True)
    mocker.patch("mpflash.ask_input.ask_serialport", return_value="COM1")
    mocker.patch("mpflash.ask_input.ask_mp_version", return_value="1.24.0")
    mocker.patch(f"mpflash.ask_input.{cancelled}", return_value=None)
    params = FlashParams(versions=["?"], boards=["RPI_PICO"], serial=["?"])

    assert ask_missing_params(params, **kwargs) == []


@pytest.mark.parametrize(
    "answers, expected",
    [
        (["NOPE", "ESP32_GENERIC-SPIRAM"], (["ESP32_GENERIC"], "SPIRAM")),
        ([None], (None, None)),
    ],
)
def test_ask_port_board_variant_variant_prompt(answers, expected, mocker: MockerFixture):
    """Unknown variants are asked again, and the prompt can be cancelled."""
    variants = {"ESP32_GENERIC": "", "ESP32_GENERIC-SPIRAM": ""}
    mocker.patch("mpflash.ask_input.known_board_variants_dict", return_value=variants)
    mocker.patch("mpflash.ask_input._board_availability_notice", return_value="")
    ask = mocker.patch("mpflash.ask_input._ask_with_completion", side_effect=["ESP32_GENERIC", *answers])

    result = ask_port_board_variant(multi_select=False, action="flash", answers={"versions": []}, selected_port="esp32")

    assert result == ("esp32", *expected)
    assert ask.call_count == 1 + len(answers)


def test_ask_missing_params_no_interactivity(mocker: MockerFixture):
    # Make sure that no prompts are called when interactive is False

    # mocker.patch.dict("os.environ", {"GITHUB_ACTIONS": "false"})
    mocker.patch("mpflash.ask_input.config._interactive", False)

    input: dict[str, Any] = {
        "versions": ["?"],
        "boards": ["?"],
        "clean": True,
        "force": False,
    }
    params = DownloadParams(**input)
    result = ask_missing_params(params)
    # Should return original params without modification (no prompts called)
    assert result is params


@pytest.mark.parametrize(
    "id, download, input, serial_return, versions_return, port_boards_variant_return, check",
    [
        (
            "10 D -v ? -b ?",
            True,
            {
                "versions": ["?"],
                "boards": ["?"],
                "clean": True,
                "force": False,
            },
            None,  # ask_serialport not called for download
            ["1.14.0"],  # ask_mp_version return
            ("esp32", ["OTHER_BOARD"], ""),  # ask_port_board_variant return (port, boards, variant)
            {
                "versions": ["1.14.0"],
                "boards": ["OTHER_BOARD"],
            },
        ),
        (
            "11 D -v ? -b ? -b SEEED_WIO_TERMINAL",
            True,
            {
                "versions": ["?"],
                "boards": ["?", "SEEED_WIO_TERMINAL"],
                "clean": True,
                "force": False,
            },
            None,
            ["1.14.0"],
            ("esp32", ["OTHER_BOARD"], ""),
            {
                "versions": ["1.14.0"],
                "boards": ["OTHER_BOARD", "SEEED_WIO_TERMINAL"],
            },
        ),
        (
            "20 D select version",
            True,
            {
                "versions": ["?"],
                "boards": ["SEEED_WIO_TERMINAL"],
                "clean": True,
                "force": False,
            },
            None,
            ["1.22.0"],
            None,  # ask_port_board_variant not called (boards already set)
            {"versions": ["1.22.0"]},
        ),
        # versions as string
        (
            "21 D version string",
            True,
            {
                "versions": ["preview"],
                "boards": ["?"],
                "clean": True,
                "force": False,
            },
            None,
            None,  # ask_mp_version not called (versions already set)
            ("esp32", ["SEEED_WIO_TERMINAL"], ""),
            {"versions": ["preview"]},
        ),
        (
            "22 D -v preview -v ?",
            True,
            {
                "versions": ["preview", "?"],
                "boards": ["SEEED_WIO_TERMINAL"],
                "clean": True,
                "force": False,
            },
            None,
            "1.14.0",  # string return (not list)
            None,  # ask_port_board_variant not called
            {"versions": ["preview", "1.14.0"]},
        ),
        (
            "30 D no boards",
            True,
            {
                "versions": ["stable"],
                "boards": [],
                "clean": True,
                "force": False,
            },
            None,
            None,  # ask_mp_version not called
            ("esp32", ["SEEED_WIO_TERMINAL", "FAKE_BOARD"], ""),
            {
                # "versions": ["stable"]
            },
        ),
        # flash — variant empty
        (
            "50 F -b ? -v preview",
            False,
            {
                "versions": ["preview"],
                "boards": ["?"],
                "serial": [],
                "erase": True,
                "bootloader": "auto",
                "cpu": "",
            },
            "COM4",
            None,  # ask_mp_version not called
            ("esp32", ["SEEED_WIO_TERMINAL"], ""),
            {},
        ),
        # flash — variant set
        (
            "51 F -b ? -v preview with variant",
            False,
            {
                "versions": ["preview"],
                "boards": ["?"],
                "serial": [],
                "erase": True,
                "bootloader": "auto",
                "cpu": "",
            },
            "COM4",
            None,
            ("esp32", ["ESP32_GENERIC"], "SPIRAM"),  # variant returned
            {"variant": "SPIRAM"},
        ),
        # Check that the port description is trimmed
        (
            "60 F -b ? -v preview",
            False,
            {
                "versions": ["preview"],
                "boards": ["?"],
                "serial": [],
                "erase": True,
                "bootloader": "auto",
                "cpu": "",
            },
            "COM4 Manufacturer Description",
            None,  # ask_mp_version not called
            ("esp32", ["SEEED_WIO_TERMINAL"], ""),
            {
                "serial": ["COM4"],
            },
        ),
    ],
)
def test_ask_missing_params_with_interactivity(
    id: str,
    download: bool,
    input: dict,
    serial_return,
    versions_return,
    port_boards_variant_return,
    check: dict,
    mocker: MockerFixture,
):
    params: DownloadParams | FlashParams
    if download:
        params = DownloadParams(**input)
    else:
        params = FlashParams(**input)

    # make sure we can be interactive during testing, even in CI
    mocker.patch.dict("os.environ", {"GITHUB_ACTIONS": "false"})
    mocker.patch("mpflash.ask_input.config._interactive", True)
    mocker.patch.object(type(mpflash.ask_input.config), "interactive", new_callable=lambda: property(lambda self: True))

    # Mock each helper function individually
    m_serialport: Mock = mocker.patch("mpflash.ask_input.ask_serialport", return_value=serial_return)
    m_mp_version: Mock = mocker.patch("mpflash.ask_input.ask_mp_version", return_value=versions_return)
    if port_boards_variant_return is not None:
        m_port_board_variant: Mock = mocker.patch(
            "mpflash.ask_input.ask_port_board_variant",
            return_value=port_boards_variant_return,
        )
    else:
        m_port_board_variant = mocker.patch(
            "mpflash.ask_input.ask_port_board_variant",
            return_value=(None, None, None),
        )

    result = ask_missing_params(params)

    # Verify helpers were called as expected
    if not download and (not input.get("serial") or "?" in (input.get("serial") or [])):
        m_serialport.assert_called_once()
    else:
        m_serialport.assert_not_called()

    if input.get("versions") == [] or "?" in (input.get("versions") or []):
        m_mp_version.assert_called_once()

    boards_need_asking = not input.get("boards") or "?" in (input.get("boards") or [])
    if boards_need_asking and port_boards_variant_return is not None:
        m_port_board_variant.assert_called_once()
    elif not boards_need_asking:
        m_port_board_variant.assert_not_called()

    # explicit checks
    for key in check:
        if isinstance(check[key], list):
            assert getattr(result, key), f"{key} should be in result"
            assert sorted(getattr(result, key)) == sorted(check[key])
        else:
            assert getattr(result, key) == check[key]


# ---------------------------------------------------------------------------
# Unit tests for _split_board_variant
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "board_id, expected_board, expected_variant",
    [
        ("ESP32_GENERIC-SPIRAM", "ESP32_GENERIC", "SPIRAM"),
        ("ESP32_GENERIC-OTA", "ESP32_GENERIC", "OTA"),
        ("PYBV10-dp-thread", "PYBV10", "dp-thread"),  # variant with hyphen
        ("ESP32_GENERIC", "ESP32_GENERIC", ""),  # no variant
        ("PICO_W", "PICO_W", ""),  # underscores only
        ("ESP32_GENERIC_S3-SPIRAM_OCT", "ESP32_GENERIC_S3", "SPIRAM_OCT"),
    ],
)
def test_split_board_variant(board_id: str, expected_board: str, expected_variant: str):
    """Test that board_id is correctly split into base board and variant."""
    board, variant = _split_board_variant(board_id)
    assert board == expected_board
    assert variant == expected_variant


@pytest.mark.parametrize(
    "requested_versions, expected",
    [
        (
            ["v2.0.0-preview", "v1.9.0"],
            "NEW_BOARD-PREVIEW_VARIANT is only available for v2.0.0-preview among the selected releases.",
        ),
        (["v2.0.0-preview"], ""),
        (
            ["v1.9.0"],
            "NEW_BOARD-PREVIEW_VARIANT is not available for the selected release(s): v1.9.0.",
        ),
    ],
)
def test_board_availability_notice(
    requested_versions: list[str],
    expected: str,
    mocker: MockerFixture,
):
    """Report availability across selected stable and preview releases."""
    versions_query = mocker.patch(
        "mpflash.ask_input.known_versions",
        return_value=["v2.0.0-preview"],
    )

    notice = _board_availability_notice(
        "NEW_BOARD-PREVIEW_VARIANT",
        "test",
        requested_versions,
    )

    assert notice == expected
    if requested_versions:
        versions_query.assert_called_once_with("test", board_id="NEW_BOARD-PREVIEW_VARIANT")
    else:
        versions_query.assert_not_called()


@pytest.mark.parametrize(
    "port, versions, expected_fallback",
    [
        ("rp2", ["stable"], True),  # Should fallback to previous stable versions
        ("rp2", ["preview"], True),  # Should fallback to preview and recent stable
        ("esp32", ["v1.26.1"], True),  # Should fallback for specific new version
        ("stm32", ["v1.20.0"], False),  # Should find boards (assuming this version exists in DB)
    ],
)
def test_filter_matching_boards_fallback(port: str, versions: list, expected_fallback: bool, mocker: MockerFixture, session_fx):
    """Test that filter_matching_boards falls back to previous versions when no boards found."""

    # Mock the dependencies
    mock_micropython_versions = mocker.patch("mpflash.ask_input.micropython_versions")
    mock_micropython_versions.return_value = [
        "v1.20.0",
        "v1.21.0",
        "v1.22.0",
        "v1.23.0",
        "v1.24.0",
        "v1.25.0",
        "v1.26.0",
        "v1.26.1",
        "v1.27.0-preview",
    ]

    mock_known_stored_boards = mocker.patch("mpflash.ask_input.known_stored_boards")

    if expected_fallback:
        # First call returns empty (simulating no boards for new version)
        # Second call returns some boards (simulating fallback success)
        mock_known_stored_boards.side_effect = [
            [],  # No boards found for requested version
            [("v1.25.0 PICO_W                          Raspberry Pi Pico W", "PICO_W")],  # Fallback boards
        ]
    else:
        # Single call returns boards (no fallback needed)
        mock_known_stored_boards.return_value = [("v1.20.0 PICO                            Raspberry Pi Pico", "PICO")]

    answers = {"port": port, "versions": versions}

    result = filter_matching_boards(answers)

    # Should always return some boards (either original or fallback)
    assert len(result) > 0
    assert all(isinstance(item, tuple) and len(item) == 2 for item in result)

    if expected_fallback:
        # Should have called known_stored_boards twice (original + fallback)
        assert mock_known_stored_boards.call_count == 2
        # First call with original versions
        first_call_versions = mock_known_stored_boards.call_args_list[0][0][1]
        # Second call should have different (fallback) versions
        second_call_versions = mock_known_stored_boards.call_args_list[1][0][1]
        assert first_call_versions != second_call_versions
    else:
        # Should have called known_stored_boards only once
        assert mock_known_stored_boards.call_count == 1


def test_filter_matching_boards_stable_version_mapping(mocker: MockerFixture):
    """Test that 'stable' is correctly mapped to the latest stable version."""

    mock_micropython_versions = mocker.patch("mpflash.ask_input.micropython_versions")
    mock_micropython_versions.return_value = ["v1.24.0", "v1.25.0", "v1.26.0", "v1.26.1", "v1.27.0-preview"]

    mock_known_stored_boards = mocker.patch("mpflash.ask_input.known_stored_boards")
    mock_known_stored_boards.return_value = [("v1.26.0 PICO                            Raspberry Pi Pico", "PICO")]

    answers = {"port": "rp2", "versions": ["stable"]}

    result = filter_matching_boards(answers)

    # Should call with the latest stable version (v1.26.1 - second to last in the list)
    mock_known_stored_boards.assert_called()
    called_versions = mock_known_stored_boards.call_args[0][1]
    assert "v1.26.1" in called_versions


def test_filter_matching_boards_preview_version_mapping(mocker: MockerFixture):
    """Test that 'preview' is correctly mapped to preview and stable versions."""

    mock_micropython_versions = mocker.patch("mpflash.ask_input.micropython_versions")
    mock_micropython_versions.return_value = ["v1.24.0", "v1.25.0", "v1.26.0", "v1.26.1", "v1.27.0-preview"]

    mock_known_stored_boards = mocker.patch("mpflash.ask_input.known_stored_boards")
    mock_known_stored_boards.return_value = [("v1.27.0-preview PICO                    Raspberry Pi Pico", "PICO")]

    answers = {"port": "rp2", "versions": ["preview"]}

    result = filter_matching_boards(answers)

    # Should call with both preview and latest stable
    mock_known_stored_boards.assert_called()
    called_versions = mock_known_stored_boards.call_args[0][1]
    assert "v1.27.0-preview" in called_versions  # latest preview
    assert "v1.26.1" in called_versions  # latest stable


def test_filter_matching_boards_no_fallback_success(mocker: MockerFixture):
    """Test behavior when both original and fallback fail to find boards."""

    mock_micropython_versions = mocker.patch("mpflash.ask_input.micropython_versions")
    mock_micropython_versions.return_value = ["v1.26.0", "v1.26.1", "v1.27.0-preview"]

    mock_known_stored_boards = mocker.patch("mpflash.ask_input.known_stored_boards")
    mock_known_stored_boards.return_value = []  # Always return empty

    answers = {"port": "unknown_port", "versions": ["v1.26.1"]}

    result = filter_matching_boards(answers)

    # Should return a "No boards found" message
    assert len(result) == 1
    assert "No unknown_port boards found" in result[0][0]
    assert result[0][1] == ""
