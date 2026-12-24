import io
import json
import subprocess
import sys
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from zipfile import ZipFile

import pytest

from scripts import release, verify_release


def make_wheel(directory: Path, name: str, version: str, requirements: tuple[str, ...] = ()) -> None:
    metadata = f"Metadata-Version: 2.3\nName: {name}\nVersion: {version}\n"
    metadata += "".join(f"Requires-Dist: {requirement}\n" for requirement in requirements)
    with ZipFile(directory / f"{name}-{version}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(f"{name}-{version}.dist-info/METADATA", metadata)


@pytest.mark.parametrize(
    ("package", "tag", "version"),
    [("mpflash", "v2.0.0", "2.0.0"), ("mpremoteboard", "mpremoteboard-v1.3.0", "1.3.0")],
)
def test_release_accepts_independent_package_tags(tmp_path, monkeypatch, package, tag, version):
    requirements = ("mpremoteboard>=1.2",) if package == "mpflash" else ()
    make_wheel(tmp_path, package, version, requirements)
    payload = {"releases": {"1.2.0": [{"yanked": False}]}}
    monkeypatch.setattr(verify_release, "urlopen", lambda *args, **kwargs: io.BytesIO(json.dumps(payload).encode()))

    verify_release.verify_release(package, tag, tmp_path)


@pytest.mark.parametrize("tag", ["v1.2.0", "mpremoteboard-v1.3.0"])
def test_release_rejects_tag_that_does_not_match_wheel(tmp_path, tag):
    make_wheel(tmp_path, "mpflash", "1.3.0")
    with pytest.raises(ValueError, match="Tag"):
        verify_release.verify_release("mpflash", tag, tmp_path)


@pytest.mark.parametrize(
    "releases",
    [{"1.1.0": [{"yanked": False}]}, {"1.2.0": [{"yanked": True}]}, {"1.2.0": []}],
)
def test_mpflash_release_requires_available_compatible_board_version(tmp_path, monkeypatch, releases):
    make_wheel(tmp_path, "mpflash", "2.0.0", ("mpremoteboard>=1.2",))
    payload = json.dumps({"releases": releases}).encode()
    monkeypatch.setattr(verify_release, "urlopen", lambda *args, **kwargs: io.BytesIO(payload))
    with pytest.raises(ValueError, match="No non-yanked PyPI release"):
        verify_release.verify_release("mpflash", "v2.0.0", tmp_path)


def test_mpflash_release_reports_unpublished_board_package(tmp_path, monkeypatch):
    make_wheel(tmp_path, "mpflash", "2.0.0", ("mpremoteboard>=1.2",))

    def missing_package(*args, **kwargs):
        raise HTTPError("https://pypi.org/pypi/mpremoteboard/json", 404, "Not Found", Message(), None)

    monkeypatch.setattr(verify_release, "urlopen", missing_package)
    with pytest.raises(ValueError, match="release it before mpflash"):
        verify_release.verify_release("mpflash", "v2.0.0", tmp_path)


@pytest.mark.parametrize(
    ("package", "tag"),
    [("mpflash", "v1.2.3"), ("mpremoteboard", "mpremoteboard-v1.2.3")],
)
def test_publish_recipe_pushes_only_selected_tag(monkeypatch, package, tag):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        output = "1.2.3\n" if command[:2] == ["uv", "version"] else ""
        return subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.setattr(release.subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["release.py", package])
    release.main()

    assert calls[-2] == ["git", "tag", "-a", tag, "-m", f"Release {package} 1.2.3"]
    assert calls[-1] == ["git", "push", "origin", f"refs/tags/{tag}"]


def test_publish_recipe_rejects_dirty_worktree(monkeypatch):
    monkeypatch.setattr(
        release.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, stdout=" M pyproject.toml\n"),
    )
    monkeypatch.setattr(sys, "argv", ["release.py", "mpflash"])
    with pytest.raises(SystemExit, match="working tree changes"):
        release.main()
