"""The restaurant's permanent 6-digit number at pickup, and the two photos at delivery."""
from datetime import timedelta

import pytest
from sqlalchemy import func, inspect, select, text, update
from sqlalchemy.orm import sessionmaker

from core_service import handover_proof, privacy
from core_service.models import Assignment, DeliveryPhoto, utcnow
from tests.test_fulfilment import accepted, act, arrive, collect, photos, recipient  # noqa: F401
from tests.test_listings import post, world  # noqa: F401  (world is a fixture)
from tests.test_onboarding import JPEG, PDF


def number(world):
    return world["rest"].get("/api/listings").json()[0]["assignment"]["pickup_number"]


def check(client, lid, **over):
    return act(client, lid, "inspection", **{"decision": "collect", "actual_quantity": 40, "observed_condition": "good", **over})


# ---------------------------------------------------------------- the number

def test_restaurant_sees_its_number_once_accepted_and_it_never_changes(world):
    rest, ngo = world["rest"], world["ngo"]
    lid = post(rest).json()["id"]
    assert rest.get("/api/listings").json()[0]["assignment"] is None
    ngo.post(f"/api/listings/{lid}/accept")
    first = number(world)
    assert len(first) == 6 and first.isdigit()
    act(ngo, lid, "release", reason="bike broke")
    ngo.post(f"/api/listings/{lid}/accept")
    assert number(world) == first
    collect(ngo, lid)
    act(ngo, lid, "store")
    assert "pickup_number" not in rest.get("/api/listings").json()[0]["assignment"]  # only while it is needed
    ngo.post(f"/api/listings/{post(rest, food_type='Idli').json()['id']}/accept")
    assert number(world) == first


def test_ngo_and_host_are_never_told_the_number(world, accepted):
    secret = number(world)
    for client, paths in ((world["ngo"], ("/api/pickups", "/api/feed", "/api/notifications")),
                          (world["host"], ("/api/listings", "/api/events", "/api/map"))):
        for path in paths:
            r = client.get(path)
            assert r.status_code == 200 and "pickup_number" not in r.text and secret not in r.text
    assert "pickup_number" not in world["rest"].get("/api/onboarding").text


def test_food_check_needs_the_number_first(world, accepted):
    ngo = world["ngo"]
    assert check(ngo, accepted).status_code == 409
    assert check(ngo, accepted, decision="reject", notes="sour").status_code == 409
    secret = number(world)
    wrong = "100000" if secret != "100000" else "100001"
    for bad, status in ((wrong, 422), ("123", 422), ("", 422)):
        assert act(ngo, accepted, "arrive", number=bad).status_code == status
    assert check(ngo, accepted).status_code == 409
    ok = act(ngo, accepted, "arrive", number=f"{secret[:3]} {secret[3:]}")
    assert ok.status_code == 200 and ok.json()["assignment"]["arrived_at"]
    assert world["rest"].get("/api/listings").json()[0]["assignment"]["arrived_at"]
    assert check(ngo, accepted).json()["status"] == "collected"


def test_five_wrong_numbers_lock_the_pickup(world, accepted, core_app):
    ngo, secret = world["ngo"], number(world)
    wrong = "100000" if secret != "100000" else "100001"
    for _ in range(handover_proof.MAX_WRONG):
        assert act(ngo, accepted, "arrive", number=wrong).status_code == 422
    assert act(ngo, accepted, "arrive", number=secret).status_code == 429
    with sessionmaker(core_app.state.engine)() as db:
        db.execute(update(Assignment).values(code_locked_until=utcnow() - timedelta(seconds=1)))
        db.commit()
    assert act(ngo, accepted, "arrive", number=secret).status_code == 200


def test_another_ngo_cannot_enter_it_and_a_new_one_must_enter_it_again(world, accepted):
    ngo, secret = world["ngo"], number(world)
    other = world["make_ngo"]("other@example.org")
    assert act(other, accepted, "arrive", number=secret).status_code == 404
    act(ngo, accepted, "arrive", number=secret)
    act(ngo, accepted, "release", reason="bike broke")
    other.post(f"/api/listings/{accepted}/accept")
    assert check(other, accepted).status_code == 409
    assert act(other, accepted, "arrive", number=secret).status_code == 200


def test_every_restaurant_has_a_different_number():
    used = {"100000"}
    for _ in range(500):
        n = handover_proof.new_number(used.__contains__)
        assert n not in used and len(n) == 6
        used.add(n)


# ---------------------------------------------------------------- the photos

def body(ngo):
    return {"recipient_id": recipient(ngo), "received_by": "Sister Mary"}


def test_delivery_needs_two_photos(world, accepted):
    ngo = world["ngo"]
    collect(ngo, accepted)
    data = body(ngo)
    send = lambda: ngo.post(f"/api/pickups/{accepted}/deliver", json=data)  # noqa: E731
    assert send().status_code == 422 and "2 photos" in send().json()["detail"]
    assert ngo.get("/api/pickups").json()[0]["status"] == "collected"      # nothing was recorded
    assert ngo.get("/api/pickups").json()[0]["handovers"] == []
    assert photos(ngo, accepted).status_code == 201
    done = send()
    assert done.status_code == 200 and len(done.json()["handovers"][0]["photos"]) == 2


