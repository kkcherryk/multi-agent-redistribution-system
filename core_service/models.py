"""Database models owned by the core data service (the authoritative store for shared records)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, LargeBinary, UniqueConstraint
from sqlalchemy.types import TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class UTCDateTime(TypeDecorator):
    """Stores datetimes as UTC and always returns timezone-aware UTC values.

    SQLite drops tzinfo, which made the API emit naive timestamps that browsers read as *local* time.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


class Base(DeclarativeBase):
    pass


class AccountStatus:
    """Account lifecycle from the spec: applicant -> under review / on hold -> verified or declined.

    * applicant     registered, onboarding not yet submitted
    * under_review  submitted, waiting for the host
    * on_hold       host asked for more information; applicant edits and resubmits
    * verified      approved by the host
    * declined      rejected by the host (the host can still change the decision later)
    """

    APPLICANT = "applicant"
    UNDER_REVIEW = "under_review"
    ON_HOLD = "on_hold"
    VERIFIED = "verified"
    DECLINED = "declined"
    ALL = (APPLICANT, UNDER_REVIEW, ON_HOLD, VERIFIED, DECLINED)
    EDITABLE = (APPLICANT, ON_HOLD)  # the applicant may change profile/documents only in these states


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    role: Mapped[str] = mapped_column(String(20), index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=AccountStatus.UNDER_REVIEW, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class Event(Base):
    """Append-only audit/event log. Later phases feed the host map and the agents from these events."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(60), index=True)
    portal: Mapped[str | None] = mapped_column(String(20), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    subject_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class RestaurantProfile(Base):
    """Module 2 onboarding details. One per restaurant account."""

    __tablename__ = "restaurant_profiles"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    applicant_name: Mapped[str] = mapped_column(String(120))
    restaurant_name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(300))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    licence_number: Mapped[str] = mapped_column(String(60))
    pickup_number: Mapped[str | None] = mapped_column(String(6), unique=True, nullable=True)  # handover_proof.py
    additional_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class NgoProfile(Base):
    """Module 3 onboarding details: the NGO organisation plus its representative (the collecting agent).

    Phase 2 models one representative/agent per NGO account; multiple agents per NGO can be added later.
    Availability is stored separately from verification (Module 5: availability is not proof of verification).
    """

    __tablename__ = "ngo_profiles"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    ngo_name: Mapped[str] = mapped_column(String(120))
    ngo_registration_id: Mapped[str] = mapped_column(String(60))
    representative_name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(300))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    additional_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    available: Mapped[bool] = mapped_column(Boolean, default=False)
    availability_changed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # Meals the NGO needs, counted only on the (Indian) day it was stated - see needs.py
    meals_needed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    meals_needed_on: Mapped[date | None] = mapped_column(Date(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class StoredFile(Base):
    """Bytes of an uploaded file, used only with a hosted database (see files.py)."""

    __tablename__ = "stored_files"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Document(Base):
    """Uploaded photo or verification evidence. File bytes live on disk; only the owner and the host may read them."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(60))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Representative IDs only (see id_check.py): the expiry date read from the picture, and how it was found -
    # "found" (read by the AI), "none" (the ID has no expiry date), "unreadable" (waiting for the host), "host" (set by the host)
    expires_on: Mapped[date | None] = mapped_column(Date(), nullable=True)
    expiry_status: Mapped[str | None] = mapped_column(String(20), nullable=True)


class DocumentEdit(Base):
    """A new file that should replace a document once the host accepts it (see document_edits.py)."""

    __tablename__ = "document_edits"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(60))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(80))
    expires_on: Mapped[date | None] = mapped_column(Date(), nullable=True)
    expiry_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending / accepted / declined
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Review(Base):
    """Host decisions on an application (history kept for audit and appeals)."""

    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decision: Mapped[str] = mapped_column(String(20))
    from_status: Mapped[str] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ListingStatus:
    """Food ticket lifecycle (spec section 5):
    active -> assigned -> collected -> delivered | stored, with exits cancelled, expired, rejected (at inspection)
    and disposed (expired before it could be handed over)."""

    ACTIVE = "active"
    ASSIGNED = "assigned"
    COLLECTED = "collected"
    DELIVERED = "delivered"
    STORED = "stored"
    REJECTED = "rejected"
    DISPOSED = "disposed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    ALL = (ACTIVE, ASSIGNED, COLLECTED, DELIVERED, STORED, REJECTED, DISPOSED, CANCELLED, EXPIRED)
    IN_PROGRESS = (ASSIGNED, COLLECTED)  # the collecting agent is busy with this listing


