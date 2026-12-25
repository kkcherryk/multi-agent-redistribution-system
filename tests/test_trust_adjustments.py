"""End-to-end trust behaviour through the same role-scoped portal clients."""
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from core_service.models import FoodListing, TrustOutcome
from core_service.trust_rules import late_code, level, step
from tests.test_fulfilment import accepted, act, collect, photos, recipient
from tests.test_help import ask
from tests.test_listings import now, world
from tests.test_trust import finish


def own(client):
    response = client.get("/api/me/trust")
    assert response.status_code == 200, response.text
    return response.json()


def case(world, lid, role):
    rows = world["host"].get("/api/trust").json()[role]
    return next(item for row in rows for item in row["cases"] if item["listing_id"] == lid)


def decide(client, item, code):
    return client.post(f"/api/trust/reviews/{item['id']}", json={
        "revision": item["revision"], "decision": code, "explanation": "Verified inspection and handover"})


@pytest.mark.parametrize("start,expected,name", [
    (0, 5, "Critical"), (19.9, 24.9, "Critical"), (20, 24, "Low"), (39, 43, "Low"),
    (40, 43, "Moderate"), (59, 62, "Moderate"), (60, 62, "Reliable"), (74, 76, "Reliable"),
    (75, 76, "Good"), (89, 90, "Good"), (90, 90.5, "Excellent"), (95.5, 96, "Excellent"),
    (99.9, 100, "Excellent"), (100, 100, "Excellent")])
def test_tiers(start, expected, name):
    assert level(start) == name
    for role in ("restaurant", "ngo"):
        assert step(start, 0, role, "success") == (expected, 1, 0)


def test_streaks_and_recovery():
    score, streak = 25, 0
    for expected in [29, 33, 37, 41, 46]:
        score, streak, _ = step(score, streak, "ngo", "success")
        assert score == expected
    for i in range(6, 22):
        score, streak, bonus = step(score, streak, "ngo", "success")
        assert bonus == {10: 3, 20: 5}.get(i, 0)
    assert step(score, streak, "ngo", "pending") == (score, streak, 0)
    assert step(9, streak, "ngo", "no_show") == (0, 0, 0)


def test_confirmed_costs_and_time_boundaries():
    assert [late_code(m) for m in (4.99, 5, 9.99, 10, 20, 20.01)] == [
        None, "late_5", "late_5", "late_10", "late_10", "late_over_20"]
    for role, penalties in {
        "restaurant": dict(spoiled=15, contaminated=20, expired_food=15, short_quantity=5,
                           misleading_listing=8, wrong_diet=10, unavailable=8, restaurant_cancelled=5,
                           closed=8, preparation_delay=3, fraud=25),
        "ngo": dict(late_5=2, late_10=5, late_over_20=8, no_show=10, pickup_cancelled=5,
                    negligent_expiry=12, mishandling=15, false_complaint=15, false_delivery=20)
    }.items():
        for code, points in penalties.items():
            assert step(50, 4, role, code) == (50 - points, 0, 0)


def test_rejection_review_and_correction(world):
    ngo, rest, host = world["ngo"], world["rest"], world["host"]
    lid = finish(ngo, rest, "reject")
    assert own(rest)["score"] == own(ngo)["score"] == 50
    row = case(world, lid, "restaurants")
    assert row["decision"] == "pending" and "smelled sour" in row["evidence"]
    assert decide(ngo, row, "spoiled").status_code in (404, 405)
    assert decide(host, row, "no_show").status_code == 422
    assert decide(host, row, "spoiled").json()["score"] == 35
    assert decide(host, row, "spoiled").status_code == 409
    assert own(ngo)["history"] == []
    finish(ngo, rest, food_type="Rice")
    assert own(rest)["score"] == 39
    revised = decide(host, case(world, lid, "restaurants"), "neutral").json()
    assert revised["score"] == 53 and revised["streak"] == 1
    assert [h["delta"] for h in own(rest)["history"]] == [14, 4, -15]


def test_disposal_preserves_restaurant_reward(world):
    lid = finish(world["ngo"], world["rest"], "dispose")
    assert own(world["ngo"])["score"] == 50
    assert own(world["rest"])["score"] == 53
    row = case(world, lid, "ngos")
    assert decide(world["host"], row, "mishandling").json()["score"] == 35
    assert own(world["rest"])["streak"] == 1


def test_delay_and_excused_expiry(world, accepted, core_app):
    ngo = world["ngo"]
    assert ask(ngo, listing_id=accepted, issue="traffic", request="late", delay_minutes=15).is_success
    with Session(core_app.state.engine) as db:
        db.get(FoodListing, accepted).expires_at = now() - timedelta(minutes=1)
        db.commit()
    row = case(world, accepted, "ngos")
    assert row["decision"] == "pending"
    assert not any(code.startswith("late_") for code in row["choices"])
    assert decide(world["host"], row, "neutral").json()["score"] == 50
    assert own(world["rest"])["score"] == 50


def test_delay_requires_confirmation(world, accepted, core_app):
    ngo = world["ngo"]
    with Session(core_app.state.engine) as db:
        row = db.scalar(select(TrustOutcome).where(TrustOutcome.role == "ngo"))
        row.deadline = now() - timedelta(minutes=12)
        db.commit()
    assert collect(ngo, accepted).is_success
    assert act(ngo, accepted, "deliver", recipient_id=recipient(ngo), received_by="Mary").is_success
    row = case(world, accepted, "ngos")
    assert own(ngo)["score"] == 50
    assert decide(world["host"], row, "late_5").status_code == 422
    assert decide(world["host"], row, "late_10").json()["score"] == 45
    assert decide(world["host"], case(world, accepted, "restaurants"), "success").json()["score"] == 53


