"""Phase 10: privacy and data-retention rules.

* Retention: personal operational data is kept only as long as it is useful (see ``RETENTION_DAYS``). A small
  housekeeping agent deletes older records once an hour; the host can also run it from the Privacy tab.
* Export: the host can download everything the system holds about one account (a data-subject request).
* Erasure: the host can erase a restaurant or NGO account. Personal details, documents, locations and
  notifications are removed; food records stay (anonymised) so totals and trust history remain correct.
"""
from __future__ import annotations

import secrets
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from shared.security import hash_password

from . import files
from .agents.runtime import Agent
from .handover_proof import erase_photos, purge_photos
from .models import (Account, AccountStatus, AgentLocation, AgentMessage, Assignment, AssignmentStatus,
                     BackupVolunteer, DeliveryPhoto, Document, DocumentEdit, Event, FoodListing, ListingStatus, LocationPing, NgoProfile,
                     HelpTicket, Notification, PickupMessage, PushSubscription, Recipient, RestaurantProfile, Review, StorageItem, TrustChange, TrustNote, utcnow)
from .onboarding import profile_dict
from .schemas import AccountOut

RETENTION_DAYS = {
    "location_pings": 7,          # movement trail of a pickup
    "stale_locations": 1,         # last known position of an agent who stopped sharing
    "read_notifications": 30,
    "unread_notifications": 90,
    "pickup_messages": 30,        # restaurant-NGO chat on a pickup
    "delivery_photos": 90,        # the two photos taken at each delivery
    "agent_messages": 90,         # agent-to-agent audit trail
    "sign_in_events": 90,         # auth.login / auth.failed
}
RULES = [
    "Phone numbers are shared only between the restaurant and the NGO agent on a pickup, and only while that "
    "pickup is in progress. The host always sees them.",
    "The restaurant and the NGO on a pickup see each other's trust score and can chat while it is in progress. Only "
    "they can read the chat; it is deleted after 30 days. An account's own messages are part of its data export.",
    "Each delivery has two photos. Only the restaurant and the NGO of that food, and the host, can see them; they are "
    "deleted after 90 days.",
    "An exact restaurant address is shown to NGO agents only for food they are allowed to see (nearby, verified).",
    "Live location is shared only while the agent is available or on a pickup, and stops when they go off duty.",
    "Failed sign-ins record only the email domain, never the full address or the password.",
    "Uploaded documents are readable only by their owner and the host. The one exception: an NGO "
    "representative's ID picture is sent to Groq's AI once, only to read its expiry date. Food photos are also "
    "shown to Groq's AI once, only to check that they show food.",
    "Phone alerts are optional. They travel through the browser maker's own push service (Google, Mozilla, "
    "Microsoft or Apple), encrypted so that service cannot read them, and stop when the person signs out.",
    "A receiving place opens its own page with a private link. The page shows its delivery code and the deliveries "
    "recorded there in the last 30 days; NGOs never see the link.",
]

def photo_folder(upload_dir: Path | None) -> Path:
    from shared.config import DATA_DIR
    return Path(upload_dir or DATA_DIR / "uploads") / "delivery"


ACTIVE_JOBS = (AssignmentStatus.ACCEPTED, AssignmentStatus.EN_ROUTE, AssignmentStatus.COLLECTED)


def purge(db: Session, upload_dir: Path | None = None) -> dict:
    """Delete records older than their retention period. Returns how many rows went from each table."""
    now = utcnow()
    days = lambda k: now - timedelta(days=RETENTION_DAYS[k])  # noqa: E731
    out = {
        "location_pings": db.execute(delete(LocationPing).where(LocationPing.created_at < days("location_pings"))),
        "stale_locations": db.execute(delete(AgentLocation).where(AgentLocation.updated_at < days("stale_locations"))),
        "read_notifications": db.execute(delete(Notification).where(
            Notification.read_at.is_not(None), Notification.created_at < days("read_notifications"))),
        "unread_notifications": db.execute(delete(Notification).where(
            Notification.read_at.is_(None), Notification.created_at < days("unread_notifications"))),
        "pickup_messages": db.execute(delete(PickupMessage).where(PickupMessage.created_at < days("pickup_messages"))),
        "agent_messages": db.execute(delete(AgentMessage).where(AgentMessage.created_at < days("agent_messages"))),
        "sign_in_events": db.execute(delete(Event).where(Event.type.in_(("auth.login", "auth.failed")),
                                                         Event.created_at < days("sign_in_events"))),
    }
    counts = {k: v.rowcount or 0 for k, v in out.items()}
    counts["delivery_photos"] = purge_photos(db, photo_folder(upload_dir), days("delivery_photos"))
    return counts


