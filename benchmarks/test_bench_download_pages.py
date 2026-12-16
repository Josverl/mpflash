"""Parse the micropython.org download pages to list firmware (`mpflash download`).

The pages are synthetic but follow the structure of https://micropython.org/download/,
so the benchmark measures HTML parsing and firmware name handling without network access.
"""

import pytest

from mpflash.download import from_web, get_firmware_list

BOARDS = [f"ESP32_BOARD_{i:02d}" for i in range(60)] + ["ESP32_GENERIC", "ESP32_GENERIC_S3", "ESP32_GENERIC_C3"]
VARIANTS = ["", "-SPIRAM", "-OTA", "-D2WD"]
RELEASES = [("20240602", "v1.23.0"), ("20240602", "v1.24.0"), ("20241129", "v1.24.1"), ("20250415", "v1.25.0")]
PREVIEWS = [(f"202505{day:02d}", f"v1.26.0-preview.{build}.g{build:09x}") for day, build in zip(range(1, 21), range(10, 210, 10))]


def download_page() -> str:
    cards = "\n".join(
        f'<a class="board-card" href="{board}"><div class="board-product">{board}</div>'
        f'<img src="/resources/boards/{board}.jpg"><div class="board-vendor">Vendor</div></a>'
        for board in BOARDS
    )
    return f"<html><head><title>MicroPython downloads</title></head><body><div id='boards'>{cards}</div></body></html>"


def board_page(board: str) -> str:
    links = []
    for variant in VARIANTS:
        for date, version in RELEASES + PREVIEWS:
            stem = f"/resources/firmware/{board}{variant}-{date}-{version}"
            for ext in (".bin", ".app-bin", ".elf", ".map"):
                links.append(f'<a href="{stem}{ext}">{ext[1:]}</a>')
            links.append("<br>")
    return (
        f"<html><body><h1>{board}</h1><p>Vendor: Espressif</p><h2>Firmware</h2><div class='firmware'>{' '.join(links)}</div></body></html>"
    )


@pytest.fixture
def fake_pages(monkeypatch):
    pages = {f"{from_web.MICROPYTHON_ORG_URL}download/?port=esp32": download_page()}
    for board in BOARDS:
        pages[f"{from_web.MICROPYTHON_ORG_URL}download/{board}"] = board_page(board)
    monkeypatch.setattr(from_web, "get_page", pages.__getitem__)
    # The rich progress bar refreshes from a background thread, which competes for the GIL
    # and makes the measurement unstable. Iterate over the boards without it.
    monkeypatch.setattr(from_web, "track", lambda items, **kwargs: items)
    yield
    from_web.get_board_urls.cache_clear()


def test_get_firmware_list(benchmark, fake_pages):
    def run():
        # get_board_urls caches its result per page; clear it so every run parses the page.
        from_web.get_board_urls.cache_clear()
        return get_firmware_list(["esp32"], ["ESP32_GENERIC", "ESP32_GENERIC_S3", "ESP32_GENERIC_C3"], ["v1.25.0"])

    firmwares = benchmark(run)
    assert len(firmwares) == 12
