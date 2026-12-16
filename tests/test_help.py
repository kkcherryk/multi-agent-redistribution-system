"""Help button: NGOs and restaurants report a problem with an order; the host (support team) answers."""
from tests.test_fulfilment import accepted, act, collect  # noqa: F401  (accepted is a fixture)
from tests.test_listings import post, world  # noqa: F401  (world is a fixture)


def titles(client):
    return [n["title"] for n in client.get("/api/notifications").json()["items"]]


def ask(client, **body):
    return client.post("/api/help", json=body)


def test_options_and_orders_are_listed(world, accepted):
    ngo = world["ngo"].get("/api/help").json()
    assert {"vehicle_breakdown", "traffic", "other"} <= {i["code"] for i in ngo["issues"]}
    assert [o["listing_id"] for o in ngo["orders"]] == [accepted] and ngo["orders"][0]["other_party"]
    rest = world["rest"].get("/api/help").json()
    assert "ngo_not_arrived" in {i["code"] for i in rest["issues"]}
    assert {r["code"] for r in rest["requests"]} == {"need_help", "cancel"}
    assert rest["orders"][0]["listing_id"] == accepted


def test_running_late_tells_restaurant_and_keeps_pickup(world, accepted):
    r = ask(world["ngo"], listing_id=accepted, issue="traffic", request="late", delay_minutes=30)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "open" and r.json()["delay_minutes"] == 30
    assert any("running about 30 min late" in t for t in titles(world["rest"]))
    assert "Help request: Stuck in traffic or running late" in titles(world["host"])
    assert world["rest"].get("/api/listings").json()[0]["status"] == "assigned"  # still with the same NGO


def test_late_needs_a_delay(world, accepted):
    r = ask(world["ngo"], listing_id=accepted, issue="traffic", request="late")
    assert r.status_code == 422 and "how late" in r.json()["detail"]


def test_cant_come_gives_pickup_back_and_reoffers(world, accepted):
    other = world["make_ngo"]("other@example.org")
    r = ask(world["ngo"], listing_id=accepted, issue="vehicle_breakdown", request="cant_come", details="Flat tyre")
    assert r.status_code == 201, r.text
    assert world["rest"].get("/api/listings").json()[0]["status"] == "active"
    assert "The NGO gave back your pickup" in titles(world["rest"])
    assert any(t.startswith("New food nearby") for t in titles(other))
    assert other.post(f"/api/listings/{accepted}/accept").status_code == 200  # someone else takes it


def test_other_needs_a_reason(world, accepted):
    r = ask(world["ngo"], listing_id=accepted, issue="other", request="need_help")
    assert r.status_code == 422 and "Other" in r.json()["detail"]
    assert ask(world["ngo"], listing_id=accepted, issue="other", request="need_help",
               details="Gate is locked").status_code == 201


def test_cannot_ask_about_someone_elses_order(world, accepted):
    stranger = world["make_ngo"]("stranger@example.org")
    r = ask(stranger, listing_id=accepted, issue="traffic", request="late", delay_minutes=15)
    assert r.status_code == 404


def test_cant_come_after_collection_is_refused(world, accepted):
    collect(world["ngo"], accepted)
    r = ask(world["ngo"], listing_id=accepted, issue="vehicle_breakdown", request="cant_come")
    assert r.status_code == 409


def test_restaurant_complaint_reaches_ngo_and_host(world, accepted):
    r = ask(world["rest"], listing_id=accepted, issue="ngo_not_arrived", request="need_help")
    assert r.status_code == 201, r.text
    assert "The restaurant needs help with your pickup" in titles(world["ngo"])
    assert "Help request: NGO hasn't arrived" in titles(world["host"])


def test_host_finds_another_ngo_without_trust_penalty(world, accepted):
    other = world["make_ngo"]("other@example.org")
    tid = ask(world["rest"], listing_id=accepted, issue="ngo_not_arrived", request="need_help").json()["id"]
    host = world["host"]
    tickets = host.get("/api/help").json()
    assert tickets["open"] == 1 and tickets["tickets"][0]["raised_by"]["name"]
    r = host.post(f"/api/help/{tid}/resolve", json={"action": "find_ngo", "note": "Sorry for the wait"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "resolved" and r.json()["resolution"] == "find_ngo"
    assert world["rest"].get("/api/listings").json()[0]["status"] == "active"
    assert "We're finding another NGO for your food" in titles(world["rest"])
    assert "The support team took back a pickup" in titles(world["ngo"])
    assert other.post(f"/api/listings/{accepted}/accept").status_code == 200
    events = [e["type"] for e in host.get("/api/events").json()]
    assert "pickup.reassigned" in events and "pickup.released" not in events  # not counted as a give-back
    again = host.post(f"/api/help/{tid}/resolve", json={"action": "resolved"})
    assert again.status_code == 409


def test_host_cancels_order_on_request(world, accepted):
    tid = ask(world["rest"], listing_id=accepted, issue="food_unavailable", request="cancel").json()["id"]
    r = world["host"].post(f"/api/help/{tid}/resolve", json={"action": "cancel"})
    assert r.status_code == 200, r.text
    assert world["rest"].get("/api/listings").json()[0]["status"] == "cancelled"
    assert "Your order was cancelled by the support team" in titles(world["rest"])
    assert world["ngo"].get("/api/help").json()["orders"] == []


def test_host_note_answers_the_ngo(world, accepted):
    tid = ask(world["ngo"], listing_id=accepted, issue="cant_find_place", request="need_help").json()["id"]
    r = world["host"].post(f"/api/help/{tid}/resolve", json={"action": "resolved", "note": "Call the cafe"})
    assert r.status_code == 200
    assert "Your help request was answered" in titles(world["ngo"])
    mine = world["ngo"].get("/api/help").json()["tickets"][0]
    assert mine["status"] == "resolved" and mine["host_note"] == "Call the cafe"


def test_too_many_open_requests(world, accepted):
    for _ in range(5):
        assert ask(world["ngo"], issue="other", request="need_help", details="general question").status_code == 201
    r = ask(world["ngo"], issue="other", request="need_help", details="one more")
    assert r.status_code == 429


def test_only_host_sees_all_tickets(world):
    assert world["rest"].get("/api/help").status_code == 200
    assert world["ngo"].post("/api/help/x/resolve", json={"action": "resolved"}).status_code in (404, 405)