@pytest.mark.parametrize("blobs,status", [((JPEG,), 422), ((JPEG, JPEG), 422), ((JPEG + b"1", PDF), 415),
                                          ((JPEG + b"1", b""), 415), ((JPEG + b"1", JPEG + b"2", JPEG + b"3"), 422)])
def test_bad_photos_are_refused(world, accepted, blobs, status):
    collect(world["ngo"], accepted)
    assert photos(world["ngo"], accepted, blobs).status_code == status


def test_photos_only_after_collecting_and_only_by_that_ngo(world, accepted):
    assert photos(world["ngo"], accepted).status_code == 409
    collect(world["ngo"], accepted)
    assert photos(world["make_ngo"]("other@example.org"), accepted).status_code == 404


def test_who_can_see_the_photos(world, accepted, core_app):
    ngo, rest, host = world["ngo"], world["rest"], world["host"]
    collect(ngo, accepted)
    photos(ngo, accepted, (JPEG + b"old1", JPEG + b"old2"))
    with sessionmaker(core_app.state.engine)() as db:
        waiting = db.scalar(select(DeliveryPhoto.id))
    assert ngo.get(f"/api/listings/{accepted}/delivery-photos/{waiting}").status_code == 404  # not submitted yet
    act(ngo, accepted, "deliver", **body(ngo))                                                 # replaces the old two
    ids = rest.get("/api/listings").json()[0]["handovers"][0]["photos"]
    assert len(ids) == 2 and waiting not in ids
    for client in (ngo, rest, host):
        got = [client.get(f"/api/listings/{accepted}/delivery-photos/{i}") for i in ids]
        assert {g.content for g in got} == {JPEG + b"1", JPEG + b"2"} and got[0].headers["content-type"] == "image/jpeg"
    other = world["make_ngo"]("other@example.org")
    assert other.get(f"/api/listings/{accepted}/delivery-photos/{ids[0]}").status_code == 404


def test_giving_out_stored_food_needs_new_photos_each_time(world, accepted):
    ngo = world["ngo"]
    collect(ngo, accepted)
    act(ngo, accepted, "store")
    item, data = ngo.get("/api/storage").json()[0]["id"], {**body(ngo), "quantity": 10}
    give = lambda: ngo.post(f"/api/storage/{item}/distribute", json=data)  # noqa: E731
    assert give().status_code == 422
    assert ngo.get("/api/storage").json()[0]["remaining_quantity"] == 40
    photos(ngo, accepted)
    assert give().status_code == 200 and give().status_code == 422  # the same photos do not count twice


def test_photos_are_deleted_after_90_days_and_on_erasure(world, accepted, core_app):
    ngo = world["ngo"]
    collect(ngo, accepted)
    act(ngo, accepted, "deliver", **body(ngo))
    folder = privacy.photo_folder(core_app.state.upload_dir)
    ngo_id = ngo.get("/api/me").json()["id"]
    exported = world["host"].get(f"/api/privacy/accounts/{ngo_id}/export").json()["delivery_photos"]
    assert len(exported) == 2 and "storage_key" not in exported[0]
    with sessionmaker(core_app.state.engine)() as db:
        assert privacy.purge(db, core_app.state.upload_dir)["delivery_photos"] == 0
        db.execute(update(DeliveryPhoto).values(created_at=utcnow() - timedelta(days=91)))
        if db.get_bind().dialect.name == "sqlite":
            assert len(list(folder.iterdir())) == 2
        assert privacy.purge(db, core_app.state.upload_dir)["delivery_photos"] == 2
        db.commit()
        assert db.scalar(select(func.count()).select_from(DeliveryPhoto)) == 0
        assert not folder.exists() or list(folder.iterdir()) == []


# ---------------------------------------------------------------- existing database

def test_upgrade_gives_existing_restaurants_a_number(world, accepted, core_app):
    from core_service.migrations import add_handover_proof
    engine = core_app.state.engine
    if engine.dialect.name != "sqlite":
        pytest.skip("rebuilds a table the SQLite way")
    with engine.begin() as c:  # put the three tables back to how they were before this upgrade
        c.execute(text("DROP TABLE delivery_photos"))
        old = [x["name"] for x in inspect(c).get_columns("restaurant_profiles") if x["name"] != "pickup_number"]
        c.execute(text(f"CREATE TABLE old_rp AS SELECT {', '.join(old)} FROM restaurant_profiles"))
        c.execute(text("DROP TABLE restaurant_profiles"))
        c.execute(text("ALTER TABLE old_rp RENAME TO restaurant_profiles"))
        for name in ("arrived_at", "code_fails", "code_locked_until"):
            c.execute(text(f"ALTER TABLE assignments DROP COLUMN {name}"))
        add_handover_proof(c)
        first = list(c.scalars(text("SELECT pickup_number FROM restaurant_profiles")))
        add_handover_proof(c)
        assert list(c.scalars(text("SELECT pickup_number FROM restaurant_profiles"))) == first
    assert first and all(len(n) == 6 for n in first) and len(set(first)) == len(first)
    assert arrive(world["ngo"], accepted).status_code == 200   # a pickup that was already in progress still works
    assert collect(world["ngo"], accepted).status_code == 200
