"""Early-warning agent: predicts which food nobody will collect in time, and speaks up before it happens.

When food is posted the model (simulation/risk.py, trained in the simulator) estimates how likely it is to be missed.
At 50% or more, two minutes after posting and still waiting, the agent does two things, once per food:

* tells the host, with the reasons;
* alerts up to three NGOs personally: the best-ranked free ones, or - when nobody nearby is free - the most trusted
  ones that are off duty, asking whether they can switch to Available.

It never changes who may accept the food; the backup agent's own rules (backup.py) work as before.
"""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.geo import haversine_km

from .. import listings, trust
from ..accounts import record_event
from ..models import (Account, AccountStatus, AgentRecommendation, Event, FoodListing, ListingStatus, NgoProfile,
                      utcnow)
from ..needs import INDIA
from ..notifications import notify, notify_hosts
from .risk_features import features, probability, reasons
from .routing import road_km, travel_minutes
from .runtime import Agent

WAIT = timedelta(minutes=2)
ASK_AT_MOST = 3
PREDICTED, WARNED = "risk.predicted", "risk.warned"
MISSED = (ListingStatus.EXPIRED,)
COLLECTED = (ListingStatus.COLLECTED, ListingStatus.DELIVERED, ListingStatus.STORED, ListingStatus.DISPOSED)


def live_features(db: Session, listing: FoodListing, radius_km: float) -> tuple[list[float], set[str], list[str]]:
    """The model's inputs for this food right now, the free NGOs nearby, and the off-duty ones (most trusted first)."""
    here, etas, trusts, farther, free, resting = (listing.latitude, listing.longitude), [], [], 0, set(), []
    for acc, p in db.execute(select(Account, NgoProfile).join(NgoProfile, NgoProfile.account_id == Account.id)
                             .where(Account.role == "ngo", Account.status == AccountStatus.VERIFIED)):
        km = haversine_km(here[0], here[1], p.latitude, p.longitude)
        if km > listings.EXTENDED_RADIUS_KM or listings.active_assignment_count(db, acc.id) \
                or listings.id_check.expired(db, acc.id):
            continue
        if km > radius_km:
            farther += p.available
            continue
        score = trust.ngo_trust(db, acc.id)["score"]
        if p.available:
            etas.append(travel_minutes(road_km((p.latitude, p.longitude), here)))
            trusts.append(score)
            free.add(acc.id)
        else:
            resting.append((score, acc.id))
    others = sum(1 for o in db.scalars(select(FoodListing).where(FoodListing.status == ListingStatus.ACTIVE,
                                                                 FoodListing.id != listing.id))
                 if haversine_km(here[0], here[1], o.latitude, o.longitude) <= radius_km)
    now = utcnow()
    local = now.astimezone(INDIA)
    x = features(etas=etas, trusts=trusts, farther=farther, other_open=others, hour=local.hour + local.minute / 60,
                 minutes_left=(listing.expires_at - now).total_seconds() / 60)
    return x, free, [aid for _, aid in sorted(resting, reverse=True)]


class RiskAgent(Agent):
    name = "early-warning"
    description = "Predicts food that nobody will collect in time, tells the host and alerts the best NGOs early."

    def __init__(self, radius_km: float) -> None:
        super().__init__()
        from simulation.risk import load
        self.radius_km, self.model = radius_km, load()

    def predict(self, db: Session, listing: FoodListing) -> dict | None:
        if self.model is None:
            return None
        x, free, resting = live_features(db, listing, self.radius_km)
        return {"probability": round(probability(self.model, x), 3), "reasons": reasons(self.model, x),
                "free": free, "resting": resting}

    def on_posted(self, db: Session, listing: FoodListing) -> None:
        """Remember the first prediction, so it can later be compared with what really happened."""
        p = self.predict(db, listing)
        if p is not None:
            record_event(db, PREDICTED, subject_id=listing.id, probability=p["probability"], reasons=p["reasons"])

    def tick(self, db: Session) -> None:
        if self.model is None:
            return
        for listing in list(db.scalars(select(FoodListing).where(
                FoodListing.status == ListingStatus.ACTIVE, FoodListing.created_at <= utcnow() - WAIT,
                FoodListing.expires_at > utcnow()))):
            if db.scalar(select(Event.id).where(Event.type == WARNED, Event.subject_id == listing.id).limit(1)):
                continue
            p = self.predict(db, listing)
            if p["probability"] >= self.model["level"]:
                self.warn(db, listing, p)

    def warn(self, db: Session, listing: FoodListing, p: dict) -> None:
        food = f"{listing.food_type} ({listing.quantity:g} {listing.unit})"
        why = "; ".join(p["reasons"]) or "similar food was often missed"
        ranked = db.scalars(select(AgentRecommendation.agent_id).where(AgentRecommendation.listing_id == listing.id)
                            .order_by(AgentRecommendation.rank))
        best = [aid for aid in ranked if aid in p["free"]][:ASK_AT_MOST]  # some may have gone off duty since
        for agent_id in best:
            notify(db, agent_id, "food_urgent", "This food may be missed - can you take it?", food, listing.id)
        asked_off_duty = [] if best else p["resting"][:ASK_AT_MOST]
        for agent_id in asked_off_duty:
            notify(db, agent_id, "food_urgent", "Food nearby and no NGO is free - can you help?",
                   f"{food}. Switch to Available to accept it.", listing.id)
        percent = round(100 * p["probability"])
        notify_hosts(db, "risk_warning", "Food may be missed", f"{food}: {percent}% chance. Why: {why}.", listing.id)
        self.send(db, "host", "early_warning", listing_id=listing.id, probability=p["probability"],
                  reasons=p["reasons"], asked=len(best) + len(asked_off_duty))
        record_event(db, WARNED, subject_id=listing.id, probability=p["probability"], reasons=p["reasons"],
                     asked=best + asked_off_duty)

    # ---------------------------------------------------------------- for the host page
    def report(self, db: Session) -> dict:
        waiting = []
        for listing in db.scalars(select(FoodListing).where(FoodListing.status == ListingStatus.ACTIVE)):
            p = self.predict(db, listing)
            if p:
                waiting.append({"listing_id": listing.id, "food_type": listing.food_type,
                                "quantity": listing.quantity, "unit": listing.unit, "expires_at": listing.expires_at,
                                "probability": p["probability"], "reasons": p["reasons"],
                                "warning": p["probability"] >= self.model["level"]})
        waiting.sort(key=lambda w: -w["probability"])
        real = {"finished": 0, "missed": 0, "warned": 0, "warned_and_missed": 0}
        for ev, status in db.execute(select(Event, FoodListing.status)
                                     .join(FoodListing, FoodListing.id == Event.subject_id)
                                     .where(Event.type == PREDICTED, FoodListing.status.in_(MISSED + COLLECTED))):
            missed, warned = status in MISSED, ev.payload["probability"] >= self.model["level"]
            real["finished"] += 1
            real["missed"] += missed
            real["warned"] += warned
            real["warned_and_missed"] += missed and warned
        m = self.model
        return {"ready": m is not None, "waiting": waiting, "real": real,
                "model": None if m is None else {k: m[k] for k in ("trained_at", "trained_on", "train_cities",
                                                                   "test_cities", "level", "test", "widening_at_once")}}


def build_router(*, get_db, require_admin, agent: RiskAgent) -> APIRouter:
    r = APIRouter()

    @r.get("/internal/risk")
    def report(_: str = Depends(require_admin), db: Session = Depends(get_db)):
        return agent.report(db)

    return r
