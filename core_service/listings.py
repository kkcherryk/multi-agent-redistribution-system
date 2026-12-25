"""Food listings, nearby-agent notification and collector claims (spec Modules 6 and 7, basic matching)."""
from __future__ import annotations

import re

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from shared.geo import haversine_km

from . import files
from .accounts import record_event
from .models import (Account, AccountStatus, Assignment, FoodListing, ListingNotification, ListingPhoto,
                     ListingStatus, NgoProfile, RestaurantProfile, new_id, utcnow)
from . import food_photo, id_check
from .onboarding import IMAGE_TYPES, MAX_UPLOAD_BYTES, RuleError, _safe_filename, sniff_content_type

DEFAULT_RADIUS_KM = 5.0
MAX_ACTIVE_ASSIGNMENTS_PER_AGENT = 1  # ride-hailing style: one pickup at a time
# ...except food right on the way: while delivering, an agent is alerted about (and may take) food that is
# within 1 km and about 5 minutes of where they are now. Nothing else reaches them until they finish.
ON_THE_WAY_KM = 1.0
ON_THE_WAY_MINUTES = 5.0
MAX_WITH_ON_THE_WAY = 2
LIVE_POSITION_FRESH = timedelta(minutes=10)
MAX_LISTING_HOURS = 72
MIN_REMAINING_MINUTES = 15  # a listing must leave enough time to collect the food
PREP_CLOCK_SKEW = timedelta(minutes=5)

DIETARY = ("veg", "non_veg", "mixed")
UNITS = ("portions", "kg")
CONDITIONS = ("fresh", "good", "fair")
# Food that must never be posted or collected, whatever anyone (or any AI) says. The restaurant has to confirm
# each post is safe, and these words in a post are refused outright.
SAFETY_DECLARATION = ("not expired, not partly eaten or served from customers' plates, not spoiled, and not "
                      "contaminated by chemicals, pests or anything else")
UNSAFE_WORDS = re.compile(
    r"half[- ]?eaten|partly eaten|partially (eaten|consumed)|already eaten|bitten|plate (waste|leftovers?)|"
    r"leftovers? (from|off) (the )?plates?|from customers'? plates|spoil|rott?en|stale|mou?ldy?\b|fungus|"
    r"contaminat|chemical|pesticide|insects?\b|cockroach|worms?\b|expired|smells? bad|bad smell|gone bad|"
    r"food poison", re.I)


def unsafe_words(*texts: str | None) -> str | None:
    m = UNSAFE_WORDS.search(" ".join(t for t in texts if t))
    return m.group(0) if m else None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- expiry

def expire_due(db: Session) -> int:
    """Lazy expiry on every read/claim: open food past its best-before time becomes expired, and so does food an
    agent accepted but never collected in time (which frees that agent; it counts against their trust score).
    Collected food that expires stays with the agent until they record it as disposed."""
    now = utcnow()
    due = list(db.scalars(select(FoodListing).where(FoodListing.status.in_((ListingStatus.ACTIVE, ListingStatus.ASSIGNED)),
                                                    FoodListing.expires_at <= now)))
    expired = 0
    for listing in due:
        was_assigned = listing.status == ListingStatus.ASSIGNED
        changed = db.execute(
            update(FoodListing)
            .where(FoodListing.id == listing.id, FoodListing.status == listing.status,
                   FoodListing.expires_at <= now)
            .values(status=ListingStatus.EXPIRED)
        ).rowcount
        if changed != 1:
            db.refresh(listing)
            continue
        expired += 1
        if was_assigned:
            a = db.scalar(select(Assignment).where(Assignment.listing_id == listing.id))
            if a is not None:
                a.status = "expired"
                record_event(db, "pickup.expired", actor_id=a.agent_id, subject_id=listing.id,
                             restaurant_id=listing.restaurant_id)
        record_event(db, "listing.expired", subject_id=listing.id, restaurant_id=listing.restaurant_id)
    if due:
        db.flush()
    return expired


# ---------------------------------------------------------------- eligibility

