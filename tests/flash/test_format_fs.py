"""Tests for the ``--format`` filesystem reformat feature."""

import ast
import weakref

import pytest

from mpflash.errors import MPFlashError
from mpflash.flash.format_fs import (
    FORMAT_SCRIPT,
    format_filesystem,
)
from mpflash.remote_board import MPFRemoteBoard

pytestmark = pytest.mark.mpflash


def test_format_bdev_device_script_is_valid_python():
    """The on-device format script must be valid Python."""
    source = FORMAT_SCRIPT.read_text(encoding="utf-8")
    ast.parse(source)
    assert "mkfs" in source


def _load_format_bdev_namespace():
    """Exec the on-device format script without running its trailing main()."""
    source = FORMAT_SCRIPT.read_text(encoding="utf-8")
    idx = source.rfind("\nmain()")
    if idx != -1:
        source = source[:idx]
    namespace: dict = {}
    exec(compile(source, str(FORMAT_SCRIPT), "exec"), namespace)
    return namespace


class _FakeLfs2:
    """Stand-in VfsLfs2 whose constructor succeeds (fs already littlefs2)."""

    def __init__(self, bdev, **kwargs):
        pass


class _FailingLfs2:
    def __init__(self, bdev, **kwargs):
        raise OSError("not littlefs")


class _FakeFat:
    def __init__(self, bdev, **kwargs):
        pass


def test_detect_fs_without_vfsfat_does_not_crash():
    """_detect_fs must not raise AttributeError when VfsFat is missing (nrf)."""

    class _VfsNoFat:  # a vfs module lacking VfsFat, as on some nrf builds
        VfsLfs2 = _FakeLfs2

    detect = _load_format_bdev_namespace()["_detect_fs"]
    assert detect(_VfsNoFat(), object()) is _FakeLfs2


def test_detect_fs_falls_back_to_fat_when_present():
    """When the device holds a FAT filesystem, VfsFat is detected."""

    class _VfsBoth:
        VfsLfs2 = _FailingLfs2
        VfsFat = _FakeFat

    detect = _load_format_bdev_namespace()["_detect_fs"]
    assert detect(_VfsBoth(), object()) is _FakeFat


def test_fs_class_prefers_mounted_fs_type():
    """The mounted filesystem's own type wins over probing the block device."""

    class _VfsBoth:
        VfsLfs2 = _FakeLfs2  # would succeed if probed
        VfsFat = _FakeFat

    class _MountedFat:
        def __repr__(self):
            return "<VfsFat>"

    fs_class = _load_format_bdev_namespace()["_fs_class"]
    assert fs_class(_VfsBoth(), _MountedFat(), object()) is _FakeFat


def test_target_mount_skips_rom_and_sd():
    """_target_mount returns the writable internal fs, skipping ROM and SD."""

    class _Fs:
        def __init__(self, name):
            self._name = name

        def __repr__(self):
            return self._name

    rom, sd, flash = _Fs("<VfsRom>"), _Fs("<VfsFat>"), _Fs("<VfsLfs2>")

    class _Vfs:
        @staticmethod
        def mount():
            return [(rom, "/rom"), (sd, "/sd"), (flash, "/flash")]

    fs, point = _load_format_bdev_namespace()["_target_mount"](_Vfs())
    assert (fs, point) == (flash, "/flash")


def test_get_bdev_polls_port_factory(monkeypatch):
    """_get_bdev instantiates the first available port block-device factory."""
    import sys
    import types

    sentinel = object()
    fake = types.ModuleType("mimxrt")
    monkeypatch.setattr(fake, "Flash", lambda: sentinel, raising=False)
    monkeypatch.setitem(sys.modules, "mimxrt", fake)

    assert _load_format_bdev_namespace()["_get_bdev"]() is sentinel


def test_get_bdev_falls_back_to_flashbdev(monkeypatch):
    """esp32 / esp8266 expose a ready-made bdev via flashbdev."""
    import sys
    import types

    sentinel = object()
    fake = types.ModuleType("flashbdev")
    monkeypatch.setattr(fake, "bdev", sentinel, raising=False)
    monkeypatch.setitem(sys.modules, "flashbdev", fake)

    assert _load_format_bdev_namespace()["_get_bdev"]() is sentinel


def test_main_releases_mounted_fs_before_mkfs():
    """The old VFS object must be collected before formatting its block device."""
    events: list[tuple[object, ...]] = []

    class _MountedFs:
        def __repr__(self):
            return "<VfsLfs2>"

    mounted_fs = _MountedFs()
    mounted_ref = weakref.ref(mounted_fs)

    class _FormattingLfs2:
        @staticmethod
        def mkfs(bdev, **kwargs):
            assert mounted_ref() is None
            events.append(("mkfs", bdev, kwargs))

        def __init__(self, bdev, **kwargs):
            events.append(("init", bdev, kwargs))

    class _Vfs:
        VfsLfs2 = _FormattingLfs2
        mounted: _MountedFs | None = mounted_fs

        @classmethod
        def mount(cls, *args):
            if args:
                events.append(("mount", *args))
                return None
            return [(cls.mounted, "/")]

        @classmethod
        def umount(cls, point):
            cls.mounted = None

    del mounted_fs
    namespace = _load_format_bdev_namespace()
    bdev = object()
    namespace["_vfs"] = lambda: _Vfs
    namespace["_get_bdev"] = lambda: bdev

    namespace["main"]()

    assert events[0] == ("mkfs", bdev, {"progsize": 256})
    assert events[-1][0] == "mount"


def _fakeboard(port="rp2", serialport="COM42"):
    board = MPFRemoteBoard(serialport)
    board.connected = True
    board.port = port
    board.board_id = "RPI_PICO"
    return board


def test_format_filesystem_rejects_unsupported_port():
    board = _fakeboard(port="webassembly")
    with pytest.raises(MPFlashError, match="not supported"):
        format_filesystem(board)


def test_format_filesystem_success(mocker):
    board = _fakeboard(port="rp2")
    m_run = mocker.patch.object(board, "run_command", return_value=(0, ["FORMAT: done\n"]))

    assert format_filesystem(board) is True
    m_run.assert_called_once()
    # the board runs the device-side format script
    cmd = m_run.call_args.args[0]
    assert cmd[0] == "run"
    assert cmd[1].endswith("format_bdev.py")
    assert m_run.call_args.kwargs["soft_reset"] is True


def test_format_filesystem_wraps_run_errors(mocker):
    board = _fakeboard(port="rp2")
    mocker.patch.object(board, "run_command", side_effect=TimeoutError("no response"))

    with pytest.raises(MPFlashError, match="no response"):
        format_filesystem(board)


def test_format_filesystem_device_error_raises(mocker):
    board = _fakeboard(port="rp2")
    mocker.patch.object(board, "run_command", return_value=(0, ["FORMAT: no filesystem block device found\n"]))

    with pytest.raises(MPFlashError, match="Failed to format"):
        format_filesystem(board)
