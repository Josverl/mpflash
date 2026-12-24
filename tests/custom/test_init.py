import sqlite3
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, Mock, patch

import pytest
from peewee import IntegrityError, SqliteDatabase
from pytest_mock import MockerFixture

from mpflash.custom import add_firmware, copy_firmware
from mpflash.db.models import Firmware
from mpflash.errors import MPFlashError

pytestmark = [pytest.mark.mpflash]


@pytest.fixture
def mock_config():
    """Mock config with temporary firmware folder."""
    with patch("mpflash.custom.config") as mock_cfg:
        mock_cfg.firmware_folder = Path("/tmp/firmware")
        yield mock_cfg


@pytest.fixture
def sample_fw_info():
    """Sample firmware info dictionary."""
    return {
        "board_id": "esp32_generic",
        "version": "v1.21.0",
        "port": "esp32",
        "firmware_file": "esp32/firmware_test.bin",
        "source": "local",
        "description": "Test firmware",
    }


@pytest.fixture
def temp_source_file(tmp_path):
    """Create a temporary source firmware file."""
    source_file = tmp_path / "source_firmware.bin"
    source_file.write_bytes(b"fake firmware content")
    return source_file


@pytest.fixture
def mock_db(mocker):
    """Mock Peewee database operations for add_firmware tests."""
    # Mock database.atomic() context manager
    mock_atomic = MagicMock()
    mock_atomic.__enter__ = MagicMock(return_value=None)
    mock_atomic.__exit__ = MagicMock(return_value=False)
    mocker.patch("mpflash.custom.add.database.atomic", return_value=mock_atomic)

    # Return a mock that can be configured per-test
    mock_select = MagicMock()
    mock_select.where.return_value = mock_select
    mock_select.first.return_value = None  # default: no existing firmware
    mocker.patch.object(Firmware, "select", return_value=mock_select)
    return mock_select


class TestAddFirmware:
    """Test cases for add_firmware function."""

    def test_add_firmware_success(
        self,
        temp_source_file,
        sample_fw_info,
        mock_config,
        mock_db,
        mocker: MockerFixture,
    ):
        """Test successful firmware addition."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)
        mock_save = mocker.patch.object(Firmware, "save")

        result = add_firmware(temp_source_file, sample_fw_info)

        assert result is True
        mock_save.assert_called_once()

    def test_add_firmware_source_not_exists(self, sample_fw_info, mock_config):
        """Test add_firmware with non-existent source file."""
        non_existent_path = Path("/non/existent/file.bin")

        result = add_firmware(non_existent_path, sample_fw_info)

        assert result is False

    def test_add_firmware_missing_board_id(self, temp_source_file, mock_config, mock_db, mocker: MockerFixture):
        """Test add_firmware with missing board_id."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)
        fw_info = {
            "version": "v1.21.0",
            "port": "esp32",
            "firmware_file": "esp32/firmware_test.bin",
            "source": "local",
        }

        result = add_firmware(temp_source_file, fw_info)

        assert result is False

    def test_add_firmware_copy_fails(
        self,
        temp_source_file,
        sample_fw_info,
        mock_config,
        mock_db,
        mocker: MockerFixture,
    ):
        """Test add_firmware when copy_firmware fails."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=False)

        result = add_firmware(temp_source_file, sample_fw_info)

        assert result is False

    def test_add_firmware_existing_without_force(
        self,
        temp_source_file,
        sample_fw_info,
        mock_config,
        mock_db,
        mocker: MockerFixture,
    ):
        """Test add_firmware with existing firmware and force=False."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)

        # Configure mock to return an existing firmware
        existing_fw = MagicMock(spec=Firmware)
        mock_db.first.return_value = existing_fw

        result = add_firmware(temp_source_file, sample_fw_info, force=False)

        assert result is False
        existing_fw.save.assert_not_called()

    def test_add_firmware_existing_with_force(
        self,
        temp_source_file,
        sample_fw_info,
        mock_config,
        mock_db,
        mocker: MockerFixture,
    ):
        """Test add_firmware with existing firmware and force=True."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)

        # Configure mock to return an existing firmware
        existing_fw = MagicMock(spec=Firmware)
        mock_db.first.return_value = existing_fw

        result = add_firmware(temp_source_file, sample_fw_info, force=True)

        assert result is True
        existing_fw.save.assert_called_once()

    def test_add_firmware_custom_flag(
        self,
        temp_source_file,
        sample_fw_info,
        mock_config,
        mock_db,
        mocker: MockerFixture,
    ):
        """Test add_firmware with custom=True."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)
        mock_save = mocker.patch.object(Firmware, "save")

        result = add_firmware(temp_source_file, sample_fw_info, custom=True)

        assert result is True
        mock_save.assert_called_once()

    @pytest.mark.parametrize("error_type", [sqlite3.DatabaseError, IntegrityError])
    @pytest.mark.parametrize("operation", ["select", "save"])
    def test_add_firmware_database_error(
        self,
        temp_source_file: Path,
        sample_fw_info: dict,
        mock_config: MagicMock,
        mock_db: MagicMock,
        mocker: MockerFixture,
        error_type: type[Exception],
        operation: str,
    ) -> None:
        """Test add_firmware with database error."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)
        mocker.patch.object(
            Firmware,
            operation,
            side_effect=error_type("DB Error"),
        )

        with pytest.raises(MPFlashError, match="Failed to add firmware.*DB Error") as exc_info:
            add_firmware(temp_source_file, sample_fw_info)
        assert isinstance(exc_info.value.__cause__, error_type)

    @pytest.mark.parametrize("custom_value", [True, False])
    def test_add_firmware_custom_query_logic(
        self,
        temp_source_file,
        sample_fw_info,
        mock_config,
        mock_db,
        custom_value,
        mocker: MockerFixture,
    ):
        """Test different query logic for custom vs non-custom firmware."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)
        mocker.patch.object(Firmware, "save")

        result = add_firmware(temp_source_file, sample_fw_info, custom=custom_value)

        assert result is True
        cast(Mock, Firmware.select).assert_called()

    def test_add_firmware_expanduser_path(self, sample_fw_info, mock_config, mock_db, mocker: MockerFixture, tmp_path):
        """Test add_firmware with path containing ~ (user home)."""
        source_file = tmp_path / "firmware.bin"
        source_file.write_bytes(b"test firmware")

        mock_expanduser = mocker.patch.object(Path, "expanduser")
        mock_expanduser.return_value = source_file.absolute()

        mocker.patch("mpflash.custom.copy_firmware", return_value=True)
        mocker.patch.object(Firmware, "save")

        home_path = Path("~/firmware.bin")
        result = add_firmware(home_path, sample_fw_info)

        assert result is True
        mock_expanduser.assert_called_once()

    def test_add_firmware_invalid_fw_info_type(self, temp_source_file, mock_config, mocker: MockerFixture):
        """Test add_firmware with invalid firmware info that can't create Firmware object."""
        mocker.patch("mpflash.custom.copy_firmware", return_value=True)
        # Mock select so we don't need DB
        mock_select = MagicMock()
        mock_select.where.return_value = mock_select
        mock_select.first.return_value = None
        mocker.patch(
            "mpflash.custom.add.database.atomic",
            return_value=MagicMock(
                __enter__=MagicMock(return_value=None),
                __exit__=MagicMock(return_value=False),
            ),
        )
        invalid_fw_info = {
            "board_id": "test_board",
            "invalid_field": "invalid_value",
        }

        with pytest.raises(TypeError):
            add_firmware(temp_source_file, invalid_fw_info)