class AssignmentStatus:
    """Collection assignment (spec section 5): accepted -> en_route -> collected | rejected;
    collected -> delivered | stored | disposed. Released assignments are removed and logged as events."""

    ACCEPTED = "accepted"
    EN_ROUTE = "en_route"
    COLLECTED = "collected"
    REJECTED = "rejected"
    DELIVERED = "delivered"
    STORED = "stored"
    DISPOSED = "disposed"


class FoodListing(Base):
    """Module 6: a surplus-food offer posted by a verified restaurant."""

    __tablename__ = "food_listings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    food_type: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    dietary: Mapped[str] = mapped_column(String(20))  # veg / non_veg / mixed
    quantity: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20))  # portions / kg
    condition: Mapped[str] = mapped_column(String(20))  # fresh / good / fair
    prepared_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    pickup_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Pickup point copied from the restaurant profile when the listing is posted.
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default=ListingStatus.ACTIVE, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class ListingPhoto(Base):
    __tablename__ = "listing_photos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(60))
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ListingNotification(Base):
    """Module 7: an alert sent to a nearby eligible NGO agent about a listing."""

    __tablename__ = "listing_notifications"
    __table_args__ = (UniqueConstraint("listing_id", "agent_id", name="uq_notification_listing_agent"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    distance_km: Mapped[float] = mapped_column(Float)
    seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Assignment(Base):
    """Collector assignment. ``listing_id`` is unique, so the database itself prevents double assignment.
    Phase 3 creates it as ``accepted``; Phase 4 adds en-route / inspection / collected states."""

    __tablename__ = "assignments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), unique=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="accepted", index=True)
    distance_km: Mapped[float] = mapped_column(Float)
    accepted_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    arrived_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)  # restaurant's number entered
    code_fails: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    code_locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Inspection(Base):
    """Module 8: what the collector found at the restaurant. Food counts as collected only once this exists."""

    __tablename__ = "inspections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), unique=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    outcome: Mapped[str] = mapped_column(String(20))  # full / partial / rejected
    listed_quantity: Mapped[float] = mapped_column(Float)
    actual_quantity: Mapped[float] = mapped_column(Float)
    observed_condition: Mapped[str] = mapped_column(String(20))  # fresh / good / fair / spoiled
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Recipient(Base):
    """A recipient organisation an NGO delivers to (orphanage, shelter, old-age home, ...)."""

    __tablename__ = "recipients"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    ngo_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(30))
    address: Mapped[str] = mapped_column(String(300))
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Proof of delivery (receivers.py). code_key is a secret: never send it to any page.
    code_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    code_set_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    code_last_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    code_fails: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    code_locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Handover(Base):
    """Module 9: where collected food went. ``kind`` is delivered (to a recipient), stored (at the NGO),
    distributed (from storage to a recipient) or disposed."""

    __tablename__ = "handovers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[float] = mapped_column(Float)
    recipient_id: Mapped[str | None] = mapped_column(ForeignKey("recipients.id"), nullable=True)
    storage_item_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    received_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    confirmed_by_code: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # the receiver's own code matched
    disputed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)  # "We did not get this"
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class DeliveryPhoto(Base):
    """One of the two photos taken when food is handed over. ``handover_id`` is empty until the delivery is submitted."""

    __tablename__ = "delivery_photos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    handover_id: Mapped[int | None] = mapped_column(ForeignKey("handovers.id", ondelete="CASCADE"), index=True, nullable=True)
    content_type: Mapped[str] = mapped_column(String(60))
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class StorageItem(Base):
    """Food kept at an NGO location for later distribution, with expiry tracking."""

    __tablename__ = "storage_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    ngo_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), unique=True)
    food_type: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(20))
    stored_quantity: Mapped[float] = mapped_column(Float)
    remaining_quantity: Mapped[float] = mapped_column(Float)
    location: Mapped[str] = mapped_column(String(300))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    status: Mapped[str] = mapped_column(String(20), default="in_stock", index=True)  # in_stock/distributed/disposed
    stored_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class AgentLocation(Base):
    """Module 10: an NGO agent's most recent shared position (one row per agent)."""

    __tablename__ = "agent_locations"

    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class LocationPing(Base):
    """Movement trail, recorded only while the agent is working on a pickup (operational purpose only)."""

    __tablename__ = "location_pings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


