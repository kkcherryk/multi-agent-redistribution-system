"""Two-way chat between the restaurant and the NGO on one pickup.

Messages belong to the assignment, not to the food: when a pickup is given back, the next NGO starts with an empty
chat and cannot read what was said before. Writing is possible only while the pickup is in progress, the same rule as
for phone numbers. Afterwards both sides can still read it until the retention rules delete it (privacy.py).
"""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import trust_ledger
from .models import (Account, Assignment, FoodListing, ListingStatus, NgoProfile, Notification, PickupMessage,
                     RestaurantProfile, utcnow)
from .notifications import notify
from .onboarding import RuleError

MAX_LENGTH = 500
MAX_PER_MINUTE = 15
MAX_PER_PICKUP = 300
KIND = "chat_message"


def trust_badge(db: Session, account_id: str) -> dict:
    s = trust_ledger.summary(db, account_id)
    return {"score": s["score"], "level": s["level"]}


def unread(db: Session, assignment_id: str, viewer_id: str) -> int:
    return db.scalar(select(func.count()).select_from(PickupMessage).where(
        PickupMessage.assignment_id == assignment_id, PickupMessage.sender_id != viewer_id,
        PickupMessage.read_at.is_(None))) or 0


def _pickup(db: Session, account_id: str, portal: str, listing_id: str) -> tuple[Account, FoodListing, Assignment]:
    """The caller's own pickup. Everyone else gets 'not found', so nobody can probe for other people's chats."""
    acc, listing = db.get(Account, account_id), db.get(FoodListing, listing_id)
    a = db.scalar(select(Assignment).where(Assignment.listing_id == listing_id)) if listing else None
    if acc is None or acc.role != portal or a is None or acc.id != (
            listing.restaurant_id if portal == "restaurant" else a.agent_id):
        raise RuleError("pickup not found", 404)
    return acc, listing, a


def view(db: Session, acc: Account, listing: FoodListing, a: Assignment) -> dict:
    other = db.get(Account, a.agent_id if acc.role == "restaurant" else listing.restaurant_id)
    in_progress = listing.status in ListingStatus.IN_PROGRESS
    if acc.role == "restaurant":
        p = db.get(NgoProfile, other.id)
        person = p.representative_name if p else None
    else:
        p = db.get(RestaurantProfile, other.id)
        person = p.applicant_name if p else None
    rows = db.scalars(select(PickupMessage).where(PickupMessage.assignment_id == a.id).order_by(PickupMessage.id))
    return {"open": in_progress, "food": f"{listing.food_type} ({listing.quantity:g} {listing.unit})",
            "other": {"name": other.display_name, "person": person, "phone": other.phone if in_progress else None,
                      "trust": trust_badge(db, other.id) if in_progress else None},
            "messages": [{"id": m.id, "mine": m.sender_id == acc.id, "body": m.body, "sent_at": m.created_at,
                          "seen": m.read_at is not None} for m in rows]}


def mark_read(db: Session, acc: Account, listing: FoodListing, a: Assignment) -> None:
    now = utcnow()
    db.execute(update(PickupMessage).where(PickupMessage.assignment_id == a.id, PickupMessage.sender_id != acc.id,
                                           PickupMessage.read_at.is_(None)).values(read_at=now))
    db.execute(update(Notification).where(Notification.account_id == acc.id, Notification.kind == KIND,
                                          Notification.listing_id == listing.id, Notification.read_at.is_(None))
               .values(read_at=now))


def send(db: Session, acc: Account, listing: FoodListing, a: Assignment, body: str) -> None:
    if listing.status not in ListingStatus.IN_PROGRESS:
        raise RuleError("this pickup is finished, so the chat is closed", 409)
    mine = select(func.count()).select_from(PickupMessage)
    if (db.scalar(mine.where(PickupMessage.sender_id == acc.id,
                             PickupMessage.created_at > utcnow() - timedelta(minutes=1))) or 0) >= MAX_PER_MINUTE:
        raise RuleError("too many messages at once; wait a minute, or call", 429)
    if (db.scalar(mine.where(PickupMessage.assignment_id == a.id)) or 0) >= MAX_PER_PICKUP:
        raise RuleError("this chat is full; please call instead", 409)
    db.add(PickupMessage(listing_id=listing.id, assignment_id=a.id, sender_id=acc.id, body=body))
    # One bell entry (and phone alert) per unread chat, not one per message.
    to = a.agent_id if acc.role == "restaurant" else listing.restaurant_id
    waiting = db.scalar(select(Notification.id).where(
        Notification.account_id == to, Notification.kind == KIND, Notification.listing_id == listing.id,
        Notification.read_at.is_(None)).limit(1))
    if waiting is None:
        notify(db, to, KIND, f"New message from {acc.display_name}",
               f"About {listing.food_type}. Open the pickup and press Chat to answer.", listing.id)


class MessageIn(BaseModel):
    body: str = Field(max_length=MAX_LENGTH)

    @field_validator("body")
    @classmethod
    def _text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("write a message first")
        return v


def build_router(*, get_db, caller_portal) -> APIRouter:
    r = APIRouter(prefix="/internal/listings/{listing_id}/chat")

    def person(portal: str) -> str:
        if portal not in ("restaurant", "ngo"):
            raise HTTPException(status_code=403, detail="chats belong to the restaurant and the NGO")
        return portal

    @r.get("")
    def read(listing_id: str, account_id: str = Query(...), portal: str = Depends(caller_portal),
             db: Session = Depends(get_db)):
        mine = _pickup(db, account_id, person(portal), listing_id)
        mark_read(db, *mine)
        db.commit()
        return view(db, *mine)

    @r.post("", status_code=201)
    def write(listing_id: str, body: MessageIn, account_id: str = Query(...), portal: str = Depends(caller_portal),
              db: Session = Depends(get_db)):
        mine = _pickup(db, account_id, person(portal), listing_id)
        send(db, *mine, body.body)
        mark_read(db, *mine)
        db.commit()
        return view(db, *mine)

    return r