def live_position(db: Session, agent_id: str) -> tuple[float, float] | None:
    """Where the agent is right now (their shared live location), if it is recent."""
    from .models import AgentLocation
    loc = db.get(AgentLocation, agent_id)
    if loc is None or utcnow() - _aware(loc.updated_at) > LIVE_POSITION_FRESH:
        return None
    return (loc.latitude, loc.longitude)


def on_the_way_km(db: Session, agent_id: str, listing: FoodListing) -> float | None:
    """Straight-line km from the agent's live position to the food if it is within 1 km and ~5 minutes, else None.
    Without a recent live position we cannot tell, so the food is not treated as on the way."""
    from .agents.routing import road_km, travel_minutes
    here = live_position(db, agent_id)
    if here is None:
        return None
    food = (listing.latitude, listing.longitude)
    km = haversine_km(here[0], here[1], food[0], food[1])
    return km if km <= ON_THE_WAY_KM and travel_minutes(road_km(here, food)) <= ON_THE_WAY_MINUTES else None


def reach_km(db: Session, agent_id: str, profile: NgoProfile, listing: FoodListing, radius_km: float) -> float | None:
    """Distance used for this agent and food if the agent may be alerted about it / take it now, else None:
    a free agent - food within the pickup radius of their NGO; an agent who is delivering - only food on the way."""
    if id_check.expired(db, agent_id):  # no new pickups until a new ID is added
        return None
    busy = active_assignment_count(db, agent_id)
    if busy == 0:
        d = haversine_km(listing.latitude, listing.longitude, profile.latitude, profile.longitude)
        return d if d <= radius_km else None
    if busy < MAX_WITH_ON_THE_WAY:
        return on_the_way_km(db, agent_id, listing)
    return None


def eligible_agents(db: Session, listing: FoodListing, radius_km: float) -> list[tuple[Account, NgoProfile, float]]:
    """Verified + available NGO agents who may take this food now (see reach_km), nearest first."""
    rows = db.execute(select(Account, NgoProfile).join(NgoProfile, NgoProfile.account_id == Account.id)
                      .where(Account.role == "ngo", Account.status == AccountStatus.VERIFIED,
                             NgoProfile.available.is_(True))).all()
    out = []
    for account, profile in rows:
        d = reach_km(db, account.id, profile, listing, radius_km)
        if d is not None:
            out.append((account, profile, d))
    return sorted(out, key=lambda r: r[2])


ESCALATED_STAGES = ("widened", "backup_requested", "needs_host")
EXTENDED_RADIUS_KM = 10.0  # the Backup agent's wider alert (agents/backup.py uses the same value)


def pickup_radius(db: Session, listing: FoodListing, radius_km: float) -> float:
    """While the Backup agent has widened the alert for this food, NGOs up to the wider radius may see and accept it."""
    from .models import ListingEscalation
    esc = db.get(ListingEscalation, listing.id)
    return max(radius_km, EXTENDED_RADIUS_KM) if esc is not None and esc.stage in ESCALATED_STAGES else radius_km


def active_assignment_count(db: Session, agent_id: str) -> int:
    return len(list(db.scalars(select(Assignment.id).join(FoodListing, FoodListing.id == Assignment.listing_id)
                               .where(Assignment.agent_id == agent_id,
                                      FoodListing.status.in_(ListingStatus.IN_PROGRESS)))))


def require_verified_agent(db: Session, agent: Account) -> NgoProfile:
    profile = db.get(NgoProfile, agent.id)
    if agent.status != AccountStatus.VERIFIED or profile is None:
        raise RuleError("only verified NGO agents can see and accept food listings", 403)
    return profile


# ---------------------------------------------------------------- restaurant actions

