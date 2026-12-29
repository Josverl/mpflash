import logging

from mpflash.remote_board import _MPFlashLogHandler


def test_log_forwarding_failure_does_not_raise(mocker):
    handler = _MPFlashLogHandler()
    mocker.patch("mpflash.remote_board.log.log", side_effect=ValueError("bad level"))
    handle_error = mocker.patch.object(handler, "handleError")
    record = logging.LogRecord("mpremoteboard", logging.INFO, __file__, 1, "hello", None, None)

    handler.emit(record)

    handle_error.assert_called_once_with(record)
