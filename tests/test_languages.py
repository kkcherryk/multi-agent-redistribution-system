"""Every language list has the same entries, keeps its {0} places, and the phone app's files are served."""
import json
import re
from pathlib import Path

import pytest

from tests.test_listings import world  # noqa: F401

STATIC = Path(__file__).parent.parent / "portals" / "common_static"
FILES = sorted((STATIC / "lang").glob("*.json"))
HINDI = json.loads((STATIC / "lang" / "hi.json").read_text(encoding="utf-8"))


def test_all_22_scheduled_languages_are_offered():
    page = (STATIC / "i18n.js").read_text(encoding="utf-8")
    offered = set(re.findall(r'\["([a-z]{2,3})", "', page))
    assert {f.stem for f in FILES} == offered - {"en"} and len(FILES) == 22


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_a_language_is_complete(path):
    words = json.loads(path.read_text(encoding="utf-8"))
    assert list(words) == list(HINDI)
    for en, tr in words.items():
        assert tr.strip() and sorted(re.findall(r"\{\d\}", en)) == sorted(re.findall(r"\{\d\}", tr))


def test_every_english_entry_is_really_used():
    root = STATIC.parent.parent
    source = " ".join(p.read_text(encoding="utf-8") for d in ("portals", "core_service", "landing/static/receive")
                      for p in (root / d).rglob("*") if p.suffix in (".js", ".html", ".py"))
    source = re.sub(r"\s+", " ", source.replace('\\"', '"').replace("&#39;", "'")).lower()
    unused = [en for en in HINDI if not all(part.strip().lower() in source for part in re.split(r"\{\d\}", en))]
    assert not unused


def test_each_portal_serves_its_app_files(world):
    for who in ("ngo", "rest", "host"):
        c = world[who]
        m = c.get("/manifest.webmanifest").json()
        assert m["display"] == "standalone" and m["start_url"] == "./"
        assert c.get("/sw.js").text.strip() == 'importScripts("/static/common/sw-core.js");'
        for icon in m["icons"]:
            assert c.get(icon["src"]).content[:4] == b"\x89PNG"
        assert c.get("/other.js").status_code == 404
