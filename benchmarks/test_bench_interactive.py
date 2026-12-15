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


@pytest.mark.parametrize("text, expected_count", [("board", 500), ("0499", 1)], ids=["many_matches", "filtered"])
def test_autocomplete_filter(benchmark, monkeypatch, text, expected_count):
    from prompt_toolkit.application import Application, create_app_session
    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document
    from prompt_toolkit.input import DummyInput
    from prompt_toolkit.output import DummyOutput

    completers = []

    def run(application, **kwargs):
        completers.append(application.current_buffer.completer)
        return "BOARD_0000_GENERIC"

    monkeypatch.setattr(Application, "run", run)
    choices = [f"BOARD_{i:04d}_GENERIC" for i in range(500)]
    with create_app_session(input=DummyInput(), output=DummyOutput()):
        ask_input._ask_with_completion("Board?", choices)

    document = Document(text)
    event = CompleteEvent(text_inserted=True)
    completer = completers[0]

    def complete():
        return list(completer.get_completions(document, event))

    completions = benchmark(complete)
    assert len(completions) == expected_count
    assert completions[-1].text == "BOARD_0499_GENERIC"