# ---------------------------------------------------------------- Phase 6: multi-agent layer (Module 11)

class AgentMessage(Base):
    """Message-bus record: what each backend agent observed, asked another agent, or decided (audit trail)."""

    __tablename__ = "agent_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sender: Mapped[str] = mapped_column(String(60), index=True)
    recipient: Mapped[str] = mapped_column(String(60), index=True)  # agent name, "host", "broadcast" or an account id
    topic: Mapped[str] = mapped_column(String(60), index=True)
    listing_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class AgentRecommendation(Base):
    """Logistics agent's ranked collector suggestions for a listing (advisory; first accept still wins)."""

    __tablename__ = "agent_recommendations"
    __table_args__ = (UniqueConstraint("listing_id", "agent_id", name="uq_recommendation_listing_agent"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    rank: Mapped[int] = mapped_column(Integer)
    distance_km: Mapped[float] = mapped_column(Float)
    eta_minutes: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ListingEscalation(Base):
    """Backup agent's escalation state for food at risk of not being collected."""

    __tablename__ = "listing_escalations"

    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), primary_key=True)
    stage: Mapped[str] = mapped_column(String(30))  # widened / backup_requested / needs_host / resolved
    reason: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class BackupVolunteer(Base):
    """An NGO that opted in to backup collections: collect at-risk food and store it at its location."""

    __tablename__ = "backup_volunteers"

    agent_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    max_distance_km: Mapped[float] = mapped_column(Float, default=10.0)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class BackupRequest(Base):
    """A backup collection offered to one volunteer: offered -> accepted | declined | timed_out | cancelled."""

    __tablename__ = "backup_requests"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    volunteer_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="offered", index=True)
    distance_km: Mapped[float] = mapped_column(Float)
    eta_minutes: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    responded_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


# ---------------------------------------------------------------- Phase 7: trust assessment (Module 12)

class TrustNote(Base):
    """A host's note on an account's trust record (review actions are recorded, never automatic)."""

    __tablename__ = "trust_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


# ---------------------------------------------------------------- Phase 9: host-controlled settings

class DispatchPolicy(Base):
    __tablename__ = "dispatch_policy"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy: Mapped[dict] = mapped_column(JSON)


