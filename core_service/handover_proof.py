"""Proof at both ends of a pickup.

* At the restaurant: every restaurant has its own permanent 6-digit number. The restaurant sees it on a food item once
  an NGO has accepted it, and tells it to the person who comes. The NGO must enter it before it can check or collect
  the food. Five wrong numbers lock that pickup for 15 minutes.
* At the destination: a delivery is recorded only with two photos. The NGO sends them first; the delivery then takes
  them. Only the restaurant and NGO of that food, and the host, can see them.
"""
from __future__ import annotations

import hmac
import secrets
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import files
from .accounts import record_event
from .models import (Account, Assignment, AssignmentStatus, DeliveryPhoto, FoodListing, Handover, RestaurantProfile,
                     new_id, utcnow)
from .onboarding import IMAGE_TYPES, MAX_UPLOAD_BYTES, RuleError, sniff_content_type

MAX_WRONG = 5
LOCK = timedelta(minutes=15)
PHOTOS = 2


# ---------------------------------------------------------------- the restaurant's number

def new_number(taken) -> str:
    """A 6-digit number no other restaurant has. ``taken(number)`` tells whether it is in use."""
    while True:
        number = str(secrets.randbelow(900_000) + 100_000)
        if not taken(number):
            return number


def ensure_number(db: Session, restaurant_id: str) -> str | None:
    """The restaurant's permanent number, made the first time it is needed and never changed after that."""
    profile = db.get(RestaurantProfile, restaurant_id)
    if profile is None:
        return None
    if not profile.pickup_number:
        profile.pickup_number = new_number(lambda n: db.scalar(
            select(RestaurantProfile.account_id).where(RestaurantProfile.pickup_number == n)) is not None)
        db.flush()
    return profile.pickup_number


def arrive(db: Session, agent: Account, listing_id: str, number: str | None) -> Assignment:
    """The NGO is at the restaurant and enters the number the restaurant told them."""
    from .fulfilment import _assignment_for, _not_expired, _require
    listing, a = _assignment_for(db, agent, listing_id)
    _require(a, AssignmentStatus.ACCEPTED, AssignmentStatus.EN_ROUTE, action="enter the restaurant's number")
    if a.arrived_at is not None:
        return a
    _not_expired(listing, "collected")
    now = utcnow()
    if a.code_locked_until and a.code_locked_until > now:
        raise RuleError("too many wrong numbers - try again in 15 minutes", 429)
    digits = "".join(c for c in (number or "") if c in "0123456789")
    if len(digits) != 6:
        raise RuleError("ask the restaurant for their 6-digit number", 422)
    if hmac.compare_digest(ensure_number(db, listing.restaurant_id) or "", digits):
        a.arrived_at, a.code_fails, a.code_locked_until = now, 0, None
        record_event(db, "pickup.arrived", portal="ngo", actor_id=agent.id, subject_id=listing.id)
        db.flush()
        return a
    db.execute(update(Assignment).where(Assignment.id == a.id).values(code_fails=Assignment.code_fails + 1))
    db.refresh(a)
    if a.code_fails >= MAX_WRONG:
        a.code_fails, a.code_locked_until = 0, now + LOCK
        record_event(db, "pickup.number_locked", portal="ngo", actor_id=agent.id, subject_id=listing.id)
    db.commit()  # the count must survive the error below
    raise RuleError("that number is not right - ask the restaurant to read it out again", 422)


# ---------------------------------------------------------------- two photos of the delivery

def _drop(db: Session, folder: Path, photos) -> int:
    n = 0
    for p in list(photos):
        files.remove(db, folder, p.storage_key)
        db.delete(p)
        n += 1
    db.flush()
    return n


def _waiting(listing_id: str, agent_id: str):
    return select(DeliveryPhoto).where(DeliveryPhoto.listing_id == listing_id, DeliveryPhoto.agent_id == agent_id,
                                       DeliveryPhoto.handover_id.is_(None))