def create_listing(db: Session, restaurant: Account, data: dict, photo: tuple[str, bytes], *, upload_dir: Path,
                   radius_km: float, portal: str) -> FoodListing:
    if restaurant.status != AccountStatus.VERIFIED:
        raise RuleError("only verified restaurants can post food", 403)
    profile = db.get(RestaurantProfile, restaurant.id)
    if profile is None:
        raise RuleError("restaurant profile missing", 409)

    now = utcnow()
    prepared, expires = _aware(data["prepared_at"]), _aware(data["expires_at"])
    if prepared > now + PREP_CLOCK_SKEW:
        raise RuleError("preparation time cannot be in the future", 422)
    if expires <= prepared:
        raise RuleError("expiry time must be after the preparation time", 422)
    if expires < now + timedelta(minutes=MIN_REMAINING_MINUTES):
        raise RuleError(f"expiry must be at least {MIN_REMAINING_MINUTES} minutes from now to allow collection", 422)
    if expires > now + timedelta(hours=MAX_LISTING_HOURS):
        raise RuleError(f"expiry cannot be more than {MAX_LISTING_HOURS} hours from now", 422)

    if not data.get("safety_confirmed"):
        raise RuleError("confirm the food is safe to give: " + SAFETY_DECLARATION, 422)
    bad = unsafe_words(data.get("food_type"), data.get("description"), data.get("pickup_notes"))
    if bad:
        raise RuleError(f"This post mentions \"{bad}\" - food that is expired, partly eaten, spoiled or contaminated "
                        "can never be donated", 422)

    filename, blob = photo
    if not blob:
        raise RuleError("a food photo is required", 422)
    if len(blob) > MAX_UPLOAD_BYTES:
        raise RuleError("the photo is larger than 5 MB", 413)
    ctype = sniff_content_type(blob)
    if ctype not in IMAGE_TYPES:
        raise RuleError("the food photo must be a JPEG, PNG or WEBP image", 415)
    if food_photo.reader(blob, ctype) == "not_food":
        raise RuleError(food_photo.NOT_FOOD_MESSAGE, 422)

    listing = FoodListing(restaurant_id=restaurant.id, latitude=profile.latitude, longitude=profile.longitude,
                          prepared_at=prepared, expires_at=expires, **{k: v for k, v in data.items()
                                                                       if k not in ("prepared_at", "expires_at",
                                                                                    "safety_confirmed")})
    db.add(listing)
    db.flush()
    key = new_id()
    files.save(db, upload_dir, key, blob)
    db.add(ListingPhoto(listing_id=listing.id, filename=_safe_filename(filename), content_type=ctype,
                        size_bytes=len(blob), storage_key=key))
    record_event(db, "listing.created", portal=portal, actor_id=restaurant.id, subject_id=listing.id,
                 quantity=listing.quantity, unit=listing.unit, safety_confirmed=True)
    notify_nearby(db, listing, radius_km)
    return listing


def notify_nearby(db: Session, listing: FoodListing, radius_km: float) -> int:
    """Send an alert to every eligible agent who has not already been alerted about this listing."""
    already = set(db.scalars(select(ListingNotification.agent_id).where(ListingNotification.listing_id == listing.id)))
    sent = 0
    for agent, _profile, dist in eligible_agents(db, listing, radius_km):
        if agent.id in already:
            continue
        db.add(ListingNotification(listing_id=listing.id, agent_id=agent.id, distance_km=round(dist, 3)))
        from .notifications import notify
        if active_assignment_count(db, agent.id):
            notify(db, agent.id, "food_nearby", f"Food on your way: {listing.food_type}",
                   f"{listing.quantity:g} {listing.unit}, {dist:.1f} km from where you are now. You can take it "
                   f"along with your current pickup.", listing.id)
        else:
            notify(db, agent.id, "food_nearby", f"New food nearby: {listing.food_type}",
                   f"{listing.quantity:g} {listing.unit}, {dist:.1f} km away. Open your feed to accept.", listing.id)
        sent += 1
    record_event(db, "listing.notified", subject_id=listing.id, agents=sent, radius_km=radius_km)
    db.flush()
    return sent


def cancel_listing(db: Session, restaurant: Account, listing: FoodListing, *, portal: str) -> None:
    if listing.restaurant_id != restaurant.id:
        raise RuleError("listing not found", 404)
    expire_due(db)
    if listing.status != ListingStatus.ACTIVE:
        raise RuleError(f"only active listings can be cancelled (this one is '{listing.status}')")
    cancelled = db.execute(
        update(FoodListing)
        .where(FoodListing.id == listing.id, FoodListing.status == ListingStatus.ACTIVE)
        .values(status=ListingStatus.CANCELLED, updated_at=utcnow())
    ).rowcount
    if cancelled != 1:
        raise RuleError("only active listings can be cancelled")
    record_event(db, "listing.cancelled", portal=portal, actor_id=restaurant.id, subject_id=listing.id)


