"""Help requests ("Help" button, top right of the NGO and restaurant portals).

An NGO or restaurant picks a ready-made issue (or "Other" with a reason) and what it needs:

* NGO, ``late``       - the restaurant is told the new arrival time; the pickup stays with the NGO.
* NGO, ``cant_come``  - the pickup is given back at once, nearby NGOs are alerted again and the Backup agent
                        widens the search to 10 km and asks a backup collector (the usual give-back rules apply).
* ``need_help``       - the support team (the host) is told; nothing changes on its own.
* restaurant, ``cancel`` - asks the host to cancel the order.

Every request becomes a ticket for the host, who closes it with: find another NGO, cancel the order, or a note.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.config import PORTAL_ROLE

from . import fulfilment, listings
from .accounts import record_event
from .models import Account, Assignment, AssignmentStatus, FoodListing, HelpTicket, ListingStatus, utcnow
from .notifications import notify, notify_hosts
from .onboarding import RuleError

# code -> (label, suggested request)
ISSUES = {
    "ngo": {
        "vehicle_breakdown": ("Vehicle broke down", "cant_come"),
        "traffic": ("Stuck in traffic or running late", "late"),
        "cant_find_place": ("Can't find the restaurant", "need_help"),
        "restaurant_closed": ("Restaurant closed or no one there", "need_help"),
        "food_not_ready": ("Food is not ready yet", "late"),
        "food_not_as_listed": ("Food or quantity not as listed", "need_help"),
        "other": ("Other", "need_help"),
    },
    "restaurant": {
        "ngo_not_arrived": ("NGO hasn't arrived", "need_help"),
        "cant_reach_collector": ("Can't reach the collector", "need_help"),
        "wrong_person": ("Someone else came to collect", "need_help"),
        "food_unavailable": ("Food is no longer available", "cancel"),
        "other": ("Other", "need_help"),
    },
}
REQUESTS = {"ngo": ("late", "cant_come", "need_help"), "restaurant": ("need_help", "cancel")}
REQUEST_LABEL = {"late": "Running late", "cant_come": "Can't come - find another NGO",
                 "need_help": "Needs help from the team", "cancel": "Asks to cancel the order"}
HOST_ACTIONS = ("find_ngo", "cancel", "resolved")
DELAYS = (10, 15, 30, 45, 60, 90)
MAX_OPEN_PER_ACCOUNT = 5
NOT_COLLECTED = (AssignmentStatus.ACCEPTED, AssignmentStatus.EN_ROUTE)


def _label(role: str, issue: str) -> str:
    return ISSUES.get(role, {}).get(issue, (issue, ""))[0]


def _food(listing: FoodListing | None) -> str:
    return f"{listing.food_type} ({listing.quantity:g} {listing.unit})" if listing else "no order chosen"


def _assignment(db: Session, listing_id: str) -> Assignment | None:
    return db.scalar(select(Assignment).where(Assignment.listing_id == listing_id))


def orders_for(db: Session, account: Account) -> list[dict]:
    """The orders this account can ask for help about: food not yet collected (and, for NGOs, food in hand)."""
    if account.role == "restaurant":
        q = (select(FoodListing).where(FoodListing.restaurant_id == account.id,
                                       FoodListing.status.in_((ListingStatus.ACTIVE, *ListingStatus.IN_PROGRESS)))
             .order_by(FoodListing.created_at.desc()))
        rows = [(x, _assignment(db, x.id)) for x in db.scalars(q)]
    else:
        q = (select(FoodListing, Assignment).join(Assignment, Assignment.listing_id == FoodListing.id)
             .where(Assignment.agent_id == account.id, Assignment.status.in_((*NOT_COLLECTED, AssignmentStatus.COLLECTED)))
             .order_by(Assignment.accepted_at.desc()))
        rows = list(db.execute(q).tuples())
    out = []
    for listing, a in rows:
        other = db.get(Account, a.agent_id if account.role == "restaurant" else listing.restaurant_id) if a else None
        out.append({"listing_id": listing.id, "food": _food(listing), "status": listing.status,
                    "pickup_status": a.status if a else None, "other_party": other.display_name if other else None})
    return out


def ticket_dict(db: Session, t: HelpTicket, *, for_host: bool = False) -> dict:
    listing = db.get(FoodListing, t.listing_id) if t.listing_id else None
    d = {"id": t.id, "role": t.role, "listing_id": t.listing_id, "food": _food(listing) if listing else None,
         "listing_status": listing.status if listing else None, "issue": t.issue,
         "issue_label": _label(t.role, t.issue), "details": t.details, "request": t.request,
         "request_label": REQUEST_LABEL.get(t.request, t.request), "delay_minutes": t.delay_minutes,
         "status": t.status, "resolution": t.resolution, "host_note": t.host_note,
         "created_at": t.created_at, "resolved_at": t.resolved_at}
    if for_host:
        who = db.get(Account, t.raised_by)
        d["raised_by"] = {"id": t.raised_by, "name": who.display_name if who else None,
                          "phone": who.phone if who else None}
        if listing:
            rest = db.get(Account, listing.restaurant_id)
            a = _assignment(db, listing.id)
            ngo = db.get(Account, a.agent_id) if a else None
            d["restaurant"] = {"name": rest.display_name, "phone": rest.phone} if rest else None
            d["ngo"] = {"name": ngo.display_name, "phone": ngo.phone, "pickup_status": a.status} if ngo else None
    return d


def raise_ticket(db: Session, account: Account, *, listing_id: str | None, issue: str, details: str | None,
                 request: str, delay_minutes: int | None, radius_km: float, backup_agent=None) -> HelpTicket:
    role = account.role
    if role not in ISSUES:
        raise RuleError("only NGOs and restaurants can ask for help here", 403)
    if issue not in ISSUES[role]:
        raise RuleError("unknown issue", 422)
    if request not in REQUESTS[role]:
        raise RuleError("unknown request", 422)
    details = (details or "").strip() or None
    if issue == "other" and (not details or len(details) < 5):
        raise RuleError("tell us what happened (at least 5 characters) when you choose Other", 422)
    open_count = db.scalar(select(func.count()).select_from(HelpTicket).where(
        HelpTicket.raised_by == account.id, HelpTicket.status == "open"))
    if open_count >= MAX_OPEN_PER_ACCOUNT:
        raise RuleError(f"you already have {MAX_OPEN_PER_ACCOUNT} open help requests; the team will answer soon", 429)

    listing = a = None
    if listing_id:
        listing = db.get(FoodListing, listing_id)
        a = _assignment(db, listing_id) if listing else None
        mine = listing is not None and (listing.restaurant_id == account.id if role == "restaurant"
                                        else a is not None and a.agent_id == account.id)
        if not mine:
            raise RuleError("order not found", 404)
    if request in ("late", "cant_come", "cancel") and listing is None:
        raise RuleError("choose the order this is about", 422)
    if request in ("late", "cant_come") and a.status not in NOT_COLLECTED:
        raise RuleError("this works only before the food is collected", 409)
    if request == "cancel" and (listing.status not in (ListingStatus.ACTIVE, ListingStatus.ASSIGNED)
                                or (a is not None and a.status not in NOT_COLLECTED)):
        raise RuleError("this order can no longer be cancelled - the food was already collected or closed", 409)
    if request == "late":
        if delay_minutes not in DELAYS:
            raise RuleError("choose how late you will be", 422)
    else:
        delay_minutes = None

    label = _label(role, issue)
    reason = label + (f": {details}" if details else "")
    t = HelpTicket(raised_by=account.id, role=role, listing_id=listing.id if listing else None, issue=issue,
                   details=details, request=request, delay_minutes=delay_minutes)
    db.add(t)
    db.flush()
    record_event(db, "help.raised", portal=role, actor_id=account.id, subject_id=listing.id if listing else None,
                 ticket_id=t.id, issue=issue, request=request)

    if request == "late":
        notify(db, listing.restaurant_id, "help_late", f"{account.display_name} is running about {delay_minutes} min late",
               f"{_food(listing)}. Reason: {reason}", listing.id)
    elif request == "cant_come":
        fulfilment.release(db, account, listing.id, f"Help request - {reason}", radius_km)  # restaurant is told
        if listing.status == ListingStatus.ACTIVE and backup_agent is not None:
            try:
                backup_agent.escalate_now(db, listing, by="help request")
            except ValueError:
                pass  # nothing more to widen; the nearby alerts were still sent
    elif request == "need_help" and role == "restaurant" and a is not None and a.status in NOT_COLLECTED:
        notify(db, a.agent_id, "help_restaurant", "The restaurant needs help with your pickup",
               f"{_food(listing)}. {reason}", listing.id)

    notify_hosts(db, "help_request", f"Help request: {label}",
                 f"{account.display_name} ({role}) - {REQUEST_LABEL[request]}. {_food(listing)}"
                 + (f". {details}" if details else ""), listing.id if listing else None)
    return t


def resolve(db: Session, t: HelpTicket, *, action: str, note: str | None, host_id: str | None, radius_km: float,
            backup_agent=None) -> HelpTicket:
    if action not in HOST_ACTIONS:
        raise RuleError("unknown action", 422)
    if t.status != "open":
        raise RuleError("this help request is already closed", 409)
    note = (note or "").strip() or None
    listing = db.get(FoodListing, t.listing_id) if t.listing_id else None
    if action in ("find_ngo", "cancel") and listing is None:
        raise RuleError("this request is not about an order", 409)
    listings.expire_due(db)
    a = _assignment(db, listing.id) if listing else None
    food = _food(listing)

    if action in ("find_ngo", "cancel"):
        if a is not None and a.status not in NOT_COLLECTED:
            raise RuleError("the food was already collected; it cannot be moved or cancelled now", 409)
        if listing.status not in (ListingStatus.ACTIVE, ListingStatus.ASSIGNED):
            raise RuleError(f"this order is '{listing.status}' and can no longer be changed", 409)
        if a is not None:  # take the pickup off the NGO; not counted against its trust (the team decided)
            ngo_id = a.agent_id
            db.delete(a)
            db.flush()
            notify(db, ngo_id, "help_pickup_moved", "The support team took back a pickup",
                   f"{food}. {'It is being given to another NGO.' if action == 'find_ngo' else 'The order was cancelled.'}"
                   + (f" Note: {note}" if note else ""), listing.id)
            record_event(db, "pickup.reassigned", portal="admin", actor_id=host_id, subject_id=listing.id,
                         ngo_id=ngo_id, ticket_id=t.id, assignment_id=a.id, accepted_at=a.accepted_at.isoformat(),
                         distance_km=a.distance_km, action=action)

    if action == "find_ngo":
        listing.status = ListingStatus.ACTIVE
        listings.notify_nearby(db, listing, radius_km)
        if backup_agent is not None:
            try:
                backup_agent.escalate_now(db, listing, by="support team")
            except ValueError:
                pass
        notify(db, listing.restaurant_id, "help_finding_ngo", "We're finding another NGO for your food",
               food + (f". {note}" if note else ""), listing.id)
    elif action == "cancel":
        listing.status = ListingStatus.CANCELLED
        record_event(db, "listing.cancelled_by_host", portal="admin", actor_id=host_id, subject_id=listing.id,
                     ticket_id=t.id)
        notify(db, listing.restaurant_id, "help_cancelled", "Your order was cancelled by the support team",
               f"{food}. If the food is still good, you can post it again." + (f" Note: {note}" if note else ""),
               listing.id)

    t.status, t.resolution, t.host_note = "resolved", action, note
    t.resolved_at, t.resolved_by = utcnow(), host_id
    answer = {"find_ngo": "We're finding another NGO for this food.", "cancel": "The order was cancelled.",
              "resolved": "The team marked it as solved."}[action]
    if not (action in ("find_ngo", "cancel") and t.raised_by == (listing.restaurant_id if listing else None)):
        notify(db, t.raised_by, "help_answered", "Your help request was answered",
               f"{_label(t.role, t.issue)}: {answer}" + (f" Note: {note}" if note else ""), t.listing_id)
    record_event(db, "help.resolved", portal="admin", actor_id=host_id, subject_id=t.listing_id, ticket_id=t.id,
                 action=action)
    return t


# ---------------------------------------------------------------- API

class HelpIn(BaseModel):
    listing_id: str | None = Field(default=None, max_length=32)
    issue: str = Field(max_length=40)
    details: str | None = Field(default=None, max_length=500)
    request: str = Field(max_length=20)
    delay_minutes: int | None = Field(default=None, ge=1, le=240)


class ResolveIn(BaseModel):
    action: str = Field(max_length=20)
    note: str | None = Field(default=None, max_length=500)


def options(role: str) -> dict:
    return {"issues": [{"code": k, "label": v[0], "suggest": v[1]} for k, v in ISSUES[role].items()],
            "requests": [{"code": r, "label": REQUEST_LABEL[r]} for r in REQUESTS[role]], "delays": list(DELAYS)}


def build_router(*, get_db, caller_portal, require_admin, radius_km: float, backup_agent=None) -> APIRouter:
    r = APIRouter(prefix="/internal")

    def owner(db: Session, account_id: str, portal: str) -> Account:
        acc = db.get(Account, account_id)
        if portal not in ISSUES or acc is None or acc.role != PORTAL_ROLE[portal]:
            raise HTTPException(status_code=404, detail="account not found")
        return acc

    @r.get("/accounts/{account_id}/help")
    def my_help(account_id: str, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        acc = owner(db, account_id, portal)
        listings.expire_due(db)
        db.commit()
        q = (select(HelpTicket).where(HelpTicket.raised_by == acc.id).order_by(HelpTicket.created_at.desc()).limit(20))
        return {**options(acc.role), "orders": orders_for(db, acc),
                "tickets": [ticket_dict(db, t) for t in db.scalars(q)]}

    @r.post("/accounts/{account_id}/help", status_code=201)
    def ask(account_id: str, body: HelpIn, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        acc = owner(db, account_id, portal)
        listings.expire_due(db)
        t = raise_ticket(db, acc, listing_id=body.listing_id, issue=body.issue, details=body.details,
                         request=body.request, delay_minutes=body.delay_minutes, radius_km=radius_km,
                         backup_agent=backup_agent)
        db.commit()
        return ticket_dict(db, t)

    @r.get("/help")
    def all_help(status: str | None = Query(default=None, max_length=20), _: str = Depends(require_admin),
                 db: Session = Depends(get_db)):
        q = select(HelpTicket)
        if status:
            q = q.where(HelpTicket.status == status)
        rows = list(db.scalars(q.order_by(HelpTicket.created_at.desc()).limit(200)))
        rows.sort(key=lambda t: t.status != "open")  # open first, newest first within each group
        return {"open": sum(t.status == "open" for t in rows),
                "tickets": [ticket_dict(db, t, for_host=True) for t in rows]}

    @r.post("/help/{ticket_id}/resolve")
    def close(ticket_id: str, body: ResolveIn, host_id: str | None = Query(default=None, max_length=32),
              _: str = Depends(require_admin), db: Session = Depends(get_db)):
        t = db.get(HelpTicket, ticket_id)
        if t is None:
            raise HTTPException(status_code=404, detail="help request not found")
        resolve(db, t, action=body.action, note=body.note, host_id=host_id, radius_km=radius_km,
                backup_agent=backup_agent)
        db.commit()
        return ticket_dict(db, t, for_host=True)

    return r
