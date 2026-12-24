"""Missed-pickup prediction: the model file, its inputs, and the early-warning agent."""
import random
from datetime import timedelta

from core_service.agents import risk_features
from core_service.models import FoodListing, utcnow
from simulation import risk
from simulation.engine import Simulation
from simulation.scenario import generate
from tests.conftest import svc
from tests.test_listings import post, world  # noqa: F401


def x(**change):
    base = dict(etas=[8.0, 12.0], trusts=[70.0, 60.0], farther=2, minutes_left=300, other_open=0, hour=13)
    return risk_features.features(**{**base, **change})


def test_the_saved_model_is_usable_and_makes_sense():
    m = risk.load()
    assert m is not None and m["trained_on"] == "simulated cities"
    p = lambda f: risk_features.probability(m, f)  # noqa: E731
    normal = p(x())
    assert p(x(etas=[], trusts=[])) > normal > 0
    assert p(x(etas=[5.0] * 6, trusts=[70.0] * 6)) < normal < p(x(minutes_left=45))
    assert m["test"]["auc"] > m["test"]["auc_simple_rule"] > 0.5
    assert "no free NGO within 5 km" in risk_features.reasons(m, x(etas=[], trusts=[]))


def test_a_damaged_model_file_is_ignored(tmp_path):
    bad = tmp_path / "m.json"
    for text in ("", "{}", '{"features": []}'):
        bad.write_text(text)
        assert risk.load(bad) is None
    assert risk.load(tmp_path / "missing.json") is None


def test_fitting_finds_a_known_pattern():
    rng, data = random.Random(1), []
    for _ in range(3000):
        f = x(etas=[rng.uniform(3, 30)] if rng.random() < 0.6 else [], trusts=[60.0], minutes_left=rng.uniform(30, 400))
        data.append((f, int(rng.random() < (0.8 if f[0] else 0.1))))
    m = risk.fit(data)
    got = [risk_features.probability(m, f) for f, _ in data]
    assert abs(sum(g for g, (f, _) in zip(got, data) if f[0]) / sum(1 for f, _ in data if f[0]) - 0.8) < 0.05


def test_the_simulator_never_warns_without_the_strategy():
    cfg = risk.city(1)
    plain = Simulation(generate(cfg), risk.AgentsStrategy()).run()
    never = Simulation(generate(cfg), risk.EarlyWarning(risk.load(), 1.1)).run()
    assert {k: v.status for k, v in plain.posts.items()} == {k: v.status for k, v in never.posts.items()}


def older(core_app, listing_id, minutes=3):
    with core_app.state.SessionLocal() as db:
        listing = db.get(FoodListing, listing_id)
        listing.created_at = utcnow() - timedelta(minutes=minutes)
        db.commit()


def test_nobody_free_warns_host_and_asks_an_off_duty_ngo_once(world, core_app, core):
    ngo, host = world["ngo"], world["host"]
    ngo.put("/api/availability", json={"available": False})
    agent = core_app.state.runtime.get("early-warning")
    agent.model = {**agent.model, "level": 0.02}  # the risk depends on the time of day the test runs
    lid = post(world["rest"]).json()["id"]
    run = lambda: core.post("/internal/agent-system/run", headers=svc("admin"))  # noqa: E731
    kinds = lambda c: [n["kind"] for n in c.get("/api/notifications").json()["items"]]  # noqa: E731
    run()
    assert "risk_warning" not in kinds(host)  # the first alert gets two minutes
    older(core_app, lid)
    run()
    run()
    assert kinds(host).count("risk_warning") == 1 and kinds(ngo).count("food_urgent") == 1
    d = host.get("/api/risk").json()
    assert d["waiting"][0]["warning"] and d["real"]["finished"] == 0
    # accepting still follows the normal rules
    assert ngo.post(f"/api/listings/{lid}/accept").status_code == 409


def test_an_ngo_that_went_off_duty_is_asked_to_come_back_not_to_accept(world, core_app, core):
    agent = core_app.state.runtime.get("early-warning")
    agent.model = {**agent.model, "level": 0.0}
    titles = lambda: [n["title"] for n in world["ngo"].get("/api/notifications").json()["items"]  # noqa: E731
                      if n["kind"] == "food_urgent"]
    first = post(world["rest"]).json()["id"]
    older(core_app, first)
    core.post("/internal/agent-system/run", headers=svc("admin"))
    assert titles() == ["This food may be missed - can you take it?"]  # still free: a normal personal alert
    second = post(world["rest"], food_type="Curd rice").json()["id"]
    world["ngo"].put("/api/availability", json={"available": False})
    older(core_app, second)
    core.post("/internal/agent-system/run", headers=svc("admin"))
    assert sorted(titles())[0] == "Food nearby and no NGO is free - can you help?" and len(titles()) == 2


def test_real_results_are_counted(world, core_app):
    lid = post(world["rest"]).json()["id"]
    with core_app.state.SessionLocal() as db:
        db.get(FoodListing, lid).status = "expired"
        db.commit()
    real = world["host"].get("/api/risk").json()["real"]
    assert real["finished"] == real["missed"] == 1


def test_only_the_host_sees_predictions(core):
    for portal in ("ngo", "restaurant"):
        assert core.get("/internal/risk", headers=svc(portal)).status_code == 403
