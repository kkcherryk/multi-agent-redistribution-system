"""Changing a document after approval: the host must accept the new file before it replaces the old one."""
from datetime import timedelta

from core_service import id_check
from tests.conftest import applicant
from tests.test_id_expiry import reads
from tests.test_listings import world  # noqa: F401
from tests.test_onboarding import JPEG, PDF, PNG


def docs(c, kind):
    return [d for d in c.get("/api/onboarding").json()["documents"] if d["kind"] == kind]


def ask(c, doc_id, data=JPEG, name="new.jpg", ctype="image/jpeg"):
    return c.post(f"/api/documents/{doc_id}/edit", files={"file": (name, data, ctype)})


def decide(host, edit_id, **body):
    return host.post(f"/api/document-edits/{edit_id}/decision", json=body)


def test_new_file_waits_and_replaces_the_old_one_only_when_accepted(world):
    rest, host = world["rest"], world["host"]
    old = docs(rest, "restaurant_photo")[0]
    count = len(docs(rest, "restaurant_photo"))
    edit = ask(rest, old["id"])
    assert edit.status_code == 201, edit.text
    eid = edit.json()["id"]
    now = docs(rest, "restaurant_photo")[0]
    assert now["id"] == old["id"] and now["edit"]["status"] == "pending" and now["edit"]["filename"] == "new.jpg"
    assert rest.get("/api/me").json()["status"] == "verified"  # they keep working meanwhile
    assert rest.get(f"/api/documents/{old['id']}").content == PNG
    row = host.get("/api/document-edits").json()[0]
    assert row["id"] == eid and row["current"]["id"] == old["id"] and row["label"] == "Restaurant photo"
    assert host.get(f"/api/documents/{eid}").content == JPEG == rest.get(f"/api/documents/{eid}").content
    assert any(n["kind"] == "document_edit" for n in host.get("/api/notifications").json()["items"])

    assert decide(host, eid, accept=True).status_code == 200
    after = docs(rest, "restaurant_photo")
    assert len(after) == count and after[-1]["filename"] == "new.jpg" and after[-1]["edit"] is None
    assert rest.get(f"/api/documents/{after[-1]['id']}").content == JPEG
    assert rest.get(f"/api/documents/{old['id']}").status_code == 404
    assert host.get("/api/document-edits").json() == []
    assert decide(host, eid, accept=True).status_code == 409
    assert any(n["kind"] == "document_edit_accepted" for n in rest.get("/api/notifications").json()["items"])


def test_decline_needs_a_reason_and_keeps_the_old_file(world):
    rest, host = world["rest"], world["host"]
    old = docs(rest, "food_licence")[0]
    eid = ask(rest, old["id"], PDF, "l.pdf", "application/pdf").json()["id"]
    assert decide(host, eid, accept=False).status_code == 422
    assert decide(host, eid, accept=False, note="Wrong licence").status_code == 200
    now = docs(rest, "food_licence")[0]
    assert now["id"] == old["id"] and now["edit"]["status"] == "declined" and now["edit"]["note"] == "Wrong licence"
    assert rest.get(f"/api/documents/{eid}").status_code == 404
    assert decide(host, eid, accept=True).status_code == 409
    assert ask(rest, old["id"]).status_code == 201  # they may try again
    assert docs(rest, "food_licence")[0]["edit"]["status"] == "pending"


def test_a_second_edit_replaces_the_first_and_it_can_be_taken_back(world):
    rest, host = world["rest"], world["host"]
    old = docs(rest, "restaurant_photo")[0]
    first = ask(rest, old["id"]).json()["id"]
    second = ask(rest, old["id"], PNG, "two.png", "image/png").json()["id"]
    assert [e["id"] for e in host.get("/api/document-edits").json()] == [second]
    assert decide(host, first, accept=True).status_code == 409
    assert rest.delete(f"/api/documents/{old['id']}/edit").status_code == 204
    assert host.get("/api/document-edits").json() == [] and docs(rest, "restaurant_photo")[0]["edit"] is None


def test_file_rules_and_ownership(world):
    rest, ngo, host = world["rest"], world["make_ngo"]("edits@example.org"), world["host"]
    photo = docs(rest, "restaurant_photo")[0]["id"]
    assert ask(rest, photo, PDF, "x.pdf", "application/pdf").status_code == 415
    assert ask(rest, photo, b"").status_code == 422
    assert ask(ngo, photo).status_code == 404
    eid = ask(rest, photo).json()["id"]
    assert ngo.get(f"/api/documents/{eid}").status_code == 404
    assert ngo.delete(f"/api/documents/{photo}/edit").status_code == 404
    assert rest.post(f"/api/document-edits/{eid}/decision", json={"accept": True}).status_code == 404


def test_before_sending_the_application_files_are_changed_directly(portals):
    c = portals["restaurant"]
    c.post("/api/register", json=applicant(email="draft@example.org"))
    d = c.post("/api/documents", data={"kind": "restaurant_photo"}, files={"file": ("a.png", PNG, "image/png")}).json()
    assert ask(c, d["id"]).status_code == 409


def test_a_new_id_needs_a_valid_expiry_date(world, monkeypatch):
    ngo, host = world["make_ngo"]("idedit@example.org"), world["host"]
    old = docs(ngo, "representative_id")[0]
    reads(monkeypatch, "unreadable")
    eid = ask(ngo, old["id"]).json()["id"]
    assert decide(host, eid, accept=True).status_code == 422
    past = (id_check.today() - timedelta(days=1)).isoformat()
    assert decide(host, eid, accept=True, expires_on=past).status_code == 409
    assert docs(ngo, "representative_id")[0]["edit"]["status"] == "pending"  # nothing changed by the refusals
    good = (id_check.today() + timedelta(days=300)).isoformat()
    assert decide(host, eid, accept=True, expires_on=good).status_code == 200
    new = docs(ngo, "representative_id")
    assert len(new) == 1 and new[0]["expires_on"] == good and new[0]["expiry_status"] == "host"
