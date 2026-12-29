"""Verify the selected release artifact and its published dependency."""

import json
import sys
from email.parser import Parser
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def verify_release(package: str, tag: str, directory: Path) -> None:
    prefixes = {"mpflash": "v", "mpremoteboard": "mpremoteboard-v"}
    if package not in prefixes or not tag.startswith(prefixes[package]):
        raise ValueError(f"Tag {tag!r} does not select package {package!r}")

    wheels = list(directory.glob("*.whl"))
    if len(wheels) != 1:
        raise ValueError(f"Expected one wheel in {directory}, found {len(wheels)}")
    with ZipFile(wheels[0]) as wheel:
        metadata_paths = [name for name in wheel.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata_paths) != 1:
            raise ValueError("Expected exactly one wheel metadata file")
        metadata = Parser().parsestr(wheel.read(metadata_paths[0]).decode())

    if metadata["Name"] != package or metadata["Version"] != tag.removeprefix(prefixes[package]):
        raise ValueError(f"Tag {tag!r} does not match built package {metadata['Name']} {metadata['Version']}")

    requirements = [Requirement(value) for value in metadata.get_all("Requires-Dist", [])]
    if package == "mpremoteboard":
        if any(canonicalize_name(req.name) == "mpflash" for req in requirements):
            raise ValueError("mpremoteboard must not depend on mpflash")
        return

    board_requirements = [req for req in requirements if canonicalize_name(req.name) == "mpremoteboard"]
    if len(board_requirements) != 1 or board_requirements[0].url or not board_requirements[0].specifier:
        raise ValueError("mpflash must declare one versioned mpremoteboard dependency")

    requirement = board_requirements[0]
    try:
        with urlopen("https://pypi.org/pypi/mpremoteboard/json", timeout=30) as response:
            releases = json.load(response)["releases"]
    except HTTPError as exc:
        if exc.code != 404:
            raise
        raise ValueError("mpremoteboard is not published on PyPI; release it before mpflash") from exc
    available = [version for version, files in releases.items() if any(not file["yanked"] for file in files)]
    if not list(requirement.specifier.filter(available)):
        raise ValueError(f"No non-yanked PyPI release satisfies {requirement}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Usage: verify_release.py PACKAGE TAG DIST_DIRECTORY")
    verify_release(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
