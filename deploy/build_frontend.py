"""Build the Firebase pages:  python -m deploy.build_frontend https://YOUR-SERVICE.onrender.com

Writes deploy/public (/, /restaurant/, /ngo/, /host/) and firebase.json."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from landing.app import LANDING_CSP
from portals.security import PAGE_CSP, SECURITY_HEADERS

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "deploy" / "public"
CONF = ROOT / "firebase.json"


def build(backend: str) -> None:
    backend = backend.rstrip("/")
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    shutil.copy(ROOT / "deploy/bridge.js", OUT / "bridge.js")
    shutil.copytree(ROOT / "portals/common_static", OUT / "static/common")

    def page(src: Path, dest: Path, app: str, old: str, new: str) -> None:
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("index.html"), dirs_exist_ok=True)
        text = (src / "index.html").read_text(encoding="utf-8")
        # the files shared by all pages keep their address
        text = text.replace("/static/common/", "{{COMMON}}").replace(old, new).replace("{{COMMON}}", "/static/common/")
        text = text.replace("{{RESTAURANT_URL}}", "/restaurant/").replace("{{NGO_URL}}", "/ngo/")
        cfg = json.dumps({"base": backend, "app": app})
        (dest / "deploy.js").write_text(f"window.FRS_DEPLOY = {cfg};\n", encoding="utf-8")
        where = "/" if dest == OUT else f"/{dest.name}/"
        tags = f'<script src="{where}deploy.js"></script>\n<script src="/bridge.js"></script>\n'
        assert text.count("</head>") == 1
        (dest / "index.html").write_text(text.replace("</head>", tags + "</head>"), encoding="utf-8")

    page(ROOT / "landing/static", OUT, "landing", "/static/", "/")
    page(ROOT / "landing/static/receive", OUT / "receive", "landing", "/static/", "/")
    for portal, folder in (("admin", "host"), ("restaurant", "restaurant"), ("ngo", "ngo")):
        page(ROOT / f"portals/{portal}/static", OUT / folder, portal, "/static/portal/", f"/{folder}/")

    # The policy is a header, not a <meta> tag: with the tag, Chrome and Edge download the scripts one by one.
    def policy(csp: str) -> list[dict]:
        return [{"key": "Content-Security-Policy",
                 "value": csp.replace("connect-src 'self'", f"connect-src 'self' {backend}")}]

    headers = [{"key": k, "value": v} for k, v in {**SECURITY_HEADERS, "Cache-Control": "no-cache"}.items()]
    rules = [{"source": "**", "headers": headers}]
    rules += [{"source": s, "headers": policy(LANDING_CSP)} for s in ("/", "/index.html", "/receive/**")]
    rules += [{"source": f"/{f}/**", "headers": policy(PAGE_CSP)} for f in ("host", "restaurant", "ngo")]
    conf = {"hosting": {"public": "deploy/public", "trailingSlash": True, "headers": rules}}
    CONF.write_text(json.dumps(conf, indent=2) + "\n", encoding="utf-8")
    print("built", OUT)


if __name__ == "__main__":
    build(sys.argv[1])
