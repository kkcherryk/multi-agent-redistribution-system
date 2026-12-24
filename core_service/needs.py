"""How many meals each NGO needs today, so food goes where it is needed.

An NGO states a number for today; it is forgotten at midnight (Indian time). Food the NGO collects today counts
towards it. The number only changes the order in which NGOs are recommended - every NGO can still accept.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.geo import haversine_km

from .models import Account, AccountStatus, FoodListing, Inspection, NgoProfile, utcnow

INDIA = timezone(timedelta(hours=5, minutes=30))
KG_PER_MEAL = 0.5          # estimate, used only to compare food posted in kg with a number of meals
NEED_BONUS_MIN = 6.0       # an NGO that can use all of this food ranks as if it were 6 minutes closer
ENOUGH_PENALTY_MIN = 10.0  # an NGO that already has enough today ranks as if it were 10 minutes farther
MAX_MEALS = 5000


def today():
    return utcnow().astimezone(INDIA).date()


def meals(quantity: float, unit: str) -> float:
    return quantity / KG_PER_MEAL if unit == "kg" else quantity


def collected_today(db: Session, agent_id: str) -> float:
    start = datetime.combine(today(), time.min, INDIA).astimezone(timezone.utc)
    rows = db.execute(select(Inspection.actual_quantity, FoodListing.unit)
                      .join(FoodListing, FoodListing.id == Inspection.listing_id)
                      .where(Inspection.agent_id == agent_id, Inspection.outcome != "rejected",
                             Inspection.created_at >= start))
    return sum(meals(q, unit) for q, unit in rows)


def view(db: Session, agent_id: str, profile: NgoProfile | None = None) -> dict:
    profile = profile or db.get(NgoProfile, agent_id)
    if profile is None or profile.meals_needed is None or profile.meals_needed_on != today():
        return {"needed": None, "collected": None, "left": None}
    got = round(collected_today(db, agent_id))
    return {"needed": profile.meals_needed, "collected": got, "left": max(0, profile.meals_needed - got)}


def set_needed(profile: NgoProfile, number: int | None) -> None:
    profile.meals_needed, profile.meals_needed_on = number, (today() if number is not None else None)


def rank_minutes(left: int | None, listing: FoodListing) -> float:
    """Minutes added to an NGO's bid (lower is better). Nothing stated = no change."""
    if left is None:
        return 0.0
    if left <= 0:
        return ENOUGH_PENALTY_MIN
    size = max(1.0, meals(listing.quantity, listing.unit))
    return -round(NEED_BONUS_MIN * min(1.0, left / size), 1)


def near(db: Session, latitude: float, longitude: float, radius_km: float) -> dict:
    """Total only (no names): what verified NGOs near a restaurant still need today."""
    total = count = 0
    for account, profile in db.execute(select(Account, NgoProfile).join(NgoProfile, NgoProfile.account_id == Account.id)
                                       .where(Account.role == "ngo", Account.status == AccountStatus.VERIFIED)):
        if haversine_km(latitude, longitude, profile.latitude, profile.longitude) > radius_km:
            continue
        left = view(db, account.id, profile)["left"]
        if left:
            total, count = total + left, count + 1
    return {"meals": total, "ngos": count, "radius_km": radius_km}
