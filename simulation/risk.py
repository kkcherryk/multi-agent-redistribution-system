"""Missed-pickup prediction: trained in the simulator, because the live system has far too few donations yet.

    python -m simulation.risk          trains, tests on unseen cities and writes simulation/risk_model.json

Label:  the food was never collected in time while the backup agent's help (wider alerts, backup collectors) was OFF.
Model:  logistic regression on risk_features.py, fitted by Newton's method. Small and explainable on purpose.
Warning: given at 50%, that is, when the food is more likely to be missed than collected.
Cities: the pretend cities used for testing are never used for training.
Tried and rejected: widening the alert to 10 km at once for such food (EarlyWarning). On unseen cities it did not save
more food, so the app does not do it; a warning only tells the host and the best-placed NGOs (agents/risk.py).
The numbers in the model file describe pretend cities. They do not prove how well it works for real donations; the
host page compares its predictions with what really happened as real donations come in.
"""
from __future__ import annotations

import json
import math
import random
import statistics
from datetime import datetime, timezone
from pathlib import Path

from core_service.agents.risk_features import NAMES, features, probability
from core_service.agents.routing import road_km, travel_minutes
from core_service.listings import DEFAULT_RADIUS_KM, EXTENDED_RADIUS_KM
from core_service.trust import beta_score

from .engine import Simulation
from .scenario import ScenarioConfig, generate
from .strategies import AgentsStrategy

MODEL_FILE = Path(__file__).resolve().parent / "risk_model.json"
TRAIN, TEST = 20_000, 50_000   # first city number of each set; never overlapping
EARLY_MINUTES = 2      # the first alert gets this long before an early warning acts
LEVEL = 0.5


def city(seed: int) -> ScenarioConfig:
    """Cities of different kinds, from a handful of NGOs to many, so the model is not tuned to one of them."""
    r = random.Random(f"risk-city:{seed}")
    return ScenarioConfig(seed=seed, runs=1, days=2, restaurants=r.randint(10, 50), ngos=r.randint(4, 25),
                          posts_per_day=r.randint(15, 100), availability=r.uniform(0.25, 0.7),
                          accept_prob=r.uniform(0.55, 0.9), flaky_share=r.uniform(0.1, 0.4),
                          city_radius_km=r.uniform(5, 10), min_shelf_hours=1.0)


def sim_features(sim: Simulation, post) -> list[float]:
    here = post.restaurant.pos
    near, farther = [], 0
    for a in sim.agents.values():
        if a.busy_until > sim.now or not a.ngo.available(sim.now):
            continue
        km = road_km(a.ngo.base, here)
        if km / 1.35 <= DEFAULT_RADIUS_KM:
            near.append((travel_minutes(km), beta_score(a.successes, a.failures)))
        elif km / 1.35 <= EXTENDED_RADIUS_KM:
            farther += 1
    others = sum(1 for p in sim.posts.values() if p.post.id != post.id and p.status in ("open", "offered")
                 and p.post.posted_at <= sim.now < p.post.expires_at
                 and road_km(p.post.restaurant.pos, here) / 1.35 <= DEFAULT_RADIUS_KM)
    return features(etas=[e for e, _ in near], trusts=[t for _, t in near], farther=farther,
                    minutes_left=post.expires_at - sim.now, other_open=others, hour=(sim.now % 1440) / 60)


class Watching(AgentsStrategy):
    """The app's own ranking without the backup agent; notes what the model would see when food is posted."""

    escalation = False

    def __init__(self) -> None:
        super().__init__()
        self.seen: dict[str, list[float]] = {}

    def order(self, sim, post, candidates):
        if post.id not in self.seen:
            self.seen[post.id] = sim_features(sim, post)
        return super().order(sim, post, candidates)


class EarlyWarning(AgentsStrategy):
    """Our agents, but food the model expects to be missed gets the wider alert at once instead of after 20 minutes."""

    def __init__(self, model: dict, level: float) -> None:
        super().__init__()
        self.name, self.label, self.model, self.level = "early_warning", "Our agents + early warning", model, level

    def expects_miss(self, sim, post) -> bool:
        return sim.now - post.posted_at >= EARLY_MINUTES and \
            probability(self.model, sim_features(sim, post)) >= self.level


def samples(first: int, cities: int) -> list[tuple[list[float], int]]:
    out = []
    for seed in range(first, first + cities):
        watch = Watching()
        sim = Simulation(generate(city(seed)), watch).run()
        out += [(x, int(sim.posts[pid].status == "wasted")) for pid, x in watch.seen.items()]
    return out


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [v] for row, v in zip(a, b)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(m[r][i]))
        m[i], m[p] = m[p], m[i]
        for r in range(i + 1, n):
            f = m[r][i] / m[i][i]
            for c in range(i, n + 1):
                m[r][c] -= f * m[i][c]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (m[i][n] - sum(m[i][c] * x[c] for c in range(i + 1, n))) / m[i][i]
    return x


