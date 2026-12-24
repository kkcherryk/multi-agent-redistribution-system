"""What the missed-pickup model looks at - shared by the live app and the simulator, like dispatch_features.py.

The model answers one question when food is posted: how likely is it that nobody collects this in time if we just
wait for the nearby NGOs? Every input is something the app knows at that moment.
"""
from __future__ import annotations

import math

NAMES = ["nobody_free_nearby", "free_nearby", "free_farther", "minutes_to_nearest", "hours_left", "under_90_min",
         "food_per_free_ngo", "best_trust_gap", "late_evening"]
LABELS = {
    "nobody_free_nearby": "no free NGO within 5 km", "free_nearby": "how many NGOs are free nearby",
    "free_farther": "few free NGOs 5-10 km away", "minutes_to_nearest": "travel time of the nearest free NGO",
    "hours_left": "little time left before it expires", "under_90_min": "less than 90 minutes left",
    "food_per_free_ngo": "other food waiting for the same NGOs", "best_trust_gap": "trust score of the free NGOs",
    "late_evening": "late evening",
}


def features(*, etas: list[float], trusts: list[float], farther: int, minutes_left: float, other_open: int,
             hour: float) -> list[float]:
    """``etas``/``trusts``: one entry per free NGO within 5 km; ``other_open``: other food open within 5 km."""
    n = len(etas)
    return [
        1.0 if n == 0 else 0.0,
        math.log1p(n),
        math.log1p(farther),
        min(min(etas), 30.0) / 10.0 if n else 3.0,
        min(max(minutes_left, 0.0), 480.0) / 60.0,
        1.0 if minutes_left < 90 else 0.0,
        math.log1p(other_open / (n + 1)),
        (100.0 - max(trusts)) / 50.0 if n else 1.0,
        1.0 if hour >= 21 or hour < 7 else 0.0,
    ]


def probability(model: dict, x: list[float]) -> float:
    z = model["intercept"] + sum(w * (v - m) / s for w, v, m, s in zip(model["weights"], x, model["mean"], model["sd"]))
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))


# These inputs all describe the same thing (is somebody near and free?), so they are explained as one reason.
_NEARBY = ("nobody_free_nearby", "free_nearby", "minutes_to_nearest", "best_trust_gap")


def reasons(model: dict, x: list[float], top: int = 2) -> list[str]:
    """The inputs that push this food's risk up the most, in words."""
    push = {n: w * (v - m) / s for n, w, v, m, s in
            zip(model["features"], model["weights"], x, model["mean"], model["sd"])}
    nearby = sum(push.pop(n) for n in _NEARBY)
    said = {LABELS[n]: p for n, p in push.items()}
    said[LABELS["nobody_free_nearby"] if x[0] else "few free NGOs nearby"] = nearby
    return [label for label, p in sorted(said.items(), key=lambda kv: -kv[1])[:top] if p > 0.1]
