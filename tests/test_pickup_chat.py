"""After an NGO accepts: each side sees who the other is (name, phone, trust score) and both can chat."""
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import sessionmaker

from core_service import pickup_chat, privacy
from core_service.models import PickupMessage, utcnow
from tests.test_fulfilment import accepted, act, collect, recipient  # noqa: F401  (accepted is a fixture)
from tests.test_help import titles
from tests.test_listings import post, world  # noqa: F401  (world is a fixture)


def say(client, listing_id, text):
    return client.post(f"/api/listings/{listing_id}/chat", json={"body": text})


def chat(client, listing_id):
    return client.get(f"/api/listings/{listing_id}/chat")


def test_both_sides_see_who_they_deal_with(world, accepted):
    a = world["rest"].get("/api/listings").json()[0]["assignment"]
    assert a["ngo_name"] and a["representative_name"] and a["phone"]
    assert a["trust"] == {"score": 50, "level": "Moderate"}
    r = world["ngo"].get("/api/pickups").json()[0]["restaurant"]
    assert r["name"] and r["contact_name"] and r["phone"] and r["trust"]["score"] == 50


def test_nothing_is_shared_before_accepting(world):
    lid = post(world["rest"]).json()["id"]
    near = world["ngo"].get("/api/feed").json()["listings"][0]
    assert "phone" not in near["restaurant"] and "trust" not in near["restaurant"]
    assert chat(world["ngo"], lid).status_code == 404 and say(world["rest"], lid, "hi").status_code == 404


def test_messages_go_both_ways_and_are_marked_seen(world, accepted):
    ngo, rest = world["ngo"], world["rest"]
    assert say(rest, accepted, "  Use the back gate  ").status_code == 201
    assert ngo.get("/api/pickups").json()[0]["chat_unread"] == 1
    assert rest.get("/api/listings").json()[0]["chat_unread"] == 0
    d = chat(ngo, accepted).json()
    assert d["open"] and [(m["body"], m["mine"]) for m in d["messages"]] == [("Use the back gate", False)]
    assert ngo.get("/api/pickups").json()[0]["chat_unread"] == 0
    say(ngo, accepted, "Reaching in 10 min")
    got = chat(rest, accepted).json()["messages"]
    assert [(m["body"], m["mine"], m["seen"]) for m in got] == [
        ("Use the back gate", True, True), ("Reaching in 10 min", False, True)]


def test_one_bell_entry_per_unread_chat(world, accepted):
    ngo, rest = world["ngo"], world["rest"]
    count = lambda: sum(t.startswith("New message from") for t in titles(ngo))  # noqa: E731
    say(rest, accepted, "one"), say(rest, accepted, "two")
    assert count() == 1
    chat(ngo, accepted)
    say(rest, accepted, "three")
    assert count() == 2


def test_strangers_and_the_host_cannot_read_or_write(world, accepted):
    say(world["rest"], accepted, "secret")
    other = world["make_ngo"]("other@example.org")
    assert chat(other, accepted).status_code == 404 and say(other, accepted, "hello").status_code == 404
    assert chat(world["host"], accepted).status_code in (403, 404, 405)


def test_next_ngo_does_not_see_the_old_chat(world, accepted):
    say(world["rest"], accepted, "for the first NGO only")
    assert act(world["ngo"], accepted, "release", reason="Vehicle broke down").status_code == 200
    assert chat(world["ngo"], accepted).status_code == 404
    other = world["make_ngo"]("other@example.org")
    assert other.post(f"/api/listings/{accepted}/accept").status_code == 200
    assert chat(other, accepted).json()["messages"] == [] and chat(world["rest"], accepted).json()["messages"] == []


def test_chat_and_contact_details_close_after_delivery(world, accepted):
    ngo, rest = world["ngo"], world["rest"]
    say(ngo, accepted, "On my way")
    assert collect(ngo, accepted).status_code == 200
    assert say(rest, accepted, "Thank you").status_code == 201        # still in progress
    act(ngo, accepted, "deliver", recipient_id=recipient(ngo), received_by="Sister Mary")
    d = chat(rest, accepted).json()
    assert not d["open"] and len(d["messages"]) == 2 and d["other"]["phone"] is None and d["other"]["trust"] is None
    assert say(rest, accepted, "hello?").status_code == 409
    assert "trust" not in rest.get("/api/listings").json()[0]["assignment"]


def test_empty_long_and_too_many_messages_are_refused(world, accepted):
    ngo = world["ngo"]
    assert say(ngo, accepted, "   ").status_code == 422 and say(ngo, accepted, "x" * 501).status_code == 422
    for i in range(pickup_chat.MAX_PER_MINUTE):
        assert say(ngo, accepted, f"m{i}").status_code == 201
    assert say(ngo, accepted, "one more").status_code == 429


def test_old_messages_are_deleted_and_own_messages_are_exported(world, accepted, core_app):
    say(world["ngo"], accepted, "mine"), say(world["rest"], accepted, "theirs")
    ngo_id = world["ngo"].get("/api/me").json()["id"]
    exported = world["host"].get(f"/api/privacy/accounts/{ngo_id}/export").json()["pickup_messages_sent"]
    assert [m["body"] for m in exported] == ["mine"]
    with sessionmaker(core_app.state.engine)() as db:
        db.execute(update(PickupMessage).values(created_at=utcnow() - timedelta(days=31)))
        assert privacy.purge(db)["pickup_messages"] == 2
        assert db.scalar(select(func.count()).select_from(PickupMessage)) == 0