def fit(data: list[tuple[list[float], int]], ridge: float = 1.0, rounds: int = 12) -> dict:
    k = len(NAMES)
    mean = [statistics.fmean(x[j] for x, _ in data) for j in range(k)]
    sd = [statistics.pstdev([x[j] for x, _ in data]) or 1.0 for j in range(k)]
    rows = [([1.0] + [(x[j] - mean[j]) / sd[j] for j in range(k)], y) for x, y in data]
    w = [0.0] * (k + 1)
    for _ in range(rounds):
        grad = [0.0] + [-ridge * v for v in w[1:]]
        hess = [[(ridge if i == j and i else 1e-9 if i == j else 0.0) for j in range(k + 1)] for i in range(k + 1)]
        for x, y in rows:
            p = 1 / (1 + math.exp(-max(-30.0, min(30.0, sum(a * b for a, b in zip(w, x))))))
            v = p * (1 - p)
            for i in range(k + 1):
                grad[i] += (y - p) * x[i]
                vi = v * x[i]
                for j in range(i, k + 1):
                    hess[i][j] += vi * x[j]
        for i in range(k + 1):
            for j in range(i):
                hess[i][j] = hess[j][i]
        step = _solve(hess, grad)
        w = [a + b for a, b in zip(w, step)]
        if max(map(abs, step)) < 1e-6:
            break
    return {"features": NAMES, "intercept": round(w[0], 5), "weights": [round(v, 5) for v in w[1:]],
            "mean": [round(v, 5) for v in mean], "sd": [round(v, 5) for v in sd]}


def auc(scored: list[tuple[float, int]]) -> float:
    """Chance that missed food gets a higher score than collected food (0.5 = guessing)."""
    ordered = sorted(scored)
    pos = sum(y for _, y in ordered)
    neg = len(ordered) - pos
    rank_sum, i = 0.0, 0
    while i < len(ordered):
        j = i
        while j < len(ordered) and ordered[j][0] == ordered[i][0]:
            j += 1
        rank_sum += (i + j + 1) / 2 * sum(y for _, y in ordered[i:j])
        i = j
    return (rank_sum - pos * (pos + 1) / 2) / (pos * neg)


def measure(model: dict, data: list[tuple[list[float], int]], level: float) -> dict:
    scored = [(probability(model, x), y) for x, y in data]
    base = statistics.fmean(y for _, y in data)
    warned = [y for p, y in scored if p >= level]
    missed = sum(y for _, y in data)
    simple = [y for x, y in data if x[0] or x[5]]   # rule of thumb: nobody free nearby, or under 90 minutes left
    table = []
    for lo in (0.0, 0.2, 0.4, 0.6, 0.8):
        part = [(p, y) for p, y in scored if lo <= p < lo + 0.2 or (lo == 0.8 and p == 1.0)]
        if part:
            table.append({"predicted_pct": round(100 * statistics.fmean(p for p, _ in part), 1),
                          "really_missed_pct": round(100 * statistics.fmean(y for _, y in part), 1), "food": len(part)})
    return {"food": len(data), "missed_pct": round(100 * base, 1), "auc": round(auc(scored), 3),
            "auc_simple_rule": round(auc([(float(bool(x[0] or x[5])), y) for x, y in data]), 3),
            "brier": round(statistics.fmean((p - y) ** 2 for p, y in scored), 4),
            "brier_no_model": round(base * (1 - base), 4),
            "warned_pct": round(100 * len(warned) / len(data), 1),
            "missed_food_caught_pct": round(100 * sum(warned) / missed, 1),
            "warnings_right_pct": round(100 * sum(warned) / len(warned), 1) if warned else None,
            "simple_rule_caught_pct": round(100 * sum(simple) / missed, 1),
            "simple_rule_right_pct": round(100 * sum(simple) / len(simple), 1) if simple else None,
            "calibration": table}


def outcome(seed: int, strategy) -> dict:
    sim = Simulation(generate(city(seed)), strategy).run()
    saved = [p for p in sim.posts.values() if p.status == "saved"]
    portions = sum(p.post.quantity for p in saved)
    return {"food_saved_pct": 100 * portions / sum(p.post.quantity for p in sim.posts.values()),
            "minutes_to_pickup": statistics.fmean(p.picked_up_at - p.post.posted_at for p in saved) if saved else 0.0,
            "km_per_100_portions": 100 * sim.km / portions if portions else 0.0}


def paired(first: int, cities: int, make, base) -> dict:
    """Same cities, with and without; mean change with a 95% interval."""
    a = [outcome(s, base()) for s in range(first, first + cities)]
    b = [outcome(s, make()) for s in range(first, first + cities)]
    out = {}
    for k in a[0]:
        d = [y[k] - x[k] for x, y in zip(a, b)]
        half = 1.96 * statistics.stdev(d) / math.sqrt(len(d))
        out[k] = {"without": round(statistics.fmean(x[k] for x in a), 2), "with": round(statistics.fmean(y[k] for y in b), 2),
                  "change": round(statistics.fmean(d), 2), "low": round(statistics.fmean(d) - half, 2),
                  "high": round(statistics.fmean(d) + half, 2)}
    return out


def train(cities: int = 150, test_cities: int = 100) -> dict:
    model = fit(samples(TRAIN, cities))
    test = samples(TEST, test_cities)
    return {"version": 1, "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "trained_on": "simulated cities", "train_cities": cities, "test_cities": test_cities, "level": LEVEL,
            **model, "test": measure(model, test, LEVEL),
            "widening_at_once": paired(TEST, test_cities, lambda: EarlyWarning(model, LEVEL), AgentsStrategy)}


def load(path: Path = MODEL_FILE) -> dict | None:
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
        ok = m["features"] == NAMES and all(len(m[k]) == len(NAMES) and all(math.isfinite(v) for v in m[k])
                                            for k in ("weights", "mean", "sd")) \
            and all(m["sd"]) and math.isfinite(m["intercept"]) and 0 < m["level"] < 1
        return m if ok else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


if __name__ == "__main__":
    result = train()
    MODEL_FILE.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("level", "weights", "test", "widening_at_once")}, indent=1))
