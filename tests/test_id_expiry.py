"""NGO representative ID expiry: read from the picture, renewal a week before, no pickups once expired."""
from datetime import date, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from core_service import id_check
from core_service.models import Document
from tests.test_listings import new_client, post, world  # noqa: F401  (world is a fixture)
from tests.test_onboarding import JPEG, NGO_PROFILE, PDF, PNG
from tests.conftest import applicant


def reads(monkeypatch, status, when=None):
    monkeypatch.setattr(id_check, "reader", lambda data, ctype: (status, when))


def id_doc(client):
    return [d for d in client.get("/api/onboarding").json()["documents"] if d["kind"] == "representative_id"]


def set_expiry(core_app, client, when):
    """Pretend the AI read this date from the NGO's current ID."""
    with sessionmaker(core_app.state.engine)() as s:
        for d in id_doc(client):
            doc = s.get(Document, d["id"])
            doc.expires_on, doc.expiry_status = when, "found"
        s.commit()


def test_parse_answer():
    assert id_check.parse_answer('{"has_expiry": true, "expiry_date": "2031-05-04"}') == ("found", date(2031, 5, 4))
    assert id_check.parse_answer('Here: {"has_expiry": false, "expiry_date": null}') == ("none", None)
    assert id_check.parse_answer('{"has_expiry": null, "expiry_date": null}') == ("unreadable", None)
    assert id_check.parse_answer("no idea") == ("unreadable", None)
    assert id_check.parse_answer('{"has_expiry": true, "expiry_date": "1890-01-01"}') == ("unreadable", None)


def test_no_key_means_no_check(monkeypatch):
    monkeypatch.delenv("FRS_GROQ_API_KEY", raising=False)
    assert id_check.read_expiry(PNG, "image/png") == (None, None)


def test_expiry_is_read_on_upload_and_shown(portals, monkeypatch):
    reads(monkeypatch, "found", id_check.today() + timedelta(days=400))
    c = portals["ngo"]
    c.post("/api/register", json=applicant(email="idread@example.org", name="Id Read"))
    c.put("/api/profile", json={**NGO_PROFILE, "ngo_registration_id": "REG-IDREAD"})
    assert c.post("/api/documents", data={"kind": "representative_id"},
                  files={"file": ("i.png", PNG, "image/png")}).status_code == 201
    d = id_doc(c)[0]
    assert d["expiry_status"] == "found" and d["expires_on"] == (id_check.today() + timedelta(days=400)).isoformat()
    # other documents are never sent to the AI
    c.post("/api/documents", data={"kind": "ngo_registration"}, files={"file": ("r.pdf", PDF, "application/pdf")})
    assert all(x["expiry_status"] is None for x in c.get("/api/onboarding").json()["documents"]
               if x["kind"] != "representative_id")


def test_host_cannot_verify_an_expired_or_unread_id(world, monkeypatch):
    reads(monkeypatch, "found", id_check.today() - timedelta(days=3))
    old = world["make_ngo"]("oldid@example.org", verified=False, available=False)
    old.post("/api/submit")
    acc = old.get("/api/me").json()["id"]
    r = world["host"].post(f"/api/accounts/{acc}/review", json={"decision": "verify"})
    assert r.status_code == 409 and "expired on" in r.json()["detail"]

    reads(monkeypatch, "unreadable")
    blurry = world["make_ngo"]("blurry@example.org", verified=False, available=False)
    blurry.post("/api/submit")
    acc2 = blurry.get("/api/me").json()["id"]
    r = world["host"].post(f"/api/accounts/{acc2}/review", json={"decision": "verify"})
    assert r.status_code == 409 and "could not read" in r.json()["detail"]
    # the host looks at the picture and sets the date; then the NGO can be verified
    doc = id_doc(blurry)[0]["id"]
    assert world["host"].put(f"/api/documents/{doc}/expiry", json={}).status_code == 422
    good = (id_check.today() + timedelta(days=200)).isoformat()
    assert world["host"].put(f"/api/documents/{doc}/expiry", json={"expires_on": good}).json()["expiry_status"] == "host"
    conflict = {"expires_on": "2020-01-01", "no_expiry": True}
    assert world["host"].put(f"/api/documents/{doc}/expiry", json=conflict).status_code == 422
    assert id_doc(blurry)[0]["expires_on"] == good
    assert world["host"].post(f"/api/accounts/{acc2}/review", json={"decision": "verify"}).status_code == 200


def test_id_without_expiry_never_expires(world, monkeypatch):
    reads(monkeypatch, "none")
    c = world["make_ngo"]("aadhaar@example.org")
    st = c.get("/api/onboarding").json()["id_check"]
    assert st["status"] == "no_expiry" and st["can_upload"] is False


def test_verified_ngo_cannot_change_its_id_until_a_week_before(world, core_app):
    ngo = world["ngo"]
    upload = lambda: ngo.post("/api/documents", data={"kind": "representative_id"},  # noqa: E731
                              files={"file": ("new.jpg", JPEG, "image/jpeg")})
    set_expiry(core_app, ngo, id_check.today() + timedelta(days=30))
    assert ngo.get("/api/onboarding").json()["id_check"]["status"] == "valid"
    assert upload().status_code == 409  # no edit option while the ID is valid
    set_expiry(core_app, ngo, id_check.today() + timedelta(days=5))
    st = ngo.get("/api/onboarding").json()["id_check"]
    assert st["status"] == "renew" and st["can_upload"] is True
    assert upload().status_code == 201


def test_expired_id_blocks_pickups_until_a_new_one_is_added(world, core_app, monkeypatch):
    ngo = world["ngo"]
    set_expiry(core_app, ngo, id_check.today() - timedelta(days=1))
    lid = post(world["rest"]).json()["id"]
    feed = ngo.get("/api/feed").json()
    assert feed["listings"] == [] and "expired" in feed["id_blocked"]
    r = ngo.post(f"/api/listings/{lid}/accept")
    assert r.status_code == 403 and "expired" in r.json()["detail"]
    # a picture the AI cannot read does not lift the block: it waits for the host
    reads(monkeypatch, "unreadable")
    assert ngo.post("/api/documents", data={"kind": "representative_id"},
                    files={"file": ("blur.jpg", JPEG, "image/jpeg")}).status_code == 201
    st = ngo.get("/api/onboarding").json()["id_check"]
    assert st["status"] == "expired" and st["waiting_for_host"] is True
    assert ngo.post(f"/api/listings/{lid}/accept").status_code == 403
    # the host sets the new ID's date: pickups are allowed again
    newest = id_doc(ngo)[-1]["id"]
    good = (id_check.today() + timedelta(days=365)).isoformat()
    assert world["host"].put(f"/api/documents/{newest}/expiry", json={"expires_on": good}).status_code == 200
    assert ngo.get("/api/feed").json()["id_blocked"] is None
    assert ngo.post(f"/api/listings/{lid}/accept").status_code == 200


def test_reminders_are_sent_once(world, core_app):
    ngo = world["ngo"]
    set_expiry(core_app, ngo, id_check.today() + timedelta(days=3))
    with sessionmaker(core_app.state.engine)() as s:
        assert id_check.send_reminders(s) == 1
        s.commit()
        assert id_check.send_reminders(s) == 0
    titles = [n["title"] for n in ngo.get("/api/notifications").json()["items"]]
    assert "Your ID expires soon" in titles
