"""Phase 4: pickup, inspection, delivery and NGO storage (spec Modules 8 and 9)."""
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from core_service import fulfilment
from core_service.models import Account, Assignment, FoodListing, RestaurantProfile, StorageItem
from core_service.onboarding import RuleError
from tests.conftest import CORE, svc
from tests.test_onboarding import JPEG
from tests.test_listings import now, post, world  # noqa: F401  (world is a fixture)

ORPHANAGE = {"name": "Sunshine Orphanage", "kind": "orphanage", "address": "8 Lake Rd, Bengaluru",
             "latitude": 12.97, "longitude": 77.61, "contact_phone": "+91 90000 22222"}


@pytest.fixture
def accepted(world):
    listing_id = post(world["rest"]).json()["id"]  # 40 portions
    assert world["ngo"].post(f"/api/listings/{listing_id}/accept").status_code == 200
    return listing_id


def act(client, listing_id, action, **body):
    if action == "deliver":
        photos(client, listing_id)
    return client.post(f"/api/pickups/{listing_id}/{action}", json=body)


def photos(client, listing_id, blobs=(JPEG + b"1", JPEG + b"2")):
    """The two photos a delivery needs."""
    return client.post(f"/api/listings/{listing_id}/delivery-photos",
                       files=[("photos", (f"{i}.jpg", b, "image/jpeg")) for i, b in enumerate(blobs)])


def arrive(client, listing_id):
    """Enter the restaurant's permanent number, as if they had read it out."""
    with sessionmaker(CORE["app"].state.engine)() as db:
        food = db.get(FoodListing, listing_id)
        number = db.get(RestaurantProfile, food.restaurant_id).pickup_number
    return act(client, listing_id, "arrive", number=number or "")


def collect(client, listing_id, qty=40, **extra):
    arrive(client, listing_id)
    return act(client, listing_id, "inspection", decision="collect", actual_quantity=qty,
               observed_condition="good", **extra)


def recipient(client):
    return client.post("/api/recipients", json=ORPHANAGE).json()["id"]


# ---------------------------------------------------------------- pickup and inspection (Module 8)

def test_recipient_phone_is_optional_but_validated(world):
    ngo = world["ngo"]
    for phone in ("abc", "1234567"):
        assert ngo.post("/api/recipients", json={**ORPHANAGE, "contact_phone": phone}).status_code == 422
    response = ngo.post("/api/recipients", json={**ORPHANAGE, "contact_phone": "  "})
    assert response.status_code == 201 and response.json()["contact_phone"] is None


def test_blank_recipient_details(world):
    for field in ("name", "address"):
        for value in ("  ", " x "):
            data = {**ORPHANAGE, field: value}
            assert world["ngo"].post("/api/recipients", json=data).status_code == 422


def test_full_flow_to_delivery(world, accepted):
    ngo, rest = world["ngo"], world["rest"]
    assert act(ngo, accepted, "start").json()["assignment"]["status"] == "en_route"
    r = collect(ngo, accepted)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "collected" and r.json()["inspection"]["outcome"] == "full"
    rid = recipient(ngo)
    d = act(ngo, accepted, "deliver", recipient_id=rid, received_by="Sister Mary")
    assert d.status_code == 200, d.text
    body = d.json()
    assert body["status"] == "delivered" and body["handovers"][0]["recipient"]["name"] == "Sunshine Orphanage"
    assert body["handovers"][0]["quantity"] == 40 and body["handovers"][0]["received_by"] == "Sister Mary"
    # The restaurant sees the whole story.
    mine = rest.get("/api/listings").json()[0]
    assert mine["status"] == "delivered" and mine["inspection"]["actual_quantity"] == 40
    assert mine["handovers"][0]["recipient"]["kind"] == "orphanage"
    # Host listing shows it too, and the agent is free for the next pickup.
    assert world["host"].get("/api/listings").json()[0]["status"] == "delivered"
    nxt = post(rest, food_type="Idli").json()["id"]
    assert ngo.post(f"/api/listings/{nxt}/accept").status_code == 200


