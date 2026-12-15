"""Prepare interactive choices without waiting for keyboard input or network access."""

import pytest

from mpflash import ask_input

VERSIONS = ["v1.18.0", "v1.20.0", "v1.24.1", "v1.25.0", "v1.26.0-preview"]


@pytest.mark.parametrize("multi_select", [False, True], ids=["flash", "download"])
def test_version_prompt(benchmark, board_db, monkeypatch, multi_select):
    monkeypatch.setattr(ask_input, "micropython_versions", lambda: VERSIONS.copy())
    monkeypatch.setattr(ask_input, "_ask_with_completion", lambda prompt, choices: choices[0])
    monkeypatch.setattr(ask_input, "_ask_select", lambda choices, **kwargs: [choices[0]])

    result = benchmark(ask_input.ask_mp_version, multi_select, "download" if multi_select else "flash")
    assert result == (["v1.26.0-preview"] if multi_select else "v1.26.0-preview")


@pytest.mark.parametrize("multi_select", [False, True], ids=["flash", "download"])
def test_board_prompt(benchmark, board_db, monkeypatch, multi_select):
    monkeypatch.setattr(
        ask_input,
        "_ask_with_completion",
        lambda prompt, choices, **kwargs: "esp32" if prompt.startswith("Port") else "ESP32_GENERIC",
    )
    monkeypatch.setattr(ask_input, "_ask_select", lambda choices, **kwargs: ["ESP32_GENERIC", "ESP32_GENERIC-SPIRAM"])

    result = benchmark(
        ask_input.ask_port_board_variant,
        multi_select=multi_select,
        action="download" if multi_select else "flash",
        answers={"versions": ["v1.24.1", "v1.25.0"]},
    )
    expected_boards = ["ESP32_GENERIC", "ESP32_GENERIC-SPIRAM"] if multi_select else ["ESP32_GENERIC"]
    assert result == ("esp32", expected_boards, "")
