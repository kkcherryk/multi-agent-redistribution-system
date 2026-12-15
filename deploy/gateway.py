"""One web service for Render: the three portal APIs under /admin, /restaurant and /ngo, plus /landing.

The core service listens on 127.0.0.1 only. The pages live on another site (Firebase), where browsers block our
cookies, so this adapter carries the same signed session in headers: X-FRS-Session out, Authorization: Bearer in.
Cookies sent by browsers are ignored. Only FRS_FRONTEND_ORIGIN may call the API from a browser.

    uvicorn deploy.gateway:build --factory --host 0.0.0.0 --port $PORT
"""
from __future__ import annotations

import os
import threading
import time
from http.cookies import SimpleCookie

PORTALS = ("admin", "restaurant", "ngo")


class Gateway:
    def __init__(self, apps: dict, origins: set[str]) -> None:
        self.apps, self.origins, self.error, self.ready = apps, origins, False, bool(apps)
        self.core_url: str | None = None

    async def _core_healthy(self) -> bool:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=2) as client:
                response = await client.get(f"{self.core_url}/health")
            return response.status_code == 200
        except httpx.HTTPError:
            return False

    async def _plain(self, send, status: int, body: bytes, headers=()) -> None:
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), *headers]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                kind = (await receive())["type"]
                await send({"type": kind + ".complete"})
                if kind == "lifespan.shutdown":
                    return
        if scope["type"] != "http":
            return
        name, _, rest = scope["path"].lstrip("/").partition("/")
        if name == "health":
            if self.error:
                return await self._plain(send, 503, b'{"status":"failed, see the log"}')
            if not self.ready:
                return await self._plain(send, 503, b'{"status":"starting"}')
            if self.core_url and not await self._core_healthy():
                return await self._plain(send, 503, b'{"status":"degraded"}')
            return await self._plain(send, 200, b'{"status":"ok"}')
        if not self.ready and scope["method"] != "OPTIONS" and name in (*PORTALS, "landing"):
            origin = dict(scope["headers"]).get(b"origin", b"")
            allow = [(b"access-control-allow-origin", origin)] if origin.decode("latin-1") in self.origins else []
            return await self._plain(send, 503, b'{"detail":"The service is starting. Please try again in a minute."}', allow)
        app, rest = self.apps.get(name), "/" + rest
        if (app is None and self.ready) or name not in (*PORTALS, "landing") or not rest.startswith("/api/"):
            return await self._plain(send, 404, b'{"detail":"not found"}')
        head = {k.lower(): v for k, v in scope["headers"]}
        origin = head.get(b"origin", b"").decode("latin-1")
        if origin and origin not in self.origins:
            return await self._plain(send, 403, b'{"detail":"cross-site request refused"}')
        cors = [(b"vary", b"Origin")]
        if origin:
            cors += [(b"access-control-allow-origin", origin.encode()),
                     (b"access-control-expose-headers", b"X-FRS-Session, Content-Disposition")]
        if scope["method"] == "OPTIONS":
            return await self._plain(send, 200, b"{}", [
                *cors, (b"access-control-allow-methods", b"GET, POST, PUT, PATCH, DELETE"),
                (b"access-control-allow-headers", b"Authorization, Content-Type"), (b"access-control-max-age", b"600")])
        cookie = f"frs_{name}_session"
        # the origin was checked above; the browser's cookies are never trusted here
        headers = [(k, v) for k, v in scope["headers"] if k.lower() not in (b"origin", b"cookie", b"authorization")]
        auth = head.get(b"authorization", b"").decode("latin-1")
        token = auth[7:].strip() if auth.startswith("Bearer ") else ""
        if token and all(c.isalnum() or c in "-_." for c in token):
            headers.append((b"cookie", f"{cookie}={token}".encode()))
        # Render's proxy: the last forwarded address is the one it added itself (a client can forge the others)
        hops = head.get(b"x-forwarded-for", b"").decode("latin-1").split(",")
        client = (hops[-1].strip(), 0) if hops[-1].strip() else scope.get("client")
        inner = {**scope, "path": rest, "raw_path": rest.encode(), "headers": headers, "client": client}

        async def reply(msg):
            if msg["type"] == "http.response.start":
                out = []
                for k, v in msg["headers"]:
                    if k.lower() != b"set-cookie":
                        out.append((k, v))
                        continue
                    jar = SimpleCookie(v.decode("latin-1"))
                    if cookie in jar:
                        out.append((b"x-frs-session", jar[cookie].value.encode()))
                msg = {**msg, "headers": out + cors}
            await send(msg)
        await app(inner, receive, reply)


def start_core(settings) -> None:
    import httpx
    import uvicorn
    from core_service.app import build_default_app
    from shared.config import DEFAULT_PORTS

    port = int(os.environ.get("FRS_CORE_PORT", DEFAULT_PORTS["core"]))
    server = uvicorn.Server(uvicorn.Config(build_default_app(), host="127.0.0.1", port=port, log_config=None))
    server.install_signal_handlers = lambda: None
    threading.Thread(target=server.run, daemon=True, name="core").start()
    for _ in range(240):
        try:
            if httpx.get(settings.core_url + "/public/impact", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise RuntimeError("the core service did not start")


def ensure_host(settings) -> None:
    """Create the first host account from FRS_HOST_EMAIL / FRS_HOST_PASSWORD (set them in Render, never in git)."""
    email, password = os.environ.get("FRS_HOST_EMAIL"), os.environ.get("FRS_HOST_PASSWORD")
    if not (email and password):
        return
    if len(password) < 12:
        raise RuntimeError("FRS_HOST_PASSWORD must have at least 12 characters on a public site")
    from core_service.accounts import EmailTaken
    from scripts.create_host import create_host
    try:
        create_host(settings.db_url, email, "Host", password)
    except EmailTaken:
        pass


def build() -> Gateway:
    """Open the port at once (a slow free server must answer health checks), then start everything in the background."""
    origins = {o.strip().rstrip("/") for o in os.environ["FRS_FRONTEND_ORIGIN"].split(",") if o.strip()}
    gateway = Gateway({}, origins)

    def start() -> None:
        def log(text):
            print("FRS:", text, flush=True)
        try:
            log("loading the application")
            from landing.app import build_default_app as landing
            from portals.admin.app import build_default_app as admin
            from portals.ngo.app import build_default_app as ngo
            from portals.restaurant.app import build_default_app as restaurant
            from shared.config import get_settings

            settings = get_settings()
            gateway.core_url = settings.core_url
            log("connecting to the database and starting the core service")
            start_core(settings)
            log("checking the host account")
            ensure_host(settings)
            gateway.apps = {"admin": admin(), "restaurant": restaurant(), "ngo": ngo(), "landing": landing()}
            gateway.ready = True
            log("ready")
        except Exception as exc:  # the type only: messages can contain the database address
            gateway.error = True
            where = exc.__traceback__
            while where.tb_next:
                where = where.tb_next
            reason = str(getattr(exc, "orig", exc)) if isinstance(exc, RuntimeError) else ""
            text = str(getattr(exc, "orig", ""))
            for known in ("password authentication failed", "could not translate host name", "failed to resolve host",
                          "timeout expired", "does not exist", "invalid"):
                if known in text:
                    reason = known
            log(f"START FAILED: {type(exc).__name__} {reason} ({os.path.basename(where.tb_frame.f_code.co_filename)}:{where.tb_lineno})")

    threading.Thread(target=start, daemon=True, name="start").start()
    return gateway