# ---------------------------------------------------------------- NGO agent actions

def feed_for_agent(db: Session, agent: Account, radius_km: float) -> list[dict]:
    """Active listings within the agent's radius, nearest first. Opening the feed marks alerts as seen."""
    profile = require_verified_agent(db, agent)
    expire_due(db)
    notes = {n.listing_id: n for n in db.scalars(select(ListingNotification)
                                                 .where(ListingNotification.agent_id == agent.id))}
    from .models import AgentRecommendation  # Phase 6: logistics agent suggestions
    recs = {r.listing_id: r for r in db.scalars(select(AgentRecommendation)
                                                .where(AgentRecommendation.agent_id == agent.id))}
    out = []
    if id_check.expired(db, agent.id):
        return out
    busy = active_assignment_count(db, agent.id)
    for listing in db.scalars(select(FoodListing).where(FoodListing.status == ListingStatus.ACTIVE)):
        if busy:  # while delivering, only food on the way is shown
            d = on_the_way_km(db, agent.id, listing) if busy < MAX_WITH_ON_THE_WAY else None
            if d is None:
                continue
        else:
            d = haversine_km(profile.latitude, profile.longitude, listing.latitude, listing.longitude)
            if d > pickup_radius(db, listing, radius_km):
                continue
        note = notes.get(listing.id)
        rec = recs.get(listing.id)
        out.append({**listing_view(db, listing, audience="ngo"), "distance_km": round(d, 2), "on_the_way": bool(busy),
                    "alerted": note is not None, "new": note is not None and note.seen_at is None,
                    "recommended": None if rec is None else {"rank": rec.rank, "eta_minutes": rec.eta_minutes,
                                                             "reason": rec.reason}})
        if note is not None and note.seen_at is None:
            note.seen_at = utcnow()
    out.sort(key=lambda r: r["distance_km"])
    return out


def accept_listing(db: Session, agent: Account, listing_id: str, radius_km: float, *, portal: str,
                   require_available: bool = True) -> Assignment:
    """First accept wins. Backup collections (Phase 6) pass require_available=False and their own distance limit."""
    profile = require_verified_agent(db, agent)
    if require_available and not profile.available:
        raise RuleError("set yourself as Available before accepting a pickup")
    st = id_check.state(db, agent)
    if st and st["status"] == "expired":
        raise RuleError(id_check.expired_message(st), 403)
    expire_due(db)
    listing = db.get(FoodListing, listing_id)
    if listing is None:
        raise RuleError("listing not found", 404)
    if listing.status != ListingStatus.ACTIVE:
        raise RuleError("this food has already been taken or is no longer available")
    if active_assignment_count(db, agent.id) >= MAX_ACTIVE_ASSIGNMENTS_PER_AGENT:
        dist = on_the_way_km(db, agent.id, listing) if active_assignment_count(db, agent.id) < MAX_WITH_ON_THE_WAY else None
        if dist is None:
            raise RuleError("finish your current pickup before accepting another one - while you are delivering you "
                            "can only take food within 1 km and about 5 minutes of where you are")
    else:
        dist = haversine_km(profile.latitude, profile.longitude, listing.latitude, listing.longitude)
        if dist > pickup_radius(db, listing, radius_km):
            raise RuleError("this listing is outside your pickup area", 403)

    # Compare-and-set: only one concurrent accept can move the listing out of 'active'.
    claimed = db.execute(update(FoodListing).where(FoodListing.id == listing.id,
                                                   FoodListing.status == ListingStatus.ACTIVE)
                         .values(status=ListingStatus.ASSIGNED, updated_at=utcnow())).rowcount
    if claimed != 1:
        db.rollback()
        raise RuleError("this food has already been taken or is no longer available")
    from .handover_proof import ensure_number
    ensure_number(db, listing.restaurant_id)  # shown to the restaurant from now on
    assignment = Assignment(listing_id=listing.id, agent_id=agent.id, distance_km=round(dist, 3))
    db.add(assignment)
    try:
        db.flush()
    except IntegrityError:  # unique(listing_id): second line of defence against double assignment
        db.rollback()
        raise RuleError("this food has already been taken or is no longer available")
    db.refresh(listing)
    record_event(db, "listing.accepted", portal=portal, actor_id=agent.id, subject_id=listing.id,
                 distance_km=round(dist, 2))
    return assignment


