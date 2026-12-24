"""Create and push a package-specific tag to trigger the release workflow."""

import argparse
import subprocess


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", choices=("mpflash", "mpremoteboard"))
    package = parser.parse_args().package

    status = subprocess.run(["git", "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
    if status:
        raise SystemExit("Commit or remove all working tree changes before creating a release tag.")

    version = subprocess.run(
        ["uv", "version", "--package", package, "--short"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    tag = f"v{version}" if package == "mpflash" else f"mpremoteboard-v{version}"
    subprocess.run(["git", "tag", "-a", tag, "-m", f"Release {package} {version}"], check=True)
    print(f"Created {tag}; pushing it to origin to trigger GitHub Actions.", flush=True)
    subprocess.run(["git", "push", "origin", f"refs/tags/{tag}"], check=True)


if __name__ == "__main__":
    main()
