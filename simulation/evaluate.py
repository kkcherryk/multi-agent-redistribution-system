"""Metrics and multi-day comparison of strategies (Phase 8 evaluation).

Each run is a separate city (seed, seed+1, ...) simulated for several consecutive days, so agent history and
trust carry over within a run; results are averaged over runs with a spread, and every strategy sees exactly the
same cities, food posts and human behaviour.
"""
from __future__ import annotations

import csv
import io
import statistics
from dataclasses import replace

from .engine import Simulation
from .scenario import ScenarioConfig, generate
from .strategies import BUILT_IN, Strategy

METRICS = {
    # key: (label, unit, higher_is_better)
    "food_saved_pct": ("Food saved", "% of portions", True),
    "portions_saved": ("Portions saved", "portions", True),
    "portions_wasted": ("Portions wasted", "portions", False),
    "minutes_to_accept": ("Time to accept", "min (average)", False),
    "minutes_to_pickup": ("Time to pickup", "min from posting (average)", False),
    "km_per_100_portions": ("Distance", "km per 100 portions saved", False),
    "fairness_gini": ("Work spread (Gini)", "0 = perfectly even", False),
    "givebacks": ("Pickups given back", "count", False),
    "giveback_rate_pct": ("Give-back rate", "% of accepted pickups", False),
    "rescued_by_escalation": ("Rescued by escalation", "pickups", True),
}


def gini(values: list[float]) -> float:
    """0 = every NGO did the same number of pickups, 1 = one NGO did all of them."""
    vals = sorted(values)
    n, total = len(vals), sum(vals)
    if n == 0 or total == 0:
        return 0.0
    cum = sum((i + 1) * v for i, v in enumerate(vals))
    return round((2 * cum) / (n * total) - (n + 1) / n, 3)


def metrics(sim: Simulation) -> dict:
    posts = list(sim.posts.values())
    total = sum(p.post.quantity for p in posts)
    saved = [p for p in posts if p.status == "saved"]
    saved_q = sum(p.post.quantity for p in saved)
    accepted = [p for p in posts if p.accepted_at is not None]
    return {
        "food_saved_pct": round(100 * saved_q / total, 1) if total else 0.0,
        "portions_saved": saved_q,
        "portions_wasted": total - saved_q,
        "minutes_to_accept": round(statistics.mean(p.accepted_at - p.post.posted_at for p in accepted), 1)
        if accepted else None,
        "minutes_to_pickup": round(statistics.mean(p.picked_up_at - p.post.posted_at for p in saved), 1)
        if saved else None,
        "km_per_100_portions": round(100 * sim.km / saved_q, 1) if saved_q else None,
        "fairness_gini": gini([a.pickups for a in sim.agents.values()]),
        "givebacks": sum(p.givebacks for p in posts),
        "giveback_rate_pct": round(100 * sum(p.givebacks for p in posts) / (len(accepted) + sum(p.givebacks for p in posts)), 1)
        if accepted else None,
        "rescued_by_escalation": sum(1 for p in saved if p.rescued_by_escalation),
    }


def run_once(config: ScenarioConfig, strategy: Strategy) -> dict:
    return metrics(Simulation(generate(config), strategy).run())


def compare(config: ScenarioConfig, strategies: list[Strategy] | None = None) -> dict:
    """Run every strategy in ``config.runs`` separate cities (seed, seed+1, ...), each for ``config.days``
    consecutive days, and summarise each metric as mean and spread across cities."""
    config.validate()
    strategies = strategies or list(BUILT_IN.values())
    rows = []
    for run in range(config.runs):
        run_cfg = replace(config, seed=config.seed + run)
        for s in strategies:
            rows.append({"run": run + 1, "seed": run_cfg.seed, "strategy": s.name, **run_once(run_cfg, s)})
    summary = {}
    for s in strategies:
        mine = [r for r in rows if r["strategy"] == s.name]
        summary[s.name] = {"label": s.label, "metrics": {}}
        for key in METRICS:
            vals = [r[key] for r in mine if r[key] is not None]
            summary[s.name]["metrics"][key] = {
                "mean": round(statistics.mean(vals), 2) if vals else None,
                "spread": round(statistics.stdev(vals), 2) if len(vals) > 1 else 0.0,
            }
    return {"config": config.as_dict(), "metrics": {k: {"label": v[0], "unit": v[1], "higher_is_better": v[2]}
                                                    for k, v in METRICS.items()},
            "summary": summary, "runs": rows}