@pytest.mark.parametrize("action", ["store", "dispose", "deliver"])
def test_stale_pickup_cannot_overwrite_delivery(core_app, world, accepted, action):
    ngo = world["ngo"]
    assert collect(ngo, accepted).status_code == 200
    recipient_id = recipient(ngo)
    with sessionmaker(core_app.state.engine)() as db:
        # Keep the original assignment in this session while another request delivers it.
        assignment = db.scalar(select(Assignment).where(Assignment.listing_id == accepted))
        agent = db.get(Account, assignment.agent_id)
        delivery = act(ngo, accepted, "deliver", recipient_id=recipient_id, received_by="Sister Mary")
        assert delivery.status_code == 200
        assert assignment.status == "collected"
        with pytest.raises(RuleError) as conflict:
            if action == "store":
                fulfilment.store(db, agent, accepted, location=None, notes=None)
            elif action == "dispose":
                fulfilment.dispose_pickup(db, agent, accepted, "Spoiled")
            else:
                fulfilment.deliver(db, agent, accepted, recipient_id=recipient_id,
                                   received_by="Sister Mary", notes=None)
        assert conflict.value.status == 409

    listing = world["rest"].get("/api/listings").json()[0]
    assert listing["status"] == "delivered"
    assert [entry["kind"] for entry in listing["handovers"]] == ["delivered"]
    assert ngo.get("/api/storage").json() == []


def test_food_not_collected_until_inspection(world, accepted):
    rid = recipient(world["ngo"])
    assert act(world["ngo"], accepted, "deliver", recipient_id=rid, received_by="X Y").status_code == 409
    assert act(world["ngo"], accepted, "store").status_code == 409


def test_partial_quantity_needs_note(world, accepted):
    ngo = world["ngo"]
    assert collect(ngo, accepted, qty=30).status_code == 422
    r = collect(ngo, accepted, qty=30, notes="Only 30 portions were packed")
    assert r.status_code == 200 and r.json()["inspection"]["outcome"] == "partial"
    assert r.json()["inspection"]["listed_quantity"] == 40


@pytest.mark.parametrize("body", [
    {"decision": "collect", "actual_quantity": 50, "observed_condition": "good"},     # more than listed
    {"decision": "collect", "actual_quantity": 0, "observed_condition": "good"},
    {"decision": "collect", "actual_quantity": 10, "observed_condition": "spoiled"},  # spoiled must be rejected
    {"decision": "collect", "actual_quantity": 10, "observed_condition": "smelly"},
    {"decision": "maybe", "actual_quantity": 10, "observed_condition": "good"},
    {"decision": "reject", "observed_condition": "spoiled"},                          # reject needs a reason
])
def test_inspection_validation(world, accepted, body):
    arrive(world["ngo"], accepted)
    assert world["ngo"].post(f"/api/pickups/{accepted}/inspection", json=body).status_code == 422


def test_reject_closes_listing_and_frees_agent(world, accepted):
    ngo = world["ngo"]
    arrive(ngo, accepted)
    r = act(ngo, accepted, "inspection", decision="reject", observed_condition="spoiled", notes="Food smelled sour")
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert world["rest"].get("/api/listings").json()[0]["inspection"]["notes"] == "Food smelled sour"
    assert "pickup.rejected" in [e["type"] for e in world["host"].get("/api/events").json()]
    assert ngo.post(f"/api/listings/{post(world['rest']).json()['id']}/accept").status_code == 200


def test_release_reoffers_food(world, accepted):
    second = world["make_ngo"]("second@example.org")
    act(world["ngo"], accepted, "start")
    r = world["ngo"].post(f"/api/pickups/{accepted}/release", json={"reason": "Vehicle broke down"})
    assert r.status_code == 200 and r.json()["status"] == "active"
    assert [x["id"] for x in second.get("/api/feed").json()["listings"]] == [accepted]
    assert second.post(f"/api/listings/{accepted}/accept").status_code == 200  # reassigned
    assert world["ngo"].get("/api/pickups").json() == []


@pytest.mark.parametrize("action", ["start", "release", "inspect"])
def test_stale_action_cannot_undo_collection(core_app, world, accepted, action):
    with core_app.state.SessionLocal() as db:
        assignment = db.scalar(select(Assignment).where(Assignment.listing_id == accepted))
        agent = db.get(Account, assignment.agent_id)
        assert collect(world["ngo"], accepted).status_code == 200
        assert assignment.status == "accepted"
        with pytest.raises(RuleError) as conflict:
            if action == "start":
                fulfilment.start_trip(db, agent, accepted)
            elif action == "release":
                fulfilment.release(db, agent, accepted, "Vehicle broke down", 5)
            else:
                fulfilment.inspect(db, agent, accepted, decision="reject", actual_quantity=0,
                                   observed_condition="spoiled", notes="Conflicting inspection")
        assert conflict.value.status == 409

    listing = world["rest"].get("/api/listings").json()[0]
    assert listing["status"] == "collected"
    assert listing["inspection"]["outcome"] == "full"


