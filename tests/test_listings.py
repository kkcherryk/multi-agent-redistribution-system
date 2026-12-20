"""Phase 3: food listings, expiry, nearby-NGO alerts and first-accept claims (spec Modules 6 and 7)."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from core_service.listings import cancel_listing
from core_service.models import Account, Assignment, FoodListing, ListingStatus
from core_service.onboarding import RuleError
from tests.conftest import HOST_EMAIL, HOST_PASSWORD, applicant, svc
from tests.test_onboarding import JPEG, NGO_PROFILE, PDF, PNG, RESTAURANT_PROFILE, complete_ngo, complete_restaurant

MYSURU = {"latitude": 12.2958, "longitude": 76.6394}  # ~130 km from the Bengaluru restaurant


def now():
    return datetime.now(timezone.utc)


def listing_data(**over):
    data = {"food_type": "Veg biryani", "description": "Packed in foil trays", "dietary": "veg", "quantity": 40,
            "unit": "portions", "condition": "fresh", "prepared_at": (now() - timedelta(hours=1)).isoformat(),
            "expires_at": (now() + timedelta(hours=4)).isoformat(), "pickup_notes": "Back door",
            "safety_confirmed": True}
    data.update(over)
    return data


def post(client, photo=PNG, **over):
    return client.post("/api/listings", data={"data": json.dumps(listing_data(**over))},
                       files={"photo": ("food.png", photo, "image/png")})


def new_client(portals, portal):
    return TestClient(portals[portal].app)


@pytest.fixture
def world(portals):
    """A verified restaurant, a verified + available nearby NGO, and a signed-in host."""
    host = portals["admin"]
    assert host.post("/api/login", json={"email": HOST_EMAIL, "password": HOST_PASSWORD}).status_code == 200

    def verify(client):
        client.post("/api/submit")
        acc_id = client.get("/api/me").json()["id"]
        assert host.post(f"/api/accounts/{acc_id}/review", json={"decision": "verify"}).status_code == 200
        return acc_id

    rest = portals["restaurant"]
    complete_restaurant(rest)
    verify(rest)

    def make_ngo(email, location=None, available=True, verified=True):
        c = new_client(portals, "ngo")
        c.post("/api/register", json=applicant(email=email, name="NGO " + email))
        c.put("/api/profile", json={**NGO_PROFILE, "ngo_name": "NGO " + email, "ngo_registration_id": "REG-" + email, **(location or {})})
        c.post("/api/documents", data={"kind": "representative_photo"}, files={"file": ("p.jpg", JPEG, "image/jpeg")})
        c.post("/api/documents", data={"kind": "ngo_registration"}, files={"file": ("r.pdf", PDF, "application/pdf")})
        c.post("/api/documents", data={"kind": "representative_id"}, files={"file": ("i.png", PNG, "image/png")})
        if verified:
            verify(c)
        if available:
            assert c.put("/api/availability", json={"available": True}).status_code == 200
        return c

    return {"host": host, "rest": rest, "ngo": make_ngo("near@example.org"), "make_ngo": make_ngo, "verify": verify}


# ---------------------------------------------------------------- posting (Module 6)

def test_unverified_restaurant_cannot_post(portals):
    rest = portals["restaurant"]
    complete_restaurant(rest)
    r = post(rest)
    assert r.status_code == 403 and "verified" in r.json()["detail"]


def test_verified_restaurant_posts_listing(world):
    r = post(world["rest"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "active" and body["quantity"] == 40 and body["unit"] == "portions"
    assert body["latitude"] == RESTAURANT_PROFILE["latitude"]  # pickup point comes from the verified profile
    assert body["photo_id"] and body["assignment"] is None
    assert [x["id"] for x in world["rest"].get("/api/listings").json()] == [body["id"]]


@pytest.mark.parametrize("over,status", [
    ({"expires_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()}, 422),     # already expired
    ({"expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()}, 422),     # too soon to collect
    ({"expires_at": (datetime.now(timezone.utc) + timedelta(hours=80)).isoformat()}, 422),      # beyond 72 h
    ({"prepared_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}, 422),      # prepared in future
    ({"prepared_at": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
      "expires_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()}, 422),      # expiry before prep
    ({"quantity": 0}, 422), ({"unit": "litres"}, 422), ({"dietary": "vegan"}, 422),
    ({"condition": "spoiled"}, 422), ({"food_type": " "}, 422),
])
def test_listing_validation(world, over, status):
    assert post(world["rest"], **over).status_code == status


def test_listing_photo_required_and_must_be_image(world):
    assert post(world["rest"], photo=b"").status_code == 422
    assert post(world["rest"], photo=PDF).status_code == 415
    assert post(world["rest"], photo=b"<html>").status_code == 415


# ---------------------------------------------------------------- nearby alerts (Module 7)

def test_only_nearby_verified_available_agents_are_alerted(world, portals):
    far = world["make_ngo"]("far@example.org", location=MYSURU)
    busy = world["make_ngo"]("off@example.org", available=False)
    unverified = world["make_ngo"]("new@example.org", verified=False)
    listing = post(world["rest"]).json()

    feed = world["ngo"].get("/api/feed").json()
    assert feed["radius_km"] == 5.0
    item = feed["listings"][0]
    assert item["id"] == listing["id"] and item["alerted"] and item["new"] and item["distance_km"] < 1
    assert world["ngo"].get("/api/feed").json()["listings"][0]["new"] is False  # alert marked as seen
    assert far.get("/api/feed").json()["listings"] == []
    assert busy.get("/api/feed").json()["listings"][0]["alerted"] is False  # visible in feed, but was not alerted
    assert unverified.get("/api/feed").status_code == 403
    assert world["host"].get("/api/listings").json()[0]["notified_agents"] == 1


def test_feed_hides_restaurant_badge_and_contact_until_accepted(world):
    post(world["rest"])
    item = world["ngo"].get("/api/feed").json()["listings"][0]
    assert "badges" not in json.dumps(item) and "phone" not in item["restaurant"]
    assert item["restaurant"]["name"] == "Green Bowl Kitchen" and item["restaurant"]["address"]


def test_agent_becoming_available_is_alerted_about_waiting_food(world):
    late = world["make_ngo"]("late@example.org", available=False)
    listing_id = post(world["rest"]).json()["id"]
    assert late.get("/api/feed").json()["listings"][0]["alerted"] is False
    late.put("/api/availability", json={"available": True})
    item = late.get("/api/feed").json()["listings"][0]
    assert item["id"] == listing_id and item["alerted"] and item["new"]


# ---------------------------------------------------------------- accepting (first come, no double assignment)

def test_first_accept_wins_and_restaurant_sees_collector(world):
    second = world["make_ngo"]("second@example.org")
    listing_id = post(world["rest"]).json()["id"]
    r = world["ngo"].post(f"/api/listings/{listing_id}/accept")
    assert r.status_code == 200, r.text
    pickup = r.json()
    assert pickup["status"] == "assigned" and pickup["restaurant"]["phone"] == "+91 98765 43210"
    again = second.post(f"/api/listings/{listing_id}/accept")
    assert again.status_code == 409 and "already been taken" in again.json()["detail"]
    mine = world["rest"].get("/api/listings").json()[0]
    assert mine["status"] == "assigned" and mine["assignment"]["representative_name"] == "Ravi Kumar"
    assert world["ngo"].get("/api/feed").json()["listings"] == []  # no longer offered
    assert [p["id"] for p in world["ngo"].get("/api/pickups").json()] == [listing_id]


def test_one_active_pickup_per_agent(world):
    first = post(world["rest"]).json()["id"]
    second = post(world["rest"], food_type="Chapati").json()["id"]
    assert world["ngo"].post(f"/api/listings/{first}/accept").status_code == 200
    r = world["ngo"].post(f"/api/listings/{second}/accept")
    assert r.status_code == 409 and "current pickup" in r.json()["detail"]


def _titles(client):
    return [n["title"] for n in client.get("/api/notifications").json()["items"]]


def test_delivering_agent_only_hears_about_food_on_the_way(world):
    ngo = world["ngo"]
    first = post(world["rest"]).json()["id"]
    assert ngo.post(f"/api/listings/{first}/accept").status_code == 200
    # 3 km from the restaurant: new food there is not on the way - no alert, not in the list, cannot take it
    ngo.put("/api/location", json={"latitude": 12.9757 + 0.027, "longitude": 77.6050})
    far = post(world["rest"], food_type="Chapati").json()["id"]
    assert not any("Chapati" in t for t in _titles(ngo))
    assert ngo.get("/api/feed").json()["listings"] == []
    r = ngo.post(f"/api/listings/{far}/accept")
    assert r.status_code == 409 and "1 km" in r.json()["detail"]
    # standing at the restaurant: new food there is on the way - alerted, listed and can be taken
    ngo.put("/api/location", json={"latitude": 12.9758, "longitude": 77.6051})
    near = post(world["rest"], food_type="Idli").json()["id"]
    assert "Food on your way: Idli" in _titles(ngo)
    feed = ngo.get("/api/feed").json()["listings"]
    assert {x["id"] for x in feed} == {far, near} and all(x["on_the_way"] for x in feed)
    assert ngo.post(f"/api/listings/{near}/accept").status_code == 200
    # two pickups is the most: nothing more until one is finished
    assert ngo.get("/api/feed").json()["listings"] == []
    assert ngo.post(f"/api/listings/{far}/accept").status_code == 409


def test_unavailable_or_far_agent_cannot_accept(world):
    listing_id = post(world["rest"]).json()["id"]
    far = world["make_ngo"]("far@example.org", location=MYSURU)
    assert far.post(f"/api/listings/{listing_id}/accept").status_code == 403
    world["ngo"].put("/api/availability", json={"available": False})
    assert world["ngo"].post(f"/api/listings/{listing_id}/accept").status_code == 409


def test_database_rejects_second_assignment(core_app, world):
    listing_id = post(world["rest"]).json()["id"]
    agent_id = world["ngo"].get("/api/me").json()["id"]
    world["ngo"].post(f"/api/listings/{listing_id}/accept")
    with sessionmaker(core_app.state.engine)() as s:
        s.add(Assignment(listing_id=listing_id, agent_id=agent_id, distance_km=0.1))
        with pytest.raises(IntegrityError):
            s.flush()


# ---------------------------------------------------------------- cancel and expiry

def test_cancel_rules(world, portals):
    listing_id = post(world["rest"]).json()["id"]
    other = new_client(portals, "restaurant")
    other.post("/api/register", json=applicant(email="other@example.org"))
    assert other.post(f"/api/listings/{listing_id}/cancel").status_code == 404
    assert world["rest"].post(f"/api/listings/{listing_id}/cancel").json()["status"] == "cancelled"
    assert world["ngo"].post(f"/api/listings/{listing_id}/accept").status_code == 409
    assigned = post(world["rest"]).json()["id"]
    world["ngo"].post(f"/api/listings/{assigned}/accept")
    assert world["rest"].post(f"/api/listings/{assigned}/cancel").status_code == 409


def test_stale_cancellation_preserves_accepted_pickup(core_app, world):
    listing_id = post(world["rest"]).json()["id"]
    with sessionmaker(core_app.state.engine)() as db:
        listing = db.get(FoodListing, listing_id)
        restaurant = db.get(Account, listing.restaurant_id)

        # The NGO accepts after the cancellation request has read the listing.
        assert world["ngo"].post(f"/api/listings/{listing_id}/accept").status_code == 200
        assert listing.status == ListingStatus.ACTIVE
        with pytest.raises(RuleError) as conflict:
            cancel_listing(db, restaurant, listing, portal="restaurant")
        assert conflict.value.status == 409
        db.refresh(listing)
        assert listing.status == ListingStatus.ASSIGNED

    events = world["host"].get("/api/events").json()
    assert "listing.cancelled" not in [event["type"] for event in events]


def test_expired_listing_drops_out_and_cannot_be_accepted(core_app, world):
    listing_id = post(world["rest"]).json()["id"]
    with sessionmaker(core_app.state.engine)() as s:  # simulate time passing
        s.get(FoodListing, listing_id).expires_at = now() - timedelta(minutes=1)
        s.commit()
    assert world["ngo"].get("/api/feed").json()["listings"] == []
    assert world["ngo"].post(f"/api/listings/{listing_id}/accept").status_code == 409
    assert world["rest"].get("/api/listings").json()[0]["status"] == "expired"
    assert "listing.expired" in [e["type"] for e in world["host"].get("/api/events").json()]


# ---------------------------------------------------------------- access control

def test_listing_photo_access(world, portals, core):
    listing_id = post(world["rest"]).json()["id"]
    assert world["rest"].get(f"/api/listings/{listing_id}/photo").content == PNG
    assert world["ngo"].get(f"/api/listings/{listing_id}/photo").content == PNG      # nearby agent
    assert world["host"].get(f"/api/listings/{listing_id}/photo").content == PNG
    far = world["make_ngo"]("far@example.org", location=MYSURU)
    assert far.get(f"/api/listings/{listing_id}/photo").status_code == 404
    other = new_client(portals, "restaurant")
    other.post("/api/register", json=applicant(email="other@example.org"))
    assert other.get(f"/api/listings/{listing_id}/photo").status_code == 404


def test_portals_cannot_act_for_other_roles(world, core):
    rest_id = world["rest"].get("/api/me").json()["id"]
    agent_id = world["ngo"].get("/api/me").json()["id"]
    assert core.get(f"/internal/agents/{rest_id}/feed", headers=svc("ngo")).status_code == 403
    assert core.get(f"/internal/agents/{agent_id}/feed", headers=svc("restaurant")).status_code == 403
    assert core.get(f"/internal/restaurants/{rest_id}/listings", headers=svc("ngo")).status_code == 403
    assert core.get("/internal/listings", headers=svc("restaurant")).status_code == 403
    assert world["ngo"].post("/api/listings", data={"data": "{}"}).status_code in (404, 405)


def test_food_safety_is_enforced_by_the_server(world):
    r = post(world["rest"], safety_confirmed=False)
    assert r.status_code == 422 and "confirm the food is safe" in r.json()["detail"]
    for words in ({"food_type": "Half eaten pizza"}, {"description": "leftovers from plates"},
                  {"pickup_notes": "slightly stale"}, {"description": "may have pesticide on it"}):
        r = post(world["rest"], **words)
        assert r.status_code == 422 and "can never be donated" in r.json()["detail"], words
    assert post(world["rest"], food_type="Fresh chapati").status_code == 201


def test_a_photo_that_is_not_food_is_refused(world, monkeypatch):
    from core_service import food_photo
    monkeypatch.setattr(food_photo, "reader", lambda data, ctype: "not_food")
    r = post(world["rest"])
    assert r.status_code == 422 and "doesn't look like food" in r.json()["detail"]
    monkeypatch.setattr(food_photo, "reader", lambda data, ctype: None)  # AI could not check: allowed
    assert post(world["rest"]).status_code == 201
    monkeypatch.setattr(food_photo, "reader", lambda data, ctype: "food")
    assert post(world["rest"]).status_code == 201


@pytest.mark.parametrize("reply,result", [('{"is_food": true}', "food"), ('```json\n{"is_food": false}\n```', "not_food"),
                                          ("no idea", None), ('{"is_food": "maybe"}', None)])
def test_food_photo_answers(reply, result):
    from core_service import food_photo
    assert food_photo.parse_answer(reply) == result


def test_food_photo_check_is_off_without_a_key(monkeypatch):
    from core_service import food_photo
    monkeypatch.delenv("FRS_GROQ_API_KEY", raising=False)
    assert food_photo.check_photo(b"x", "image/png") is None
