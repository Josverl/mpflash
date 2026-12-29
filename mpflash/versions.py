"""
Version handling for mpflash and micropython-stubber
"""

from pathlib import Path
from typing import cast

from loguru import logger as log

from mpflash.config import config

OLDEST_VERSION = "1.16"
"This is the oldest MicroPython version to build the stubs on"

V_PREVIEW = "preview"
"Latest preview version"

SET_PREVIEW = {"preview", "latest", "master"}


def clean_version(
    version: str,
    *,
    build: bool = False,
    patch: bool = False,
    commit: bool = False,
    drop_v: bool = False,
    flat: bool = False,
):  # sourcery skip: assign-if-exp
    "Clean up and transform the many flavours of versions"
    # 'v1.13.0-103-gb137d064e' --> 'v1.13-103'
    if version in {"", "-"}:
        return version
    if version.lower() == "stable":
        _v = get_stable_mp_version()
        if not _v:
            log.warning("Could not determine the latest stable version")
            return "stable"
        version = _v
        log.trace(f"Using latest stable version: {version}")
    elif version.lower() in ["preview", "latest"]:
        _v = get_preview_mp_version()
        if not _v:
            log.warning("Could not determine the preview version")
            return "preview"
        version = _v
        log.trace(f"Using latest preview version: {version}")
    is_preview = "-preview" in version
    nibbles = version.split("-")
    ver_ = nibbles[0].lower().lstrip("v")
    if not patch and ver_ >= "1.10.0" and ver_ < "1.20.0" and ver_.endswith(".0"):
        # remove the last ".0" - but only for versions between 1.10 and 1.20 (because)
        nibbles[0] = nibbles[0][:-2]
    if len(nibbles) == 1:
        version = nibbles[0]
    elif build and not is_preview:
        # HACK: this is not always right, but good enough most of the time
        version = "-".join(nibbles) if commit else "-".join(nibbles[:-1])
    elif is_preview:
        version = "-".join((nibbles[0], V_PREVIEW))
    else:
        version = V_PREVIEW
    if flat:
        version = version.strip().replace(".", "_").replace("-", "_")
    else:
        version = version.strip().replace("_preview", "-preview").replace("_", ".")

    if drop_v:
        version = version.lstrip("v")
    elif not version.startswith("v") and version.lower() not in SET_PREVIEW:
        version = "v" + version
    if version in SET_PREVIEW:
        version = V_PREVIEW
    return version


def is_version(version: str):
    """Check if the version is a valid version string"""
    # Just in time import
    from packaging.version import Version

    return Version._regex.search(version) is not None


VERSION_CACHE_TTL_HOURS = 4
"How long the list of MicroPython versions read from GitHub is considered fresh"


def _version_cache():
    """Persistent cache shared across mpflash invocations."""
    import platformdirs
    from diskcache import Cache

    return Cache(str(Path(platformdirs.user_cache_dir("mpflash")) / "versions"))


def _fetch_micropython_versions(minver: str, reverse: bool) -> list[str]:
    """Read the micropython version tags from GitHub."""
    # Just in time import
    from packaging.version import parse

    gh_client = config.gh_client
    repo = gh_client.get_repo("micropython/micropython")
    tags = [tag.name for tag in repo.get_tags() if parse(tag.name) >= parse(minver)]
    versions = [v for v in tags if not v.endswith(V_PREVIEW)]
    # Only keep the last preview
    preview = sorted([v for v in tags if v.endswith(V_PREVIEW)], reverse=True)[0]
    versions.append(preview)
    # remove any duplicates and sort
    return sorted(set(versions), reverse=reverse, key=lambda s: (not is_version(s), s))


def micropython_versions(minver: str = "v1.20", reverse: bool = False, cache_it=True) -> list[str]:
    """Get the list of micropython versions from github tags"""
    key = f"micropython_versions|{minver}|{reverse}"
    with _version_cache() as cache:
        if cache_it and (cached := cache.get(key)) is not None:
            return cast(list[str], cached)
        try:
            versions = _fetch_micropython_versions(minver, reverse)
        except Exception as e:
            try:
                log.error(e)
            except TypeError:
                log.error(f"Failed to fetch MicroPython versions: {type(e).__name__}")
            # Fall back to the last known list rather than nothing (offline / rate-limited)
            stale = cache.get(f"{key}|last")
            if stale is not None:
                log.warning("Using cached MicroPython versions (could not reach GitHub)")
                return cast(list[str], stale)
            return []
        if cache_it:
            cache.set(key, versions, expire=VERSION_CACHE_TTL_HOURS * 3600)
            cache.set(f"{key}|last", versions)
        return versions


def get_stable_mp_version(cache_it=True) -> str:
    # read the versions from the git tags
    all_versions = micropython_versions(minver=OLDEST_VERSION, cache_it=cache_it)
    versions = [v for v in all_versions if not v.endswith(V_PREVIEW)]
    return versions[-1] if versions else ""


def get_preview_mp_version(cache_it=True) -> str:
    # read the versions from the git tags
    all_versions = micropython_versions(minver=OLDEST_VERSION, cache_it=cache_it)
    versions = [v for v in all_versions if v.endswith(V_PREVIEW)]
    return versions[0] if versions else ""


# Do not cache , same path will have different versions checked out
def checkedout_version(path: Path, flat: bool = False) -> str:
    """Get the checked-out version of the repo"""
    # Just in time import
    import mpflash.basicgit as git

    version = git.get_local_tag(path.as_posix())
    if not version:
        raise ValueError("No valid Tag found")
    version = clean_version(version, flat=flat, drop_v=False)
    return version