class TestCopyFirmware:
    """Test cases for copy_firmware function."""

    def test_copy_firmware_success(self, tmp_path):
        """Test successful firmware copy."""
        source = tmp_path / "source.bin"
        source.write_bytes(b"test firmware")

        target = tmp_path / "target" / "firmware.bin"

        result = copy_firmware(source, target)

        assert result is True
        assert target.exists()
        assert target.read_bytes() == b"test firmware"

    def test_copy_firmware_source_not_exists(self, tmp_path):
        """Test copy_firmware with non-existent source."""
        source = tmp_path / "non_existent.bin"
        target = tmp_path / "target.bin"

        result = copy_firmware(source, target)

        assert result is False
        assert not target.exists()

    def test_copy_firmware_target_exists_no_force(self, tmp_path):
        """Test copy_firmware when target exists and force=False."""
        source = tmp_path / "source.bin"
        source.write_bytes(b"new content")

        target = tmp_path / "target.bin"
        target.write_bytes(b"old content")

        result = copy_firmware(source, target, force=False)

        assert result is False
        assert target.read_bytes() == b"old content"

    def test_copy_firmware_target_exists_with_force(self, tmp_path):
        """Test copy_firmware when target exists and force=True."""
        source = tmp_path / "source.bin"
        source.write_bytes(b"new content")

        target = tmp_path / "target.bin"
        target.write_bytes(b"old content")

        result = copy_firmware(source, target, force=True)

        assert result is True
        assert target.read_bytes() == b"new content"

    def test_copy_firmware_creates_parent_dirs(self, tmp_path):
        """Test copy_firmware creates parent directories."""
        source = tmp_path / "source.bin"
        source.write_bytes(b"test content")

        target = tmp_path / "deep" / "nested" / "path" / "firmware.bin"

        result = copy_firmware(source, target)

        assert result is True
        assert target.exists()
        assert target.parent.exists()

    def test_copy_firmware_non_path_source(self, tmp_path):
        """Test copy_firmware with non-Path source (edge case)."""
        source = "invalid_source"
        target = tmp_path / "target.bin"

        result = copy_firmware(source, target)  # type: ignore

        assert result is None

    def test_copy_firmware_large_file(self, tmp_path):
        """Test copy_firmware with larger file."""
        source = tmp_path / "large.bin"
        large_content = b"A" * 10000
        source.write_bytes(large_content)

        target = tmp_path / "target.bin"

        result = copy_firmware(source, target)

        assert result is True
        assert target.exists()
        assert target.read_bytes() == large_content

    def test_copy_firmware_special_characters_in_path(self, tmp_path):
        """Test copy_firmware with special characters in file paths."""
        source = tmp_path / "firmware with spaces.bin"
        source.write_bytes(b"test content")

        target = tmp_path / "target with spaces & symbols!.bin"

        result = copy_firmware(source, target)

        assert result is True
        assert target.exists()
        assert target.read_bytes() == b"test content"