def test_cannot_release_after_collection(world, accepted):
    collect(world["ngo"], accepted)
    assert world["ngo"].post(f"/api/pickups/{accepted}/release", json={}).status_code == 409


def test_other_agent_cannot_touch_pickup(world, accepted):
    other = world["make_ngo"]("other@example.org")
    assert act(other, accepted, "start").status_code == 404
    assert collect(other, accepted).status_code == 404


def test_expired_food_cannot_be_collected_or_delivered(core_app, world, accepted):
    with sessionmaker(core_app.state.engine)() as s:
        s.get(FoodListing, accepted).expires_at = now() - timedelta(minutes=1)
        s.commit()
    assert collect(world["ngo"], accepted).status_code == 409


def test_dispose_after_expiry_in_transit(core_app, world, accepted):
    ngo = world["ngo"]
    collect(ngo, accepted)
    with sessionmaker(core_app.state.engine)() as s:
        s.get(FoodListing, accepted).expires_at = now() - timedelta(minutes=1)
        s.commit()
    rid = recipient(ngo)
    assert act(ngo, accepted, "deliver", recipient_id=rid, received_by="X Y").status_code == 409
    assert act(ngo, accepted, "dispose").status_code == 422  # reason required
    r = act(ngo, accepted, "dispose", reason="Expired in traffic")
    assert r.status_code == 200 and r.json()["status"] == "disposed"


# ---------------------------------------------------------------- delivery and storage (Module 9)

def test_delivery_needs_own_recipient_and_receiver_name(world, accepted):
    ngo = world["ngo"]
    collect(ngo, accepted)
    other = world["make_ngo"]("other@example.org")
    foreign = recipient(other)
    assert act(ngo, accepted, "deliver", recipient_id=foreign, received_by="X Y").status_code == 404
    rid = recipient(ngo)
    assert act(ngo, accepted, "deliver", recipient_id=rid, received_by=" ").status_code == 422


def test_recipient_place_must_be_near_the_ngo(world, core_app):
    ngo = world["ngo"]
    swapped = {**ORPHANAGE, "name": "High", "latitude": 77.61, "longitude": 12.97}  # numbers typed the wrong way round
    r = ngo.post("/api/recipients", json=swapped)
    assert r.status_code == 422 and "km from your NGO" in r.json()["detail"]
    rid = ngo.post("/api/recipients", json=ORPHANAGE).json()["id"]
    assert ngo.get("/api/recipients").json()[0]["location_ok"] is True
    # a place saved far away before this check existed is flagged and can be marked again
    from sqlalchemy.orm import sessionmaker
    from core_service.models import Recipient
    with sessionmaker(core_app.state.engine)() as s:
        s.get(Recipient, rid).latitude = 60.0
        s.commit()
    assert ngo.get("/api/recipients").json()[0]["location_ok"] is False
    assert ngo.put(f"/api/recipients/{rid}/location", json={"latitude": 60.0, "longitude": 10.0}).status_code == 422
    assert ngo.put(f"/api/recipients/{rid}/location", json={"latitude": 12.971, "longitude": 77.611}).status_code == 200
    assert ngo.get("/api/recipients").json()[0]["location_ok"] is True


def test_recipient_validation(world):
    assert world["ngo"].post("/api/recipients", json={**ORPHANAGE, "kind": "zoo"}).status_code == 422
    assert world["ngo"].post("/api/recipients", json={**ORPHANAGE, "name": ""}).status_code == 422
    assert [r["name"] for r in world["ngo"].get("/api/recipients").json()] == []


def test_store_then_distribute_in_parts(world, accepted):
    ngo = world["ngo"]
    collect(ngo, accepted)
    r = act(ngo, accepted, "store", notes="Fridge 2")
    assert r.status_code == 200 and r.json()["status"] == "stored"
    stock = ngo.get("/api/storage").json()
    assert len(stock) == 1 and stock[0]["remaining_quantity"] == 40 and stock[0]["location"] == "4 Church St, Bengaluru"
    item = stock[0]["id"]
    rid = recipient(ngo)
    assert ngo.post(f"/api/storage/{item}/distribute",
                    json={"recipient_id": rid, "quantity": 50, "received_by": "Sister Mary"}).status_code == 422
    photos(ngo, accepted)
    s1 = ngo.post(f"/api/storage/{item}/distribute", json={"recipient_id": rid, "quantity": 25, "received_by": "Sister Mary"})
    assert s1.json()["remaining_quantity"] == 15 and s1.json()["status"] == "in_stock"
    photos(ngo, accepted)
    s2 = ngo.post(f"/api/storage/{item}/distribute", json={"recipient_id": rid, "quantity": 15, "received_by": "Sister Mary"})
    assert s2.json()["status"] == "distributed"
    assert ngo.post(f"/api/storage/{item}/dispose", json={"reason": "x"}).status_code == 409
    kinds = [h["kind"] for h in world["rest"].get("/api/listings").json()[0]["handovers"]]
    assert kinds == ["stored", "distributed", "distributed"]
    # Storing frees the agent for the next pickup.
    assert ngo.post(f"/api/listings/{post(world['rest']).json()['id']}/accept").status_code == 200


