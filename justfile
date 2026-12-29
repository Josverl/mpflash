
# Set shell for Windows OSs:
set windows-shell := ["pwsh.exe", "-NoLogo", "-Command"]

# Show recipes
help:
  @just --list

# install workspace projects in editable mode and install test dependencies
sync: 
  uv sync --extra test --extra pyocd

init:
  @just sync

# run all workspace tests without publishing either package
test:
  uv run --extra test --extra pyocd pytest tests packages/mpremoteboard/tests

# run only the MPFlash test suite against the local workspace package
test-mpflash:
  uv run --extra test --extra pyocd pytest tests

# run standalone package tests in an isolated environment
test-mpremoteboard:
  uv run --isolated --package mpremoteboard --with pytest pytest -c packages/mpremoteboard/pyproject.toml packages/mpremoteboard/tests

# run the performance benchmarks (measured by CodSpeed in CI)
bench:
  uv run pytest benchmarks --codspeed

# build and test the standalone package from its wheel, outside the workspace
test-mpremoteboard-wheel: build-mpremoteboard
  uv run --isolated --no-project python -c "import glob, subprocess; wheel = glob.glob('dist/mpremoteboard/mpremoteboard-*.whl')[0]; subprocess.run(['uv', 'run', '--isolated', '--no-project', '--with', wheel, '--with', 'pytest', 'pytest', '-c', 'packages/mpremoteboard/pyproject.toml', 'packages/mpremoteboard/tests'], check=True)"

# create coverage report, build html report
coverage:
  uv run pytest --cov --cov-report=term-missing
  coverage html
  start coverage/index.html

# Build a new board databases update from the specified MicroPython repository
gather-boards mpy="../micropython": 
  uv run python mpflash\db\gather_boards.py --mpy-path {{mpy}}

# bump mpflash's version [major, minor, patch, stable, alpha, beta, rc, post, dev]
bump bump="patch":
  uv version --bump {{bump}}

# build both workspace distributions into separate directories
build: build-mpremoteboard build-mpflash

# build only MPFlash, validating its published dependency metadata
build-mpflash:
  uv run --isolated --no-project python -c "import shutil; shutil.rmtree('dist/mpflash', ignore_errors=True)"
  uv build --package mpflash --no-sources --out-dir dist/mpflash

# build only the standalone board package
build-mpremoteboard:
  uv run --isolated --no-project python -c "import shutil; shutil.rmtree('dist/mpremoteboard', ignore_errors=True)"
  uv build --package mpremoteboard --no-sources --out-dir dist/mpremoteboard

# test both local wheels without publishing them
check-packages: build test-mpremoteboard-wheel
  uv run --isolated --no-project python -c "import glob, subprocess; wheel = glob.glob('dist/mpflash/mpflash-*.whl')[0]; result = subprocess.run(['uv', 'run', '--isolated', '--no-project', '--find-links', 'dist/mpremoteboard', '--with', wheel, 'mpflash', '--version'], check=True, capture_output=True, text=True); print(f'Verified {result.stdout.strip()} using local mpremoteboard wheel')"

# -----------------------------------------------------------------------------------------------
# Release process
# Package-specific tags trigger the GitHub release workflow; nothing is published locally.
# Commit the desired versions and all other changes before running a publish recipe.
# -----------------------------------------------------------------------------------------------
publish: publish-mpflash

# Push the committed MPFlash version tag; a compatible mpremoteboard must be on PyPI.
[confirm("Push the mpflash release tag and trigger GitHub Actions?")]
publish-mpflash:
  uv run --isolated --no-project python scripts/release.py mpflash

# Push the committed standalone package version tag.
[confirm("Push the mpremoteboard release tag and trigger GitHub Actions?")]
publish-mpremoteboard:
  uv run --isolated --no-project python scripts/release.py mpremoteboard

# delete and regen the lockfile - useful in merge conficts
lock:
  del uv.lock -erroraction ignore
  uv lock

# -----------------------------------------------------------------------------------------------
# HIL testing 
# Configure environment for the port and firmware selection in the .env file, then run the test suite 
# -----------------------------------------------------------------------------------------------
# export LOGURU_LEVEL := "TRACE"
export LOGURU_LEVEL := "INFO"

hil_uf2_pico2:
    uv run pytest -m hw_uf2 tests/hw -v

hil_dfu_pybv11:
    uv run pytest -m hw_dfu tests/hw -v

hil_pyocd_pybv11:
  uv run pytest -m hw_pyocd tests/hw -v

hil_esptool_esp32:
  uv run pytest -m hw_esptool tests/hw -v

# [script('python')]
# python:
#   print('Hello from python!')
#   from pathlib import Path
#   print(f'Current directory: {Path.cwd()}')
