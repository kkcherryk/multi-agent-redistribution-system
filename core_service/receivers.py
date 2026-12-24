"""Proof of delivery: a changing 6-digit code only the receiving place can show.

The host gives each receiving place (orphanage, shelter, ...) its own private link. The page behind it shows a code
that changes every minute. The NGO types or scans that code when it hands the food over, so it cannot record a
delivery without someone at the receiving place. The NGO never sees the link, only that a code is needed.

* The link holds a random token. Only its hash is stored, so a lost link cannot be read back - only replaced.
* A code works once, and for about three minutes. Five wrong codes lock that receiver's code for 15 minutes.
* The receiver's page also lists what NGOs say they delivered there, with a "We did not get this" button.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .accounts import record_event
from .models import Account, FoodListing, Handover, Recipient, utcnow
from .onboarding import RuleError

STEP_SECONDS = 60
STEPS_BACK, STEPS_AHEAD = 2, 1     # clocks differ a little and typing takes time
MAX_WRONG = 5
LOCK = timedelta(minutes=15)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _step(now=None) -> int:
    return int((now or utcnow()).timestamp()) // STEP_SECONDS


def code_at(key: str, step: int) -> str:
    digest = hmac.new(key.encode(), f"handover:{step}".encode(), hashlib.sha256).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 1_000_000:06d}"


def new_link(db: Session, recipient: Recipient, host_id: str | None) -> str:
    """Switch the code on (or replace a lost link; the old one stops working at once). Returns the token once."""
    token = secrets.token_urlsafe(24)
    recipient.code_key, recipient.code_set_at = _hash(token), utcnow()
    recipient.code_last_step, recipient.code_fails, recipient.code_locked_until = None, 0, None
    record_event(db, "receiver.link_created", portal="admin", actor_id=host_id, subject_id=recipient.id)
    return token


def check_code(db: Session, recipient: Recipient, code: str | None) -> bool:
    """True = proven by code, False = this receiver has no code yet. Raises when a code is needed but not right."""
    key = recipient.code_key
    if not key:
        return False
    now = utcnow()
    if recipient.code_locked_until and recipient.code_locked_until > now:
        raise RuleError("too many wrong codes - try again in 15 minutes", 429)
    digits = "".join(c for c in (code or "") if c.isdigit())
    if len(digits) != 6:
        raise RuleError("ask the receiver for the 6-digit code on their phone", 422)
    current = _step(now)
    for step in range(current - STEPS_BACK, current + STEPS_AHEAD + 1):
        if not hmac.compare_digest(code_at(key, step), digits):
            continue
        # compare-and-set, so the same code can never confirm two deliveries
        used = db.execute(update(Recipient).where(
            Recipient.id == recipient.id, Recipient.code_key == key,
            or_(Recipient.code_last_step.is_(None), Recipient.code_last_step < step))
            .values(code_last_step=step, code_fails=0, code_locked_until=None)).rowcount
        if used != 1:
            raise RuleError("this code was already used - wait for the next one on the receiver's phone", 409)
        return True
    db.execute(update(Recipient).where(Recipient.id == recipient.id).values(code_fails=Recipient.code_fails + 1))
    db.refresh(recipient)
    if recipient.code_fails >= MAX_WRONG:
        recipient.code_fails, recipient.code_locked_until = 0, now + LOCK
        record_event(db, "receiver.code_locked", portal="ngo", actor_id=recipient.ngo_id, subject_id=recipient.id)
    db.commit()  # the count must survive the error below
    raise RuleError("that code is not right - check the code on the receiver's phone", 422)


# ---------------------------------------------------------------- the receiver's own page

def _by_token(db: Session, token: str) -> Recipient:
    r = db.scalar(select(Recipient).where(Recipient.code_key == _hash(token)))
    if r is None:
        raise HTTPException(status_code=404, detail="this link no longer works - ask the project team for a new one")
    return r


def receiver_page(db: Session, r: Recipient) -> dict:
    now = utcnow()
    ngo = db.get(Account, r.ngo_id)
    rows = db.execute(select(Handover, FoodListing).join(FoodListing, FoodListing.id == Handover.listing_id)
                      .where(Handover.recipient_id == r.id, Handover.kind.in_(("delivered", "distributed")),
                             Handover.created_at >= now - timedelta(days=30))
                      .order_by(Handover.id.desc()).limit(20))
    return {"receiver": r.name, "ngo": ngo.display_name if ngo else None, "code": code_at(r.code_key, _step(now)),
            "seconds_left": STEP_SECONDS - int(now.timestamp()) % STEP_SECONDS,
            "deliveries": [{"id": h.id, "food_type": f.food_type, "quantity": h.quantity, "unit": f.unit,
                            "received_by": h.received_by, "confirmed": bool(h.confirmed_by_code),
                            "disputed": h.disputed_at is not None, "created_at": h.created_at} for h, f in rows]}


def dispute(db: Session, r: Recipient, handover_id: int) -> None:
    h = db.get(Handover, handover_id)
    if h is None or h.recipient_id != r.id:
        raise HTTPException(status_code=404, detail="delivery not found")
    if h.disputed_at is not None:
        return
    h.disputed_at = utcnow()
    record_event(db, "handover.disputed", actor_id=None, subject_id=h.listing_id, handover_id=h.id,
                 receiver=r.name, ngo_id=r.ngo_id)
    from .notifications import notify_hosts
    listing, ngo = db.get(FoodListing, h.listing_id), db.get(Account, r.ngo_id)
    notify_hosts(db, "handover_disputed", "A receiver says food did not arrive",
                 f"{r.name}: {listing.food_type} ({h.quantity:g} {listing.unit}) recorded by "
                 f"{ngo.display_name if ngo else 'an NGO'}.", h.listing_id)


class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=80)


class DisputeIn(TokenIn):
    handover_id: int


def build_router(*, get_db, require_admin) -> APIRouter:
    r = APIRouter()

    # The token is the only key to these two routes. It is sent in the body, so it never lands in address logs.
    @r.post("/public/receiver")
    def page(body: TokenIn, db: Session = Depends(get_db)):
        return receiver_page(db, _by_token(db, body.token))

    @r.post("/public/receiver/dispute")
    def report(body: DisputeIn, db: Session = Depends(get_db)):
        rec = _by_token(db, body.token)
        dispute(db, rec, body.handover_id)
        db.commit()
        return receiver_page(db, rec)

    @r.get("/internal/receivers")
    def receivers(_: str = Depends(require_admin), db: Session = Depends(get_db)):
        out = []
        for rec in db.scalars(select(Recipient).order_by(Recipient.name)):
            ngo = db.get(Account, rec.ngo_id)
            if ngo is None or ngo.email.endswith("@erased.invalid"):
                continue
            given = list(db.scalars(select(Handover).where(Handover.recipient_id == rec.id)))
            out.append({"id": rec.id, "name": rec.name, "kind": rec.kind, "address": rec.address,
                        "contact_phone": rec.contact_phone, "ngo_name": ngo.display_name,
                        "code_on": rec.code_key is not None, "code_set_at": rec.code_set_at,
                        "locked": bool(rec.code_locked_until and rec.code_locked_until > utcnow()),
                        "deliveries": len(given), "confirmed": sum(1 for h in given if h.confirmed_by_code),
                        "disputed": sum(1 for h in given if h.disputed_at)})
        return out

    @r.post("/internal/receivers/{recipient_id}/link")
    def link(recipient_id: str, host_id: str | None = Query(default=None), _: str = Depends(require_admin),
             db: Session = Depends(get_db)):
        rec = db.get(Recipient, recipient_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="receiver not found")
        token = new_link(db, rec, host_id)
        db.commit()
        return {"token": token, "name": rec.name}

    return r