# ---------------------------------------------------------------- views

def photo_for(db: Session, listing_id: str) -> ListingPhoto | None:
    return db.scalar(select(ListingPhoto).where(ListingPhoto.listing_id == listing_id))


def listing_view(db: Session, listing: FoodListing, *, audience: str) -> dict:
    """Serialise a listing. Restaurant verification badges are never shown to NGOs (Module 2 visibility rule);
    restaurant contact details are shared with the NGO only once that NGO's agent has accepted."""
    restaurant = db.get(Account, listing.restaurant_id)
    rprofile = db.get(RestaurantProfile, listing.restaurant_id)
    photo = photo_for(db, listing.id)
    assignment = db.scalar(select(Assignment).where(Assignment.listing_id == listing.id))
    view = {
        "id": listing.id, "food_type": listing.food_type, "description": listing.description,
        "dietary": listing.dietary, "quantity": listing.quantity, "unit": listing.unit,
        "condition": listing.condition, "prepared_at": listing.prepared_at, "expires_at": listing.expires_at,
        "pickup_notes": listing.pickup_notes, "latitude": listing.latitude, "longitude": listing.longitude,
        "status": listing.status, "created_at": listing.created_at, "photo_id": photo.id if photo else None,
        "restaurant": {"id": listing.restaurant_id, "name": restaurant.display_name if restaurant else None,
                       "address": rprofile.address if rprofile else None},
        "assignment": None,
    }
    if assignment is not None:
        agent = db.get(Account, assignment.agent_id)
        ngo = db.get(NgoProfile, assignment.agent_id)
        view["assignment"] = {"id": assignment.id, "status": assignment.status, "accepted_at": assignment.accepted_at,
                              "arrived_at": assignment.arrived_at,
                              "distance_km": assignment.distance_km, "agent_id": assignment.agent_id,
                              "ngo_name": agent.display_name if agent else None,
                              "representative_name": ngo.representative_name if ngo else None,
                              # Privacy rule: phone numbers only while the pickup is in progress (host: always).
                              "phone": (agent.phone if agent and (audience == "admin" or listing.status in
                                                                  ListingStatus.IN_PROGRESS) else None)}
        if audience != "admin":  # who is on the other side, only for the two people on this pickup
            from . import pickup_chat
            viewer = listing.restaurant_id if audience == "restaurant" else assignment.agent_id
            view["chat_unread"] = pickup_chat.unread(db, assignment.id, viewer)
            if audience == "restaurant" and listing.status in ListingStatus.IN_PROGRESS:
                view["assignment"]["trust"] = pickup_chat.trust_badge(db, assignment.agent_id)
                if listing.status == ListingStatus.ASSIGNED and rprofile:  # only the restaurant ever sees its number
                    view["assignment"]["pickup_number"] = rprofile.pickup_number
    from .fulfilment import fulfilment_view  # local import: fulfilment depends on this module
    view.update(fulfilment_view(db, listing.id))
    if audience == "admin":
        view["notified_agents"] = len(list(db.scalars(select(ListingNotification.id)
                                                      .where(ListingNotification.listing_id == listing.id))))
    return view


def can_view_photo(db: Session, listing: FoodListing, portal: str, viewer_id: str | None, radius_km: float) -> bool:
    if portal == "admin":
        return True
    if portal == "restaurant":
        return viewer_id == listing.restaurant_id
    if portal == "ngo" and viewer_id:
        assignment = db.scalar(select(Assignment).where(Assignment.listing_id == listing.id))
        if assignment is not None:
            return assignment.agent_id == viewer_id
        agent = db.get(Account, viewer_id)
        profile = db.get(NgoProfile, viewer_id)
        return (listing.status == ListingStatus.ACTIVE and agent is not None and agent.role == "ngo"
                and agent.status == AccountStatus.VERIFIED and profile is not None
                and haversine_km(profile.latitude, profile.longitude, listing.latitude, listing.longitude) <= pickup_radius(db, listing, radius_km))
    return False