class TestIntegration:
    """Integration tests for the custom module functions."""

    @pytest.mark.parametrize(
        "stored_metadata,custom",
        [
            ({"custom": False}, False),
            ({"custom": True, "port": ""}, False),
            ({"custom": True, "custom_id": "old@branch"}, True),
        ],
    )
    def test_force_updates_matching_primary_key(
        self,
        tmp_path: Path,
        temp_source_file: Path,
        sample_fw_info: dict,
        db_mem: SqliteDatabase,
        mocker: MockerFixture,
        stored_metadata: dict,
        custom: bool,
    ) -> None:
        fw_info = {**sample_fw_info, "custom": True, "custom_id": "esp32_generic@main", "build": 7}
        stored_info = {**fw_info, **stored_metadata, "description": "Old firmware", "source": "old", "build": 0}
        mocker.patch("mpflash.custom.config").firmware_folder = tmp_path / "firmware"
        mocker.patch("mpflash.custom.add.database", db_mem)
        destination = tmp_path / "firmware" / fw_info["firmware_file"]
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b"old firmware")

        with db_mem.atomic() as transaction:
            Firmware.create(**stored_info)
            assert add_firmware(temp_source_file, fw_info, force=True, custom=custom)
            assert add_firmware(temp_source_file, fw_info, force=True, custom=custom)
            matches = Firmware.select().where(
                (Firmware.board_id == fw_info["board_id"])
                & (Firmware.version == fw_info["version"])
                & (Firmware.firmware_file == fw_info["firmware_file"])
            )
            assert matches.count() == 1
            updated = matches.get()
            assert updated.description == fw_info["description"]
            assert updated.source == fw_info["source"]
            assert updated.port == fw_info["port"]
            assert updated.custom is True
            assert updated.custom_id == fw_info["custom_id"]
            assert updated.build == fw_info["build"]
            assert destination.read_bytes() == temp_source_file.read_bytes()
            transaction.rollback()

    def test_force_preserves_other_firmware_files(
        self,
        tmp_path: Path,
        temp_source_file: Path,
        sample_fw_info: dict,
        db_mem: SqliteDatabase,
        mocker: MockerFixture,
    ) -> None:
        mocker.patch("mpflash.custom.config").firmware_folder = tmp_path / "firmware"
        mocker.patch("mpflash.custom.add.database", db_mem)
        with db_mem.atomic() as transaction:
            other = Firmware.create(**{**sample_fw_info, "firmware_file": "esp32/other.bin"})
            assert add_firmware(temp_source_file, sample_fw_info, force=True)
            assert Firmware.get_by_id(other.get_id()).firmware_file == "esp32/other.bin"
            assert Firmware.select().where(Firmware.board_id == sample_fw_info["board_id"]).count() == 2
            transaction.rollback()

    def test_add_firmware_end_to_end(self, tmp_path, sample_fw_info, mocker: MockerFixture):
        """Test complete add_firmware workflow."""
        source_file = tmp_path / "firmware.bin"
        source_file.write_bytes(b"real firmware content")

        firmware_folder = tmp_path / "firmware"
        with patch("mpflash.custom.config") as mock_config:
            mock_config.firmware_folder = firmware_folder

            # Mock DB operations: no existing firmware, save succeeds.
            mock_atomic = MagicMock()
            mock_atomic.__enter__ = MagicMock(return_value=None)
            mock_atomic.__exit__ = MagicMock(return_value=False)
            mocker.patch("mpflash.custom.add.database.atomic", return_value=mock_atomic)
            mock_select = MagicMock()
            mock_select.where.return_value = mock_select
            mock_select.first.return_value = None
            mocker.patch.object(Firmware, "select", return_value=mock_select)
            mock_save = mocker.patch.object(Firmware, "save")

            result = add_firmware(source_file, sample_fw_info)

            assert result is True
            mock_save.assert_called_once()
            expected_path = firmware_folder / sample_fw_info["firmware_file"]
            assert expected_path.exists()
            assert expected_path.read_bytes() == b"real firmware content"
