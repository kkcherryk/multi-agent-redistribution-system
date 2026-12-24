"""The Firebase pages: the security policy is sent as a header, and every page has one."""
import json
from fnmatch import fnmatch

from deploy import build_frontend as bf


def test_every_page_gets_its_policy_as_a_header(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "OUT", tmp_path / "public")
    monkeypatch.setattr(bf, "CONF", tmp_path / "firebase.json")
    bf.build("https://api.example.test/")
    rules = json.loads(bf.CONF.read_text(encoding="utf-8"))["hosting"]["headers"]
    pages = list(bf.OUT.rglob("index.html"))
    assert len(pages) == 5
    for page in pages:
        # a policy inside the page makes the browser load its scripts one by one
        assert "http-equiv" not in page.read_text(encoding="utf-8")
        folder = page.parent.relative_to(bf.OUT).as_posix()
        url = "/" if folder == "." else f"/{folder}/"
        policies = [h["value"] for r in rules if fnmatch(url, r["source"]) for h in r["headers"]
                    if h["key"] == "Content-Security-Policy"]
        assert len(policies) == 1, url
        assert "connect-src 'self' https://api.example.test" in policies[0]
        assert "frame-ancestors 'none'" in policies[0] and "object-src 'none'" in policies[0]


def test_icons_the_pages_ask_for_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "OUT", tmp_path / "public")
    monkeypatch.setattr(bf, "CONF", tmp_path / "firebase.json")
    bf.build("https://api.example.test")
    for page in bf.OUT.rglob("index.html"):
        assert '<link rel="icon" href="/static/common/icons/icon-192.png">' in page.read_text(encoding="utf-8"), page
    assert (bf.OUT / "static/common/icons/icon-192.png").exists()