def save_photos(db: Session, agent: Account, listing_id: str, blobs: list[bytes], folder: Path) -> int:
    """Keep the two photos until the delivery is submitted. Sending them again replaces the earlier ones."""
    from .fulfilment import _assignment_for, _require
    listing, a = _assignment_for(db, agent, listing_id)
    _require(a, AssignmentStatus.COLLECTED, AssignmentStatus.STORED, action="add delivery photos")
    if len(blobs) != PHOTOS:
        raise RuleError("take 2 photos of the delivery", 422)
    kinds = []
    for blob in blobs:
        if len(blob) > MAX_UPLOAD_BYTES:
            raise RuleError("the photo is larger than 5 MB", 413)
        kinds.append(sniff_content_type(blob) if blob else None)
        if kinds[-1] not in IMAGE_TYPES:
            raise RuleError("the delivery photos must be JPEG, PNG or WEBP images", 415)
    if blobs[0] == blobs[1]:
        raise RuleError("both photos are the same - take 2 different photos", 422)
    _drop(db, folder, db.scalars(_waiting(listing.id, agent.id)))
    for blob, kind in zip(blobs, kinds):
        key = new_id()
        files.save(db, folder, key, blob)
        db.add(DeliveryPhoto(listing_id=listing.id, agent_id=agent.id, content_type=kind, size_bytes=len(blob),
                             storage_key=key))
    db.flush()
    return len(blobs)


def attach_photos(db: Session, handover: Handover) -> None:
    """Give the waiting photos to this delivery. Without two of them the delivery is refused."""
    waiting = list(db.scalars(_waiting(handover.listing_id, handover.agent_id)))
    if len(waiting) != PHOTOS:
        raise RuleError("take 2 photos of the delivery before you submit it", 422)
    for p in waiting:
        p.handover_id = handover.id
    db.flush()


def photo_ids(db: Session, handover_id: int) -> list[str]:
    return list(db.scalars(select(DeliveryPhoto.id).where(DeliveryPhoto.handover_id == handover_id)
                           .order_by(DeliveryPhoto.created_at, DeliveryPhoto.id)))


def purge_photos(db: Session, folder: Path, older_than) -> int:
    """Old delivery photos, and photos sent more than a day ago for a delivery that was never submitted."""
    return _drop(db, folder, db.scalars(select(DeliveryPhoto).where(
        (DeliveryPhoto.created_at < older_than)
        | (DeliveryPhoto.handover_id.is_(None) & (DeliveryPhoto.created_at < utcnow() - timedelta(days=1))))))


def erase_photos(db: Session, folder: Path, agent_id: str) -> int:
    return _drop(db, folder, db.scalars(select(DeliveryPhoto).where(DeliveryPhoto.agent_id == agent_id)))


# ---------------------------------------------------------------- routes

def build_router(*, get_db, caller_portal, folder: Path) -> APIRouter:
    r = APIRouter(prefix="/internal")

    @r.post("/listings/{listing_id}/delivery-photos", status_code=201)
    async def add(listing_id: str, agent_id: str = Query(...), photos: list[UploadFile] = File(...),
                  portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        agent = db.get(Account, agent_id)
        if portal != "ngo" or agent is None or agent.role != "ngo":
            raise HTTPException(status_code=403, detail="this action belongs to the NGO portal")
        blobs = [await p.read(MAX_UPLOAD_BYTES + 1) for p in photos[:PHOTOS + 1]]
        n = save_photos(db, agent, listing_id, blobs, folder)
        db.commit()
        return {"photos": n}

    @r.get("/listings/{listing_id}/delivery-photos/{photo_id}")
    def view(listing_id: str, photo_id: str, viewer_id: str | None = Query(default=None),
             portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        p = db.get(DeliveryPhoto, photo_id)
        listing = db.get(FoodListing, listing_id)
        allowed = p is not None and listing is not None and p.listing_id == listing.id and p.handover_id is not None and (
            portal == "admin" or (portal == "restaurant" and viewer_id == listing.restaurant_id)
            or (portal == "ngo" and viewer_id == p.agent_id))
        data = files.load(db, folder, p.storage_key) if allowed else None
        if data is None:
            raise HTTPException(status_code=404, detail="photo not found")
        return Response(data, media_type=p.content_type,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})

    return r