def to_csv(result: dict) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=["run", "seed", "strategy", *METRICS])
    writer.writeheader()
    writer.writerows(result["runs"])
    return out.getvalue()


MAX_TOTAL_POSTS = 6000  # runs x days x posts per day; keeps one request to roughly half a minute


REAL_DAYS, REAL_RUNS, REAL_WINDOW_DAYS = 7, 3, 30


def real_config(db) -> tuple[ScenarioConfig, list[str]]:
    """Build a scenario from the live records: the verified restaurants and NGOs at their real places, how
    often food was really posted (last 30 days), how long it really lasted, which NGOs opted in as backup
    collectors and each NGO's own give-back history. Returns the config and plain-language notes on what
    was used. Raises ValueError when there is not enough data yet."""
    import math
    from datetime import timedelta

    from sqlalchemy import func, select

    from core_service.models import (Account, AccountStatus, Assignment, BackupVolunteer, Event, FoodListing,
                                     ListingStatus, NgoProfile, RestaurantProfile, utcnow)

    def verified(model, *cols):
        return [r for r in db.execute(select(*cols).join(Account, Account.id == model.account_id)
                                      .where(Account.status == AccountStatus.VERIFIED))
                if r[-2] is not None and r[-1] is not None]

    rests = verified(RestaurantProfile, RestaurantProfile.latitude, RestaurantProfile.longitude)[:200]
    ngos = verified(NgoProfile, NgoProfile.account_id, NgoProfile.latitude, NgoProfile.longitude)[:200]
    if not rests or not ngos:
        raise ValueError("Not enough real data yet: the simulation needs at least one verified restaurant and "
                         "one verified NGO with a location.")
    notes = [f"{len(rests)} verified restaurant{'s' if len(rests) != 1 else ''} and {len(ngos)} verified "
             f"NGO{'s' if len(ngos) != 1 else ''}, at their real locations"]

    now = utcnow()
    since = now - timedelta(days=REAL_WINDOW_DAYS)
    posts = list(db.execute(select(FoodListing.created_at, FoodListing.expires_at).where(FoodListing.created_at >= since)))
    if posts:
        first = min(p[0] for p in posts)
        days = max(1, math.ceil((now - first).total_seconds() / 86400))
        per_day = max(1, min(250, round(len(posts) / days)))
        notes.append(f"{per_day} food post{'s' if per_day != 1 else ''} a day ({len(posts)} posts in the last {days} "
                     f"day{'s' if days != 1 else ''})")
        shelf = [min(72.0, max(0.5, (e - c).total_seconds() / 3600)) for c, e in posts if e and c]
        lo, hi = (min(shelf), max(shelf)) if shelf else (2.0, 8.0)
        notes.append(f"Food lasts {lo:.1f} to {hi:.1f} hours after posting, as in the real posts")
    else:
        per_day = max(1, min(250, len(rests)))
        lo, hi = 2.0, 8.0
        notes.append(f"No food posted in the last {REAL_WINDOW_DAYS} days, so one post per restaurant a day is assumed")

    backups = set(db.scalars(select(BackupVolunteer.agent_id).where(BackupVolunteer.active.is_(True))))
    released = dict(db.execute(select(Event.actor_id, func.count()).where(Event.type == "pickup.released")
                               .group_by(Event.actor_id)).all())
    finished = dict(db.execute(select(Assignment.agent_id, func.count()).join(FoodListing, FoodListing.id == Assignment.listing_id)
                               .where(FoodListing.status.in_((ListingStatus.DELIVERED, ListingStatus.STORED)))
                               .group_by(Assignment.agent_id)).all())
    defaults = ScenarioConfig()
    giveback, with_history = [], 0
    for agent_id, _, _ in ngos:
        r, f = released.get(agent_id, 0), finished.get(agent_id, 0)
        if r + f >= 3:  # enough history to trust the NGO's own rate
            with_history += 1
            giveback.append(round(min(0.9, r / (r + f)), 3))
        else:
            giveback.append(defaults.reliable_giveback)
    nb = sum(1 for a, _, _ in ngos if a in backups)
    notes.append(f"{nb} NGO{'s' if nb != 1 else ''} signed up as backup collector{'s' if nb != 1 else ''}")
    notes.append(f"Give-back rate from each NGO's own history ({with_history} with enough pickups; the others "
                 f"use a typical {defaults.reliable_giveback:.0%})")
    notes.append(f"When NGOs are on duty ({defaults.availability:.0%} of the time) and how often they say yes "
                 f"({defaults.accept_prob:.0%}) are not recorded by the app, so typical values are used")

    points = [(la, lo_) for la, lo_ in rests] + [(la, lo_) for _, la, lo_ in ngos]
    center = (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
    cfg = ScenarioConfig(seed=1, restaurants=len(rests), ngos=len(ngos), posts_per_day=per_day, days=REAL_DAYS,
                         runs=REAL_RUNS, center=center, min_shelf_hours=lo, max_shelf_hours=hi,
                         restaurant_points=[list(p) for p in rests], ngo_points=[[la, lo_] for _, la, lo_ in ngos],
                         ngo_giveback=giveback, ngo_backup=[a in backups for a, _, _ in ngos])
    cfg.validate()
    return cfg, notes


def _isolated(config: ScenarioConfig, strategies) -> dict:
    """Run compare() in a separate, low-priority process where the system allows it (Linux), so a long run
    cannot freeze the web server (on the small free server a frozen server is restarted by the host)."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    if "fork" not in mp.get_all_start_methods():
        return compare(config, strategies)
    with ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("fork"), initializer=_lower_priority) as pool:
        return pool.submit(compare, config, strategies).result(timeout=110)


def _lower_priority() -> None:
    import os
    try:
        os.nice(15)
    except (AttributeError, OSError):
        pass


def build_router(*, require_admin, get_db, policy_path=None):
    """Host-only API: POST /internal/simulation/run with any ScenarioConfig fields. If a learned dispatcher has
    been trained (Phase 9), it is compared as a fifth strategy."""
    from fastapi import APIRouter, Depends, HTTPException

    r = APIRouter(prefix="/internal/simulation")

    @r.post("/run")
    def run(body: dict, _: str = Depends(require_admin), db=Depends(get_db)):
        allowed = {f for f in ScenarioConfig.__dataclass_fields__
                   if f not in ("center", "restaurant_points", "ngo_points", "ngo_giveback", "ngo_backup")}
        unknown = set(body) - allowed
        if unknown:
            raise HTTPException(status_code=422, detail=f"unknown setting(s): {', '.join(sorted(unknown))}")
        try:
            cfg = ScenarioConfig(**body)
            cfg.validate()
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        if cfg.runs * cfg.days * cfg.posts_per_day > MAX_TOTAL_POSTS:
            raise HTTPException(status_code=422, detail=f"too large: runs x days x posts per day must be at most "
                                                        f"{MAX_TOTAL_POSTS}")
        from .learning import LearnedStrategy
        from core_service.policies import read_policy
        policy = read_policy(db, policy_path)
        strategies = list(BUILT_IN.values()) + ([LearnedStrategy(policy["weights"])] if policy else [])
        return _isolated(cfg, strategies)

    @r.post("/run-real")
    def run_real(_: str = Depends(require_admin), db=Depends(get_db)):
        """The same comparison, on a city built from the live records (see real_config)."""
        try:
            cfg, notes = real_config(db)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        from .learning import LearnedStrategy
        from core_service.policies import read_policy
        policy = read_policy(db, policy_path)
        strategies = list(BUILT_IN.values()) + ([LearnedStrategy(policy["weights"])] if policy else [])
        result = _isolated(cfg, strategies)
        result["source"] = notes
        for k in ("restaurant_points", "ngo_points", "ngo_giveback", "ngo_backup"):
            result["config"].pop(k, None)  # locations stay on the server
        return result

    return r