class AppSetting(Base):
    """Small key/value settings the host controls (e.g. learned dispatch on/off)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
    updated_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------- Phase 10: notifications

class AiSuggestion(Base):
    """A suggestion from the AI Coordinator (LangGraph + Groq). It waits for the host: pending -> approved | dismissed
    | outdated. The steps the model took are kept so the host can see how it decided."""

    __tablename__ = "ai_suggestions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(20))   # alert_ngo / request_backup / escalate / wait
    ngo_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str] = mapped_column(String(500))
    steps: Mapped[list] = mapped_column(JSON, default=list)
    model: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class HelpTicket(Base):
    """A Help request from an NGO or restaurant (vehicle broke down, running late, NGO did not come...).
    open -> resolved. The host closes it with an action: find another NGO, cancel the order, or just a note."""

    __tablename__ = "help_tickets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    raised_by: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))                  # ngo / restaurant
    listing_id: Mapped[str | None] = mapped_column(ForeignKey("food_listings.id", ondelete="SET NULL"),
                                                   nullable=True, index=True)
    issue: Mapped[str] = mapped_column(String(40))                 # code from help.ISSUES
    details: Mapped[str | None] = mapped_column(String(500), nullable=True)
    request: Mapped[str] = mapped_column(String(20))               # late / cant_come / need_help
    delay_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    resolution: Mapped[str | None] = mapped_column(String(40), nullable=True)   # find_ngo / cancel / resolved
    host_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


class PushSubscription(Base):
    """A phone or browser that asked for alerts (Web Push). The address and keys come from the browser."""

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(600), unique=True)
    p256dh: Mapped[str] = mapped_column(String(120))
    auth: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Notification(Base):
    """An in-app message for one account (shown under the bell in that account's portal)."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str | None] = mapped_column(String(500), nullable=True)
    listing_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class PickupMessage(Base):
    """One chat message between the restaurant and the NGO on a pickup (pickup_chat.py)."""

    __tablename__ = "pickup_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    listing_id: Mapped[str] = mapped_column(ForeignKey("food_listings.id", ondelete="CASCADE"), index=True)
    assignment_id: Mapped[str] = mapped_column(String(32), index=True)  # no key: a given-back assignment is deleted
    sender_id: Mapped[str] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column(String(500))
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class TrustBalance(Base):
    __tablename__ = "trust_balances"
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    opening: Mapped[float] = mapped_column(Float, default=50)
    score: Mapped[float] = mapped_column(Float, default=50)
    streak: Mapped[int] = mapped_column(Integer, default=0)


class TrustOutcome(Base):
    """One effective decision per participant, including assignments removed on release."""
    __tablename__ = "trust_outcomes"
    __table_args__ = (UniqueConstraint("account_id", "assignment_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    listing_id: Mapped[str] = mapped_column(String(32), index=True)
    assignment_id: Mapped[str | None] = mapped_column(String(32), index=True)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime())
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    stage: Mapped[str] = mapped_column(String(40), default="accepted")
    decision: Mapped[str] = mapped_column(String(40), default="neutral")
    eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    excused_decision: Mapped[str | None] = mapped_column(String(40))
    duplicate: Mapped[bool] = mapped_column(Boolean, default=False)
    late_minutes: Mapped[float] = mapped_column(Float, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    evidence: Mapped[str] = mapped_column(Text, default="")
    reviewer: Mapped[str | None] = mapped_column(String(32), nullable=True)
    explanation: Mapped[str] = mapped_column(Text, default="")
    points: Mapped[float] = mapped_column(Float, default=0)
    bonus: Mapped[float] = mapped_column(Float, default=0)


class TrustChange(Base):
    __tablename__ = "trust_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))
    listing_id: Mapped[str] = mapped_column(String(32))
    assignment_id: Mapped[str | None] = mapped_column(String(32))
    previous: Mapped[float] = mapped_column(Float)
    delta: Mapped[float] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text)
    responsible: Mapped[str] = mapped_column(String(16))
    reviewer: Mapped[str | None] = mapped_column(String(32), nullable=True)
    streak: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class TrustReview(Base):
    __tablename__ = "trust_reviews"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    outcome_id: Mapped[int] = mapped_column(ForeignKey("trust_outcomes.id"))
    reviewer: Mapped[str] = mapped_column(String(32))
    decision: Mapped[str] = mapped_column(String(40))
    explanation: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
