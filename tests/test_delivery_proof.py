"""Proof of delivery, meals needed today, donation records and phone alerts."""
import csv
import io
import json
from datetime import timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.testclient import TestClient

from core_service import needs, push, receivers
from core_service.models import NgoProfile, Notification, PushSubscription, Recipient, utcnow
from landing.app import create_landing_app
from tests.conftest import svc
from tests.test_fulfilment import accepted, act, collect, photos, recipient  # noqa: F401
from tests.test_listings import post, world  # noqa: F401


@pytest.fixture
def db(core_app):
    with core_app.state.SessionLocal() as s:
        yield s


def link(world, rid):
    r = world["host"].post(f"/api/receivers/{rid}/link")
    assert r.status_code == 200, r.text
    return r.json()["token"]


def page(core, token):
    return core.post("/public/receiver", json={"token": token})


# ---------------------------------------------------------------- delivery code

def test_delivery_needs_the_receivers_code_once_the_link_exists(world, accepted, core):
    ngo = world["ngo"]
    rid = recipient(ngo)
    collect(ngo, accepted)
    token = link(world, rid)
    listed = ngo.get("/api/recipients").json()[0]
    assert listed["code_on"] is True and "code_key" not in listed and token not in json.dumps(listed)
    body = {"recipient_id": rid, "received_by": "Sister Mary"}
    assert act(ngo, accepted, "deliver", **body).status_code == 422
    code = page(core, token).json()["code"]
    wrong = f"{(int(code) + 1) % 1000000:06d}"
    assert act(ngo, accepted, "deliver", **body, code=wrong).status_code == 422
    ok = act(ngo, accepted, "deliver", **body, code=f"{code[:3]} {code[3:]}")
    assert ok.status_code == 200, ok.text
    assert ok.json()["handovers"][0]["confirmed_by_code"] is True
    assert world["rest"].get("/api/listings").json()[0]["handovers"][0]["confirmed_by_code"] is True


def test_without_a_link_the_delivery_is_marked_not_confirmed(world, accepted):
    ngo = world["ngo"]
    collect(ngo, accepted)
    r = act(ngo, accepted, "deliver", recipient_id=recipient(ngo), received_by="Sister Mary", code="123456")
    assert r.json()["handovers"][0]["confirmed_by_code"] is False


def test_a_code_works_once_and_only_for_a_few_minutes(world, db):
    rid = recipient(world["ngo"])
    token = link(world, rid)
    r = db.get(Recipient, rid)
    step = receivers._step()
    assert receivers.check_code(db, r, receivers.code_at(r.code_key, step))
    with pytest.raises(receivers.RuleError, match="already used"):
        receivers.check_code(db, r, receivers.code_at(r.code_key, step))
    with pytest.raises(receivers.RuleError, match="not right"):
        receivers.check_code(db, r, receivers.code_at(r.code_key, step - 10))
    assert token not in (r.code_key, r.name)


def test_five_wrong_codes_lock_the_receiver_and_survive_the_error(world, accepted, db):
    ngo = world["ngo"]
    rid = recipient(ngo)
    collect(ngo, accepted)
    link(world, rid)
    r = db.get(Recipient, rid)
    good = {receivers.code_at(r.code_key, receivers._step() + i) for i in range(-3, 4)}
    wrong = next(f"{i:06d}" for i in range(20) if f"{i:06d}" not in good)
    body = {"recipient_id": rid, "received_by": "Sister Mary"}
    for _ in range(receivers.MAX_WRONG):
        assert act(ngo, accepted, "deliver", **body, code=wrong).status_code == 422
    locked = act(ngo, accepted, "deliver", **body, code=receivers.code_at(r.code_key, receivers._step()))
    assert locked.status_code == 429
    link(world, rid)  # the host's new link clears the lock
    db.expire_all()
    assert act(ngo, accepted, "deliver", **body,
               code=receivers.code_at(db.get(Recipient, rid).code_key, receivers._step())).status_code == 200


def test_a_new_link_replaces_the_old_one_and_only_the_host_can_make_it(world, core):
    rid = recipient(world["ngo"])
    old = link(world, rid)
    new = link(world, rid)
    assert page(core, old).status_code == 404 and page(core, new).status_code == 200
    for portal in ("ngo", "restaurant"):
        assert core.post(f"/internal/receivers/{rid}/link", headers=svc(portal)).status_code == 403
        assert core.get("/internal/receivers", headers=svc(portal)).status_code == 403