def test_final_distribution_only_and_duplicate_batch(world):
    ngo, rest = world["ngo"], world["rest"]
    finish(ngo, rest)
    assert own(ngo)["score"] == 50
    item = ngo.get("/api/storage").json()[0]["id"]
    rid = recipient(ngo)
    for expected in [50, 53]:
        photos(ngo, ngo.get("/api/storage").json()[0]["listing_id"])
        assert ngo.post(f"/api/storage/{item}/distribute", json={
            "recipient_id": rid, "quantity": 20, "received_by": "Mary"}).is_success
        assert own(ngo)["score"] == expected
    lid = finish(ngo, rest, "deliver")
    assert case(world, lid, "restaurants")["decision"] == "pending"
    assert own(rest)["score"] == own(ngo)["score"] == 53
    assert len(own(ngo)["history"]) == 1


def test_legacy_migration_and_restart(tmp_path):
    from core_service.db import make_engine
    from core_service.migrations import migrate, versions
    from core_service.models import Account, Event
    from core_service.trust import ngo_trust
    from core_service.trust_ledger import history, process_event

    url = "sqlite:///" + (tmp_path / "trust.db").as_posix()
    engine = make_engine(url)
    migrate(engine)
    with Session(engine) as db:
        db.execute(versions.delete().where(versions.c.version >= 4))
        db.add(Account(id="old", role="ngo", email="test@ngo.org", password_hash="x", display_name="Old"))
        db.add(Account(id="donor", role="restaurant", email="test@food.org", password_hash="x", display_name="Rest"))
        db.add(Event(type="pickup.released", actor_id="old"))
        db.commit()
    migrate(engine)
    with Session(engine) as db:
        assert ngo_trust(db, "old")["score"] == 33.3
        db.add(FoodListing(id="f", restaurant_id="donor", food_type="Rice", dietary="veg",
                           quantity=1, unit="kg", condition="good", prepared_at=now(),
                           expires_at=now() + timedelta(hours=1), latitude=0, longitude=0))
        ev = Event(type="pickup.released", actor_id="old", subject_id="f",
                   payload=dict(assignment_id="a", accepted_at=now().isoformat(), distance_km=1))
        db.add(ev)
        process_event(db, ev)
        process_event(db, ev)
        db.commit()
    engine.dispose()
    engine = make_engine(url)
    migrate(engine)
    with Session(engine) as db:
        assert ngo_trust(db, "old")["score"] == 28.3
        assert len(history(db, "old")["history"]) == 1
    engine.dispose()



def test_fraud_before_assignment_and_unassigned_expiry(world, core_app):
    from tests.test_listings import post
    rest = world["rest"]
    lid = post(rest).json()["id"]
    with Session(core_app.state.engine) as db:
        db.get(FoodListing, lid).expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert own(rest)["score"] == own(world["ngo"])["score"] == 50
    row = case(world, lid, "restaurants")
    assert row["assignment_id"] is None
    assert decide(world["host"], row, "fraud").json()["score"] == 25
    assert own(world["ngo"])["score"] == 50


def test_gps_protects_arrival_and_unprepared_food(world, accepted, core_app):
    from core_service.models import Assignment, LocationPing
    with Session(core_app.state.engine) as db:
        food = db.get(FoodListing, accepted)
        agent = db.scalar(select(Assignment.agent_id).where(Assignment.listing_id == accepted))
        db.add(LocationPing(listing_id=accepted, agent_id=agent, latitude=food.latitude, longitude=food.longitude))
        food.expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert own(world["ngo"])["score"] == 50
    assert case(world, accepted, "ngos")["decision"] == "pending"
    row = case(world, accepted, "restaurants")
    assert decide(world["host"], row, "preparation_delay").json()["score"] == 47
    assert own(world["ngo"])["score"] == 50


def test_streak_reversal_restores_later_bonus(world):
    rest, ngo = world["rest"], world["ngo"]
    lids = [finish(ngo, rest, food_type=f"Meal {i}") for i in range(5)]
    before = own(rest)
    assert (before["score"], before["streak"]) == (66, 5)
    assert before["history"][0]["delta"] == 4
    item = case(world, lids[1], "restaurants")
    corrected = decide(world["host"], item, "wrong_diet").json()
    assert (corrected["score"], corrected["streak"]) == (52, 3)
    result = decide(world["host"], case(world, lids[1], "restaurants"), "success").json()
    assert (result["score"], result["streak"]) == (66, 5)
    assert own(ngo)["score"] == 50



def test_no_show_reversed_when_restaurant_was_closed(world, accepted, core_app):
    with Session(core_app.state.engine) as db:
        db.get(FoodListing, accepted).expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert own(world["ngo"])["score"] == 40
    row = case(world, accepted, "restaurants")
    assert decide(world["host"], row, "closed").json()["score"] == 42
    assert own(world["ngo"])["score"] == 50
    row = case(world, accepted, "restaurants")
    assert decide(world["host"], row, "neutral").json()["score"] == 50
    assert own(world["ngo"])["score"] == 40

