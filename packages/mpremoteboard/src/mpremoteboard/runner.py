"""Run subprocess commands with tagged logging and bounded cleanup."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Thread

DEFAULT = object()
log = logging.getLogger(__name__)

LogTagList = list[str]
OutputCallback = Callable[[str, str], None]


@dataclass
class LogTags:
    reset_tags: LogTagList
    error_tags: LogTagList
    warning_tags: LogTagList
    success_tags: LogTagList
    ignore_tags: LogTagList


DEFAULT_RESET_TAGS = [
    "rst cause:1, boot mode:",
    "rst cause:2, boot mode:",
    "rst cause:3, boot mode:",
    "rst cause:4, boot mode:",
    "boot.esp32: PRO CPU has been reset by WDT.",
    "rst:0x10 (RTCWDT_RTC_RESET)",
]
DEFAULT_ERROR_TAGS = ["Traceback ", "Error: ", "Exception: ", "ERROR :", "CRIT  :"]
DEFAULT_WARNING_TAGS = ["WARN  :", "TRACE :"]
DEFAULT_SUCCESS_TAGS = ["Done", "File saved", "File removed", "File renamed"]
DEFAULT_IGNORE_TAGS = ['  File "<stdin>",', "mpremote: rm -r: cannot remove :/ Operation not permitted"]


def _read_stream(stream_name: str, stream, events: Queue[tuple[str, bytes | None, BaseException | None]]) -> None:
    try:
        while True:
            chunk = stream.readline()
            if not chunk:
                break
            events.put((stream_name, chunk, None))
    except BaseException as exc:
        events.put((stream_name, None, exc))
    finally:
        events.put((stream_name, None, None))


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (AttributeError, ProcessLookupError, PermissionError):
        proc.kill()


def run(
    cmd: list[str],
    timeout: float = 60,
    log_errors: bool = True,
    no_info: bool = False,
    *,
    log_warnings: bool = False,
    reset_tags: LogTagList | None = None,
    error_tags: LogTagList | None = None,
    warning_tags: LogTagList | None = None,
    success_tags: LogTagList | None = None,
    ignore_tags: LogTagList | None = None,
    output_callback: OutputCallback | None = None,
    stdout_callback: OutputCallback | None = None,
    stderr_callback: OutputCallback | None = None,
) -> tuple[int, list[str]]:
    """Run a command, returning its exit code and lossless stdout lines.

    Callbacks receive ``("stdout", line)`` or ``("stderr", line)`` before
    tagged logging. Lines retain their original newline and blank lines.
    """
    reset_tags = DEFAULT_RESET_TAGS if reset_tags is None else reset_tags
    error_tags = DEFAULT_ERROR_TAGS if error_tags is None else error_tags
    warning_tags = DEFAULT_WARNING_TAGS if warning_tags is None else warning_tags
    success_tags = DEFAULT_SUCCESS_TAGS if success_tags is None else success_tags
    ignore_tags = DEFAULT_IGNORE_TAGS if ignore_tags is None else ignore_tags

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=False,
            start_new_session=os.name == "posix",
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Failed to start {cmd[0]}") from exc

    events: Queue[tuple[str, bytes | None, BaseException | None]] = Queue()
    threads = [
        Thread(target=_read_stream, args=("stdout", proc.stdout, events), daemon=True),
        Thread(target=_read_stream, args=("stderr", proc.stderr, events), daemon=True),
    ]
    for thread in threads:
        thread.start()

    output: list[str] = []
    finished_streams = set()
    deadline = None if timeout == 0 else time.monotonic() + timeout
    failure: BaseException | None = None
    timed_out = False
    cleanup_deadline: float | None = None

    def terminate() -> None:
        nonlocal cleanup_deadline
        _terminate_process_tree(proc)
        if cleanup_deadline is None:
            cleanup_deadline = time.monotonic() + 1

    def handle_event(stream_name: str, payload: bytes | None, stream_error: BaseException | None) -> None:
        nonlocal failure
        if stream_error is not None:
            failure = stream_error
            return
        if payload is None:
            finished_streams.add(stream_name)
            return
        try:
            line = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            failure = exc
            return
        if output_callback is not None:
            output_callback(stream_name, line)
        callback = stdout_callback if stream_name == "stdout" else stderr_callback
        if callback is not None:
            callback(stream_name, line)
        if stream_name == "stdout":
            output.append(line)
        if not line.strip():
            return
        clean_line = line.replace("\x1b[1A", "").rstrip("\n")
        if stream_name == "stderr":
            if log_errors and not any(tag in clean_line for tag in ignore_tags):
                log.warning(clean_line)
            return
        if any(tag in clean_line for tag in reset_tags):
            failure = RuntimeError("Board reset detected")
        elif any(tag in clean_line for tag in error_tags):
            if log_errors:
                log.error(clean_line)
        elif any(tag in clean_line for tag in warning_tags):
            log.warning(clean_line)
        elif any(tag in clean_line for tag in success_tags):
            log.info(clean_line)
        elif not any(tag in clean_line for tag in ignore_tags) and not no_info:
            if clean_line.startswith(("INFO  : ", "WARN  : ", "ERROR : ")):
                clean_line = clean_line[8:].lstrip()
            log.info(clean_line)

    try:
        while len(finished_streams) < 2 or proc.poll() is None:
            if failure is not None:
                terminate()
            elif deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                if log_warnings:
                    log.warning(f"Command {cmd} timed out after {timeout} seconds")
                terminate()
            if cleanup_deadline is not None and time.monotonic() >= cleanup_deadline:
                break
            try:
                stream_name, payload, stream_error = events.get(timeout=0.05)
            except Empty:
                if proc.poll() is not None and all(not thread.is_alive() for thread in threads):
                    break
                continue
            handle_event(stream_name, payload, stream_error)
    finally:
        if proc.poll() is None:
            terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            _terminate_process_tree(proc)
            proc.wait(timeout=1)
        for thread, pipe in zip(threads, (proc.stdout, proc.stderr)):
            thread.join(timeout=1)
            if not thread.is_alive() and pipe is not None and not pipe.closed:
                pipe.close()

    if timed_out:
        raise TimeoutError(f"Command {cmd} timed out after {timeout} seconds")
    if failure is not None:
        raise failure
    return proc.returncode or 0, output