def test_storage_also_needs_the_code(world, accepted, core):
    ngo = world["ngo"]
    rid = recipient(ngo)
    collect(ngo, accepted)
    act(ngo, accepted, "store")
    item = ngo.get("/api/storage").json()[0]["id"]
    token = link(world, rid)
    body = {"recipient_id": rid, "quantity": 10, "received_by": "Sister Mary"}
    assert ngo.post(f"/api/storage/{item}/distribute", json=body).status_code == 422
    assert ngo.get("/api/storage").json()[0]["remaining_quantity"] == 40
    code = page(core, token).json()["code"]
    photos(ngo, accepted)
    assert ngo.post(f"/api/storage/{item}/distribute", json={**body, "code": code}).status_code == 200


def test_receiver_can_report_food_that_never_came(world, accepted, core):
    ngo = world["ngo"]
    rid = recipient(ngo)
    collect(ngo, accepted)
    act(ngo, accepted, "deliver", recipient_id=rid, received_by="Sister Mary")
    token = link(world, rid)
    d = page(core, token).json()["deliveries"][0]
    assert d["confirmed"] is False and d["disputed"] is False
    for _ in range(2):  # a second tap changes nothing
        r = core.post("/public/receiver/dispute", json={"token": token, "handover_id": d["id"]})
        assert r.status_code == 200 and r.json()["deliveries"][0]["disputed"] is True
    notes = [n for n in world["host"].get("/api/notifications").json()["items"] if n["kind"] == "handover_disputed"]
    assert len(notes) == 1 and "Sunshine Orphanage" in notes[0]["body"]
    assert world["host"].get("/api/receivers").json()[0]["disputed"] == 1
    other = link(world, ngo.post("/api/recipients", json={"name": "Other Home", "kind": "shelter",
                                                          "address": "9 Lake Rd"}).json()["id"])
    assert core.post("/public/receiver/dispute", json={"token": other, "handover_id": d["id"]}).status_code == 404


def test_landing_passes_receiver_calls_on(world, core):
    token = link(world, recipient(world["ngo"]))

    def call(path, body):
        r = core.post("/public/receiver" + path, json=body)
        return r.status_code, r.json()
    site = TestClient(create_landing_app({"restaurant": "/r", "ngo": "/n"}, call_receiver=call))
    assert site.get("/receive/").status_code == 200
    r = site.post("/api/receiver", json={"token": token})
    assert r.status_code == 200 and len(r.json()["code"]) == 6 and r.headers["cache-control"] == "no-store"
    assert site.post("/api/receiver", json={}).status_code == 422
    assert site.post("/api/receiver", json={"token": "x" * 32}).status_code == 404


def test_secret_never_leaves_in_exports_and_dies_with_the_account(world, core, db):
    rid = recipient(world["ngo"])
    token = link(world, rid)
    aid = world["ngo"].get("/api/me").json()["id"]
    export = world["host"].get(f"/api/privacy/accounts/{aid}/export").text
    assert db.get(Recipient, rid).code_key not in export
    assert world["host"].post(f"/api/privacy/accounts/{aid}/erase", json={"confirm": "ERASE"}).status_code == 200
    assert page(core, token).status_code == 404


# ---------------------------------------------------------------- meals needed today

def test_needs_count_down_with_collected_food_and_reset_the_next_day(world, accepted, db):
    ngo = world["ngo"]
    assert ngo.get("/api/needs").json() == {"needed": None, "collected": None, "left": None}
    assert ngo.put("/api/needs", json={"meals": 100}).json()["left"] == 100
    assert world["rest"].get("/api/needs-nearby").json()["meals"] == 100
    collect(ngo, accepted)
    assert ngo.get("/api/needs").json() == {"needed": 100, "collected": 40, "left": 60}
    assert world["host"].get("/api/ngo-directory").json()[0]["needs"]["left"] == 60
    p = db.get(NgoProfile, ngo.get("/api/me").json()["id"])
    p.meals_needed_on = needs.today() - timedelta(days=1)
    db.commit()
    assert ngo.get("/api/needs").json()["needed"] is None
    for bad in (-1, 5001, "many"):
        assert ngo.put("/api/needs", json={"meals": bad}).status_code == 422


def test_needs_move_an_ngo_up_or_down_but_silence_changes_nothing():
    class Food:
        quantity, unit = 40, "portions"
    assert needs.rank_minutes(None, Food) == 0
    assert needs.rank_minutes(100, Food) == -needs.NEED_BONUS_MIN
    assert needs.rank_minutes(20, Food) == -needs.NEED_BONUS_MIN / 2
    assert needs.rank_minutes(0, Food) == needs.ENOUGH_PENALTY_MIN
    Food.unit = "kg"
    assert needs.rank_minutes(40, Food) == -needs.NEED_BONUS_MIN / 2  # 40 kg is about 80 meals


# ---------------------------------------------------------------- donation records