@pytest.mark.parametrize("action", ["distribute", "dispose"])
def test_stale_stock_update_is_rejected(core_app, world, accepted, action):
    ngo = world["ngo"]
    collect(ngo, accepted)
    act(ngo, accepted, "store")
    item_id = ngo.get("/api/storage").json()[0]["id"]
    recipient_id = recipient(ngo)

    # Keep the original balance cached while another request distributes 25 portions.
    with sessionmaker(core_app.state.engine)() as db:
        item = db.get(StorageItem, item_id)
        agent = db.get(Account, item.ngo_id)
        photos(ngo, accepted)
        response = ngo.post(f"/api/storage/{item_id}/distribute",
                            json={"recipient_id": recipient_id, "quantity": 25, "received_by": "Sister Mary"})
        assert response.status_code == 200
        assert item.remaining_quantity == 40
        with pytest.raises(RuleError) as conflict:
            if action == "distribute":
                fulfilment.distribute(db, agent, item_id, recipient_id=recipient_id, quantity=25,
                                      received_by="Sister Mary", notes=None)
            else:
                fulfilment.dispose_stock(db, agent, item_id, "Spoiled")
        assert conflict.value.status == 409

    assert ngo.get("/api/storage").json()[0]["remaining_quantity"] == 15
    handovers = world["rest"].get("/api/listings").json()[0]["handovers"]
    assert [entry["kind"] for entry in handovers] == ["stored", "distributed"]


def test_expired_stock_must_be_disposed(core_app, world, accepted):
    ngo = world["ngo"]
    collect(ngo, accepted)
    act(ngo, accepted, "store")
    item = ngo.get("/api/storage").json()[0]["id"]
    with sessionmaker(core_app.state.engine)() as s:
        s.get(StorageItem, item).expires_at = now() - timedelta(minutes=1)
        s.commit()
    stock = ngo.get("/api/storage").json()[0]
    assert stock["expired"] is True
    rid = recipient(ngo)
    assert ngo.post(f"/api/storage/{item}/distribute",
                    json={"recipient_id": rid, "quantity": 5, "received_by": "A B"}).status_code == 409
    d = ngo.post(f"/api/storage/{item}/dispose", json={"reason": "Past best-before"})
    assert d.json()["status"] == "disposed" and d.json()["remaining_quantity"] == 0


def test_host_sees_all_storage(world, accepted, core):
    collect(world["ngo"], accepted)
    act(world["ngo"], accepted, "store")
    rows = world["host"].get("/api/storage").json()
    assert rows[0]["ngo_name"] == "NGO near@example.org" and rows[0]["remaining_quantity"] == 40
    assert core.get("/internal/storage", headers=svc("ngo")).status_code == 403


def test_unknown_pickup_action_and_wrong_portal(world, accepted, core):
    assert world["ngo"].post(f"/api/pickups/{accepted}/teleport", json={}).status_code == 404
    rest_id = world["rest"].get("/api/me").json()["id"]
    assert core.post(f"/internal/pickups/{accepted}/start", params={"agent_id": rest_id},
                     headers=svc("restaurant")).status_code == 403


def test_uncollected_pickup_expires_and_frees_the_agent(core_app, world, accepted):
    with sessionmaker(core_app.state.engine)() as s:
        s.get(FoodListing, accepted).expires_at = now() - timedelta(minutes=1)
        s.commit()
    past = world["ngo"].get("/api/pickups").json()[0]
    assert past["status"] == "expired" and past["assignment"]["status"] == "expired"
    assert world["ngo"].post(f"/api/listings/{post(world['rest']).json()['id']}/accept").status_code == 200
    assert "pickup.expired" in [e["type"] for e in world["host"].get("/api/events").json()]