class HousekeepingAgent(Agent):
    """Runs the retention rules once an hour."""

    name = "housekeeping"
    description = ("Deletes old location trails, notifications, sign-in records and agent messages (retention rules) "
                   "and reminds NGOs whose ID expires within a week.")
    EVERY = timedelta(hours=1)

    def __init__(self, upload_dir: Path | None = None) -> None:
        super().__init__()
        self.upload_dir = upload_dir
        self.last_purge = None
        self.last_result: dict | None = None

    def tick(self, db: Session) -> None:
        if self.last_purge is None or utcnow() - self.last_purge >= self.EVERY:
            self.last_result = purge(db, self.upload_dir)
            from .id_check import send_reminders
            self.last_result["id_reminders"] = send_reminders(db)
            self.last_purge = utcnow()


# ---------------------------------------------------------------- export & erasure

def _rows(objs) -> list[dict]:
    out = []
    for o in objs:
        out.append({c.name: getattr(o, c.name) for c in o.__table__.columns
                    if c.name not in ("password_hash", "code_key", "endpoint", "p256dh", "auth")})
    return out


def export_account(db: Session, account: Account) -> dict:
    aid = account.id
    profile_model = {"restaurant": RestaurantProfile, "ngo": NgoProfile}.get(account.role)
    profile = db.get(profile_model, aid) if profile_model else None
    data = {
        "exported_at": utcnow(),
        "account": AccountOut.model_validate(account).model_dump(),
        "profile": profile_dict(profile) if profile else None,
        "documents": [{k: v for k, v in d.items() if k != "storage_key"}
                      for d in _rows(db.scalars(select(Document).where(Document.account_id == aid)))],
        "document_changes": [{k: v for k, v in d.items() if k != "storage_key"}
                             for d in _rows(db.scalars(select(DocumentEdit).where(DocumentEdit.account_id == aid)))],
        "reviews": _rows(db.scalars(select(Review).where(Review.account_id == aid))),
        "trust_changes": _rows(db.scalars(select(TrustChange).where(TrustChange.account_id == aid))),
        "trust_notes": _rows(db.scalars(select(TrustNote).where(TrustNote.account_id == aid))),
        "notifications": _rows(db.scalars(select(Notification).where(Notification.account_id == aid))),
        "phones_with_alerts": _rows(db.scalars(select(PushSubscription).where(PushSubscription.account_id == aid))),
        "pickup_messages_sent": _rows(db.scalars(select(PickupMessage).where(PickupMessage.sender_id == aid))),
        "help_tickets": _rows(db.scalars(select(HelpTicket).where(HelpTicket.raised_by == aid))),
        "events": _rows(db.scalars(select(Event).where(or_(Event.actor_id == aid, Event.subject_id == aid))
                                   .order_by(Event.id).limit(2000))),
    }
    if account.role == "restaurant":
        data["pickup_number"] = profile.pickup_number if profile else None
        data["food_listings"] = _rows(db.scalars(select(FoodListing).where(FoodListing.restaurant_id == aid)))
    if account.role == "ngo":
        data["pickups"] = _rows(db.scalars(select(Assignment).where(Assignment.agent_id == aid)))
        data["delivery_photos"] = [{k: v for k, v in p.items() if k != "storage_key"} for p in
                                   _rows(db.scalars(select(DeliveryPhoto).where(DeliveryPhoto.agent_id == aid)))]
        data["recipients"] = _rows(db.scalars(select(Recipient).where(Recipient.ngo_id == aid)))
        data["storage"] = _rows(db.scalars(select(StorageItem).where(StorageItem.ngo_id == aid)))
        loc = db.get(AgentLocation, aid)
        data["current_location"] = _rows([loc])[0] if loc else None
        data["location_pings"] = _rows(db.scalars(select(LocationPing).where(LocationPing.agent_id == aid)))
    return data