def test_donation_record_has_the_required_fields_and_is_private(world, accepted, core):
    ngo, rest = world["ngo"], world["rest"]
    assert rest.get(f"/api/listings/{accepted}/record").status_code == 409  # nothing collected yet
    collect(ngo, accepted)
    act(ngo, accepted, "deliver", recipient_id=recipient(ngo), received_by="Sister Mary")
    for who in (ngo, rest, world["host"]):
        r = who.get(f"/api/listings/{accepted}/record")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
        for text in ("Batch number", "FRS-", "Donor address", "Distributor address", "Donation date",
                     "Sunshine Orphanage", "not confirmed by a code"):
            assert text in r.text
        assert "+91" not in r.text  # no phone numbers
        rows = list(csv.reader(io.StringIO(who.get("/api/donation-records").content.decode("utf-8-sig"))))
        assert len(rows) == 2 and rows[1][rows[0].index("Quantity")] == "40"
    assert core.get(f"/internal/listings/{accepted}/record", headers=svc("ngo"),
                    params={"account_id": rest.get("/api/me").json()["id"]}).status_code == 404


def test_spreadsheet_formulas_are_defused():
    from core_service.donation_record import _safe
    assert _safe("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _safe("Rice") == "Rice"


# ---------------------------------------------------------------- phone alerts

class Phone:
    """Plays the browser and its push service."""

    def __init__(self, name="a", status=201):
        self.key, self.auth, self.status = ec.generate_private_key(ec.SECP256R1()), b"0123456789abcdef", status
        self.url, self.got = f"https://fcm.googleapis.com/fcm/send/{name}", []

    def subscription(self):
        return {"endpoint": self.url, "p256dh": push.b64(push._public_bytes(self.key.public_key())),
                "auth": push.b64(self.auth)}

    def read(self, body):
        salt, n = body[:16], body[20]
        theirs = body[21:21 + n]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
        mine = push._public_bytes(self.key.public_key())

        def hkdf(s, secret, info, size):
            return HKDF(algorithm=hashes.SHA256(), length=size, salt=s, info=info).derive(secret)
        ikm = hkdf(self.auth, shared, b"WebPush: info\x00" + mine + theirs, 32)
        plain = AESGCM(hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(
            hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12), body[21 + n:], None)
        assert plain[-1:] == b"\x02"
        return json.loads(plain[:-1])

    def handle(self, request):
        self.got.append((request, self.read(request.content)))
        return httpx.Response(self.status)


def test_new_food_reaches_the_phone_encrypted_and_signed(world, core_app, portals):
    phone, pusher = Phone(), core_app.state.pusher
    pusher.http = httpx.Client(transport=httpx.MockTransport(phone.handle))
    post(world["rest"])
    assert pusher.drain() == 0  # nobody asked for alerts
    key = world["ngo"].get("/api/push").json()["public_key"]
    assert world["ngo"].post("/api/push", json=phone.subscription()).status_code == 201
    post(world["rest"], food_type="Idli")
    assert pusher.drain() >= 1
    request, message = phone.got[0]
    assert message["title"] == "New food nearby: Idli" and b"Idli" not in request.content
    token = request.headers["authorization"].split("t=")[1].split(",")[0]
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.unb64(key))
    assert jwt.decode(token, public, algorithms=["ES256"], audience="https://fcm.googleapis.com")["sub"]
    # switched off: nothing more arrives
    world["ngo"].post("/api/push/off", json={"endpoint": phone.url})
    n = len(phone.got)
    post(world["rest"], food_type="Dosa")
    pusher.drain()
    assert len(phone.got) == n


def test_a_removed_app_is_forgotten_and_a_failed_change_sends_nothing(world, core_app, db):
    phone, pusher = Phone(status=410), core_app.state.pusher
    pusher.http = httpx.Client(transport=httpx.MockTransport(phone.handle))
    world["ngo"].post("/api/push", json=phone.subscription())
    aid = world["ngo"].get("/api/me").json()["id"]
    db.add(Notification(account_id=aid, kind="x", title="Never saved"))
    db.flush()
    db.rollback()
    assert pusher.drain() == 0
    assert world["ngo"].post("/api/push/test").json() == {"sent": 0}
    assert db.query(PushSubscription).count() == 0


def test_alert_addresses_are_limited_to_real_push_services(world):
    good = Phone().subscription()
    for url in ("http://fcm.googleapis.com/x", "https://localhost/x", "https://evil.com/fcm.googleapis.com",
                "https://fcm.googleapis.com.evil.com/x", "https://u@fcm.googleapis.com/x",
                "https://fcm.googleapis.com:8443/x", "https://169.254.169.254/x"):
        assert world["ngo"].post("/api/push", json={**good, "endpoint": url}).status_code == 422, url
    assert world["ngo"].post("/api/push", json={**good, "p256dh": "AAAA"}).status_code == 422
    assert push.allowed_endpoint("https://updates.push.services.mozilla.com/wpush/v2/abc")
    assert push.allowed_endpoint("https://web.push.apple.com/abc")
