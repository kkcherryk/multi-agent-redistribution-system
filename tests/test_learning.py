"""Phase 9: learned dispatch - shared features, policy-gradient training, evaluation, app switch with fallback."""
import json

import pytest

from core_service.agents.dispatch_features import HAND_SET_WEIGHTS, NAMES, cost, feature_vector
from simulation.engine import Simulation
from simulation.evaluate import metrics
from simulation.learning import (LearnedStrategy, PracticeStrategy, load_policy, offer_reward, train,
                                 train_and_save, verdict)
from simulation.scenario import ScenarioConfig, generate
from simulation.strategies import AgentsStrategy
from tests.conftest import HOST_EMAIL, HOST_PASSWORD, svc
from tests.test_listings import post, world  # noqa: F401  (world is a fixture)

SMALL = ScenarioConfig(seed=5, restaurants=10, ngos=8, posts_per_day=20, days=2, runs=1)


# ---------------------------------------------------------------- features and policy

def test_hand_set_weights_reproduce_the_phase7_bid():
    x = feature_vector(eta_minutes=6, trust=82, confidence="medium", jobs_today=1, minutes_left=200, quantity=40)
    assert cost(HAND_SET_WEIGHTS, x) == pytest.approx(6 + 1.8 + 2)
    urgent = feature_vector(eta_minutes=6, trust=82, confidence="low", jobs_today=0, minutes_left=30, quantity=40)
    assert urgent[NAMES.index("travel_if_urgent")] == pytest.approx(0.6) and urgent[NAMES.index("low_confidence")] == 1


def test_learned_strategy_with_hand_set_weights_matches_our_agents():
    a = metrics(Simulation(generate(SMALL), AgentsStrategy()).run())
    b = metrics(Simulation(generate(SMALL), LearnedStrategy(HAND_SET_WEIGHTS)).run())
    assert a == b


def test_offer_rewards():
    assert offer_reward({"outcome": "saved", "quantity": 40, "km": 5}) == pytest.approx(4 - 1)
    assert offer_reward({"outcome": "giveback", "quantity": 40, "km": 0}) == -3
    assert offer_reward({"outcome": "late", "quantity": 40, "km": 3}) == -4
    assert offer_reward({"outcome": "declined", "quantity": 40, "km": 0}) is None


def test_practice_strategy_records_decisions():
    import random
    strat = PracticeStrategy(HAND_SET_WEIGHTS, random.Random(1))
    sim = Simulation(generate(SMALL), strat).run()
    assert strat.decisions and set(strat.decisions) <= set(sim.offers)
    feats, probs, chosen = next(iter(strat.decisions.values()))
    assert sum(probs) == pytest.approx(1) and 0 <= chosen < len(feats)


# ---------------------------------------------------------------- training

def test_training_is_deterministic_and_learns_to_value_trust():
    one = train(episodes=60, config=ScenarioConfig(days=2, runs=1))
    two = train(episodes=60, config=ScenarioConfig(days=2, runs=1))
    assert one["weights"] == two["weights"] and len(one["curve"]) == 60
    trust_w = one["weights"][NAMES.index("trust_gap")]
    assert trust_w > HAND_SET_WEIGHTS[NAMES.index("trust_gap")]  # learns that unreliable agents cost food


def test_verdict_rules():
    def m(food, give, km):
        return {"food_saved_pct": {"mean": food}, "giveback_rate_pct": {"mean": give}, "km_per_100_portions": {"mean": km}}
    assert verdict(m(90, 15, 40), m(90, 14, 41))["recommended"] is True
    assert verdict(m(90, 15, 40), m(89, 10, 30))["recommended"] is False   # less food saved
    assert verdict(m(90, 15, 40), m(91, 16, 30))["recommended"] is False   # more give-backs


def test_train_and_save_and_load(tmp_path):
    path = tmp_path / "policy.json"
    pol = train_and_save(episodes=20, eval_config=ScenarioConfig(restaurants=10, ngos=8, posts_per_day=15, days=1, runs=1),
                         path=path)
    assert load_policy(path)["weights"] == pol["weights"]
    assert {"summary", "details", "recommended"} <= set(pol["test"])
    path.write_text("{not json", encoding="utf-8")
    assert load_policy(path) is None
    path.write_text(json.dumps({**pol, "weights": [1, 2]}), encoding="utf-8")
    assert load_policy(path) is None                              # wrong shape: ignored, app falls back
    assert load_policy(tmp_path / "missing.json") is None


# ---------------------------------------------------------------- the real app: host switch and fallback

def write_policy(core_app, tmp_path, weights):
    from core_service.agents.logistics import LogisticsAgent
    path = core_app.state.runtime.get("logistics").policy_path
    path.write_text(json.dumps({"features": NAMES, "weights": weights}), encoding="utf-8")
    return path


def test_switch_requires_trained_policy_and_host(world, core):
    host = world["host"]
    s = host.get("/api/learned-dispatch").json()
    assert s == {"enabled": False, "switched_on": False, "trained": False, "policy": None}
    assert host.put("/api/learned-dispatch", json={"enabled": True}).status_code == 409
    assert core.get("/internal/learned-dispatch", headers=svc("ngo")).status_code == 403
    assert core.put("/internal/learned-dispatch", json={"enabled": False}, headers=svc("restaurant")).status_code == 403