def erase_account(db: Session, account: Account, *, upload_dir: Path, host_id: str | None) -> None:
    if account.role not in ("restaurant", "ngo"):
        raise HTTPException(status_code=422, detail="only restaurant and NGO accounts can be erased here")
    if account.email.endswith("@erased.invalid"):
        raise HTTPException(status_code=409, detail="this account is already erased")
    aid = account.id
    busy = (db.scalar(select(FoodListing.id).where(
                FoodListing.restaurant_id == aid,
                FoodListing.status.in_((ListingStatus.ACTIVE, *ListingStatus.IN_PROGRESS))).limit(1))
            or db.scalar(select(Assignment.id).where(Assignment.agent_id == aid,
                                                     Assignment.status.in_(ACTIVE_JOBS)).limit(1))
            or db.scalar(select(StorageItem.id).where(StorageItem.ngo_id == aid,
                                                      StorageItem.status == "in_stock").limit(1)))
    if busy:
        raise HTTPException(status_code=409, detail="finish or cancel this account's open food, pickups and stored "
                                                    "food before erasing it")
    for doc in db.scalars(select(Document).where(Document.account_id == aid)):
        files.remove(db, upload_dir, doc.storage_key)
    for edit in db.scalars(select(DocumentEdit).where(DocumentEdit.account_id == aid)):
        files.remove(db, upload_dir, edit.storage_key)
    erase_photos(db, photo_folder(upload_dir), aid)
    for model, col in ((Document, Document.account_id), (DocumentEdit, DocumentEdit.account_id), (AgentLocation, AgentLocation.agent_id),
                       (LocationPing, LocationPing.agent_id), (Notification, Notification.account_id),
                       (BackupVolunteer, BackupVolunteer.agent_id), (TrustNote, TrustNote.account_id),
                       (HelpTicket, HelpTicket.raised_by), (PickupMessage, PickupMessage.sender_id),
                       (PushSubscription, PushSubscription.account_id)):
        db.execute(delete(model).where(col == aid))
    rp = db.get(RestaurantProfile, aid)
    if rp:
        rp.applicant_name, rp.licence_number, rp.additional_info = "Erased", "erased", None
        rp.pickup_number = None
    np_ = db.get(NgoProfile, aid)
    if np_:
        np_.representative_name, np_.ngo_registration_id, np_.additional_info, np_.available = \
            "Erased", "erased", None, False
    for rec in db.scalars(select(Recipient).where(Recipient.ngo_id == aid)):
        rec.contact_phone = None
        rec.code_key = None  # the receiver's private link stops working
    account.email = f"erased-{aid}@erased.invalid"
    account.display_name = "Erased account"
    account.phone = None
    account.password_hash = hash_password(secrets.token_urlsafe(32))  # nobody knows it: sign-in is impossible
    account.status = AccountStatus.DECLINED
    from .accounts import record_event
    record_event(db, "account.erased", portal="admin", actor_id=host_id, subject_id=aid)


class EraseIn(BaseModel):
    confirm: str = Field(max_length=20)       # must be "ERASE"
    host_id: str | None = Field(default=None, max_length=32)


def build_router(*, get_db, require_admin, upload_dir: Path) -> APIRouter:
    r = APIRouter(prefix="/internal/privacy")

    def account_or_404(db: Session, account_id: str) -> Account:
        acc = db.get(Account, account_id)
        if acc is None:
            raise HTTPException(status_code=404, detail="account not found")
        return acc

    @r.get("")
    def policy(_: str = Depends(require_admin)):
        return {"retention_days": RETENTION_DAYS, "rules": RULES}

    @r.post("/purge")
    def run_purge(_: str = Depends(require_admin), db: Session = Depends(get_db)):
        result = purge(db, upload_dir)
        db.commit()
        return {"deleted": result}

    @r.get("/accounts/{account_id}/export")
    def export(account_id: str, _: str = Depends(require_admin), db: Session = Depends(get_db)):
        return export_account(db, account_or_404(db, account_id))

    @r.post("/accounts/{account_id}/erase")
    def erase(account_id: str, body: EraseIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
        if body.confirm != "ERASE":
            raise HTTPException(status_code=422, detail='type ERASE to confirm')
        erase_account(db, account_or_404(db, account_id), upload_dir=upload_dir, host_id=body.host_id)
        db.commit()
        return {"erased": True}

    return r
