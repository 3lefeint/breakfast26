"""The pages link their icons and the web manifest, and every linked file exists."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "breakfast" / "web" / "static"


@pytest.mark.parametrize("page", ["index.html", "audio.html"])
def test_a_page_links_its_icons(page):
    html = (ROOT / "frontend" / page).read_text(encoding="utf-8")
    links = re.findall(r'<link rel="([^"]+)" href="/static/([^"]+)"', html)
    assert {rel for rel, _ in links} == {"icon", "apple-touch-icon", "manifest"}
    for _, name in links:
        assert (STATIC / name).is_file(), name


def test_the_icons_of_the_manifest_exist():
    manifest = json.loads((STATIC / "site.webmanifest").read_text(encoding="utf-8"))
    for icon in manifest["icons"]:
        assert (STATIC / icon["src"].removeprefix("/static/")).is_file(), icon["src"]