def test_learned_weights_used_only_when_switched_on(core_app, world, tmp_path):
    far = world["make_ngo"]("far@example.org", location={"latitude": 12.9600, "longitude": 77.6200})
    near = world["ngo"]
    # A deliberately odd policy (prefers the farther agent) so the switch is easy to see.
    path = write_policy(core_app, tmp_path, [-10.0, 0, 0, 0, 0, 0, 0])
    post(world["rest"])
    assert near.get("/api/feed").json()["listings"][0]["recommended"]["rank"] == 1   # off: normal rule
    on = world["host"].put("/api/learned-dispatch", json={"enabled": True}).json()
    assert on["enabled"] and on["trained"]
    post(world["rest"], food_type="Dal")
    dal = [x for x in far.get("/api/feed").json()["listings"] if x["food_type"] == "Dal"][0]["recommended"]
    assert dal["rank"] == 1 and dal["reason"].startswith("learned dispatch")
    # Fallback: if the policy file disappears, ranking silently returns to the normal rule.
    path.unlink()
    post(world["rest"], food_type="Idli")
    idli = [x for x in near.get("/api/feed").json()["listings"] if x["food_type"] == "Idli"][0]["recommended"]
    assert idli["rank"] == 1 and not idli["reason"].startswith("learned")
    assert world["host"].get("/api/learned-dispatch").json()["enabled"] is False


def test_simulation_tab_includes_learned_strategy_once_trained(core_app, world, tmp_path):
    small = {"restaurants": 8, "ngos": 5, "posts_per_day": 10, "days": 1, "runs": 1}
    assert "learned" not in world["host"].post("/api/simulation/run", json=small).json()["summary"]
    write_policy(core_app, tmp_path, HAND_SET_WEIGHTS)
    assert "learned" in world["host"].post("/api/simulation/run", json=small).json()["summary"]


def test_simulation_runs_on_the_real_data(world):
    post(world["rest"], food_type="Dal")
    r = world["host"].post("/api/simulation/run-real")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["config"]["restaurants"] == 1 and body["config"]["ngos"] == 1
    assert "ngo_points" not in body["config"] and "restaurant_points" not in body["config"]  # locations stay private
    assert any("real locations" in note for note in body["source"])
    assert any("1 food post" in note for note in body["source"])
    assert body["summary"]["agents"]["metrics"]["food_saved_pct"]["mean"] is not None


def test_simulation_on_real_data_needs_verified_accounts(portals):
    host = portals["admin"]
    assert host.post("/api/login", json={"email": HOST_EMAIL, "password": HOST_PASSWORD}).status_code == 200
    r = host.post("/api/simulation/run-real")
    assert r.status_code == 422 and "verified restaurant" in r.json()["detail"]


def test_real_positions_are_used_exactly():
    cfg = ScenarioConfig(restaurants=1, ngos=2, posts_per_day=2, days=1, runs=1, restaurant_points=[[12.9, 77.6]],
                         ngo_points=[[12.95, 77.55], [13.0, 77.7]], ngo_giveback=[0.0, 0.5], ngo_backup=[True, False])
    sc = generate(cfg)
    assert sc.restaurants[0].pos == (12.9, 77.6)
    assert [n.base for n in sc.ngos] == [(12.95, 77.55), (13.0, 77.7)]
    assert [(n.giveback_prob, n.backup_volunteer) for n in sc.ngos] == [(0.0, True), (0.5, False)]
    with pytest.raises(ValueError):
        ScenarioConfig(restaurants=2, restaurant_points=[[1, 2]]).validate()


# ---- reward rules for breakdowns, backup rescues and wasted food
def test_new_reward_rules():
    from simulation.learning import BACKUP_BONUS, BREAKDOWN_PENALTY, offer_reward
    base = {"quantity": 30, "km": 5.0}
    assert offer_reward({**base, "outcome": "saved"}) == 3.0 - 1.0
    assert offer_reward({**base, "outcome": "saved", "backup_rescue": True}) == 2.0 + BACKUP_BONUS
    assert offer_reward({**base, "outcome": "breakdown"}) == -BREAKDOWN_PENALTY
    assert offer_reward({**base, "outcome": "declined"}) is None
    wasted = offer_reward({**base, "outcome": "declined", "wasted": True})
    assert wasted < offer_reward({**base, "outcome": "late"}) < 0  # wasted food is the worst outcome


def test_breakdowns_are_simulated_and_off_by_default():
    from dataclasses import replace

    from simulation.engine import Simulation
    from simulation.evaluate import metrics
    from simulation.scenario import ScenarioConfig, generate
    from simulation.strategies import AgentsStrategy

    cfg = ScenarioConfig(seed=7, days=2)
    off = Simulation(generate(cfg), AgentsStrategy()).run()
    assert not any(o["outcome"] == "breakdown" for o in off.offers.values())
    on = Simulation(generate(replace(cfg, breakdown_prob=0.3)), AgentsStrategy()).run()
    assert sum(p.breakdowns for p in on.posts.values()) > 0
    assert metrics(on)["food_saved_pct"] <= metrics(off)["food_saved_pct"]
    assert any(o.get("backup_rescue") for o in on.offers.values() if o["outcome"] == "saved")


def test_training_runs_with_breakdowns():
    from simulation.learning import train
    from simulation.scenario import ScenarioConfig
    r = train(episodes=3, config=ScenarioConfig(days=1, runs=1, breakdown_prob=0.2))
    assert len(r["weights"]) == 7 and len(r["curve"]) == 3
