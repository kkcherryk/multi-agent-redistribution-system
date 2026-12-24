"""Phone alerts (Web Push): every in-app notification is also sent to the phones that asked for alerts.

Free and without a middleman account: the browser gives us an address at its own push service (Google, Mozilla,
Microsoft or Apple) and we post the message there. The text is encrypted for that one browser (RFC 8291), so the push
service cannot read it, and signed with this system's own key (VAPID, RFC 8292), which is made on first use and kept
in the database. Alerts leave only after the change they report has been saved, on a background thread.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import queue
import threading
import time
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, event, select
from sqlalchemy.orm import Session, sessionmaker

from shared.config import PORTAL_ROLE

from .models import Account, AppSetting, Notification, PushSubscription

log = logging.getLogger("frs.push")
KEY_SETTING = "push_signing_key"
MAX_DEVICES = 5            # per account; the oldest is dropped
TTL_SECONDS = 3600         # an alert about food is useless after an hour
# Only the browsers' own push services: the address comes from outside, so it must not reach anything else.
PUSH_HOSTS = ("fcm.googleapis.com", ".push.services.mozilla.com", ".notify.windows.com", ".push.apple.com")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def allowed_endpoint(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and port in (None, 443) and not parts.username
            and any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS))


def _public_bytes(key) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def signing_key(db: Session) -> ec.EllipticCurvePrivateKey:
    row = db.get(AppSetting, KEY_SETTING)
    if row is None:
        key = ec.generate_private_key(ec.SECP256R1())
        db.add(AppSetting(key=KEY_SETTING, value=b64(key.private_numbers().private_value.to_bytes(32, "big"))))
        db.commit()
        return key
    return ec.derive_private_key(int.from_bytes(unb64(row.value), "big"), ec.SECP256R1())


def encrypt(message: bytes, p256dh: str, auth: str) -> bytes:
    """RFC 8291 (aes128gcm), one record."""
    theirs = unb64(p256dh)
    ours = ec.generate_private_key(ec.SECP256R1())
    ours_pub, salt = _public_bytes(ours.public_key()), os.urandom(16)
    shared = ours.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))

    def hkdf(salt_: bytes, secret: bytes, info: bytes, size: int) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=size, salt=salt_, info=info).derive(secret)

    ikm = hkdf(unb64(auth), shared, b"WebPush: info\x00" + theirs + ours_pub, 32)
    key = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    body = AESGCM(key).encrypt(nonce, message + b"\x02", None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(ours_pub)]) + ours_pub + body


class Pusher:
    def __init__(self, sessions: sessionmaker, http: httpx.Client | None = None, contact: str | None = None) -> None:
        self.sessions, self.http = sessions, http
        self.contact = contact or os.environ.get("FRS_LANDING_URL", "https://multiagent-food-redistribution.web.app/")
        self.waiting: queue.Queue = queue.Queue(maxsize=2000)
        self._thread: threading.Thread | None = None
        with sessions() as db:
            self.in_use = db.scalar(select(PushSubscription.id).limit(1)) is not None
        event.listen(sessions, "after_flush", self._collect)
        event.listen(sessions, "after_commit", self._release)
        event.listen(sessions, "after_rollback", lambda s: s.info.pop("push", None))

    # ---- notifications saved by any part of the app end up here
    def _collect(self, session: Session, _ctx) -> None:
        if not self.in_use:
            return
        for n in session.new:
            if isinstance(n, Notification):
                session.info.setdefault("push", []).append(
                    (n.account_id, {"title": n.title, "body": n.body or "", "kind": n.kind, "id": n.id}))

    def _release(self, session: Session) -> None:
        for item in session.info.pop("push", []):
            try:
                self.waiting.put_nowait(item)
            except queue.Full:
                log.warning("too many alerts waiting; one was dropped (it is still under the bell)")

    # ---- sending
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="frs-push", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        if self._thread is not None:
            self.waiting.put(None)
            self._thread = None

    def _loop(self) -> None:
        while (item := self.waiting.get()) is not None:
            try:
                self.deliver(*item)
            except Exception as exc:  # noqa: BLE001 - one bad alert must not stop the rest
                log.warning("alert not sent: %s", type(exc).__name__)

    def drain(self) -> int:
        """Send everything that is waiting, now (used by tests)."""
        n = 0
        while not self.waiting.empty():
            self.deliver(*self.waiting.get())
            n += 1
        return n

    def deliver(self, account_id: str, message: dict) -> int:
        with self.sessions() as db:
            subs = list(db.scalars(select(PushSubscription).where(PushSubscription.account_id == account_id)))
            if not subs:
                return 0
            key = signing_key(db)
        self.http = self.http or httpx.Client(timeout=10, follow_redirects=False)
        sent, gone = 0, []
        for s in subs:
            try:
                res = self.http.post(s.endpoint, content=encrypt(json.dumps(message).encode(), s.p256dh, s.auth),
                                     headers={**self._auth(key, s.endpoint), "Content-Encoding": "aes128gcm",
                                              "Content-Type": "application/octet-stream", "TTL": str(TTL_SECONDS),
                                              "Urgency": "high"})
            except httpx.HTTPError as exc:
                log.warning("push service not reached: %s", type(exc).__name__)
                continue
            if res.status_code in (404, 410):  # the person removed the app or switched alerts off
                gone.append(s.id)
            elif res.status_code < 300:
                sent += 1
            else:
                log.warning("push service %s answered %s", urlsplit(s.endpoint).hostname, res.status_code)
        if gone:
            with self.sessions() as db:
                db.execute(delete(PushSubscription).where(PushSubscription.id.in_(gone)))
                db.commit()
        return sent

    def _auth(self, key, endpoint: str) -> dict:
        parts = urlsplit(endpoint)
        token = jwt.encode({"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + 12 * 3600,
                            "sub": self.contact}, key, algorithm="ES256")
        return {"Authorization": f"vapid t={token}, k={b64(_public_bytes(key.public_key()))}"}


class SubscribeIn(BaseModel):
    endpoint: str = Field(max_length=600)
    p256dh: str = Field(max_length=120)
    auth: str = Field(max_length=40)

    @field_validator("endpoint")
    @classmethod
    def _known_service(cls, v: str) -> str:
        if not allowed_endpoint(v):
            raise ValueError("this browser's alert service is not supported")
        return v

    @field_validator("p256dh")
    @classmethod
    def _point(cls, v: str) -> str:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(v))  # ValueError if it is not a key
        return v

    @field_validator("auth")
    @classmethod
    def _secret(cls, v: str) -> str:
        if len(unb64(v)) != 16:
            raise ValueError("not a valid key")
        return v


class UnsubscribeIn(BaseModel):
    endpoint: str = Field(max_length=600)


def build_router(*, get_db, caller_portal, pusher: Pusher) -> APIRouter:
    r = APIRouter(prefix="/internal/accounts/{account_id}/push")

    def owner(db: Session, account_id: str, portal: str) -> Account:
        acc = db.get(Account, account_id)
        if acc is None or acc.role != PORTAL_ROLE[portal]:
            raise HTTPException(status_code=404, detail="account not found")
        return acc

    @r.get("")
    def key(account_id: str, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        owner(db, account_id, portal)
        return {"public_key": b64(_public_bytes(signing_key(db).public_key()))}

    @r.post("", status_code=201)
    def subscribe(account_id: str, body: SubscribeIn, portal: str = Depends(caller_portal),
                  db: Session = Depends(get_db)):
        owner(db, account_id, portal)
        # one phone belongs to whoever signed in on it last
        db.execute(delete(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
        db.add(PushSubscription(account_id=account_id, **body.model_dump()))
        db.flush()
        ids = list(db.scalars(select(PushSubscription.id).where(PushSubscription.account_id == account_id)
                              .order_by(PushSubscription.id.desc())))
        if len(ids) > MAX_DEVICES:
            db.execute(delete(PushSubscription).where(PushSubscription.id.in_(ids[MAX_DEVICES:])))
        pusher.in_use = True
        db.commit()
        return {"on": True}

    @r.post("/off")
    def unsubscribe(account_id: str, body: UnsubscribeIn, portal: str = Depends(caller_portal),
                    db: Session = Depends(get_db)):
        owner(db, account_id, portal)
        db.execute(delete(PushSubscription).where(PushSubscription.account_id == account_id,
                                                  PushSubscription.endpoint == body.endpoint))
        db.commit()
        return {"on": False}

    @r.post("/test")
    def test(account_id: str, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        owner(db, account_id, portal)
        return {"sent": pusher.deliver(account_id, {"title": "Alerts are on", "kind": "test", "id": 0,
                                                    "body": "You will get food and pickup alerts on this phone."})}

    return r
