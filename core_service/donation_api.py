"""Core routes for "meals needed today" (needs.py) and donation records (donation_record.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from shared.config import PORTAL_ROLE

from . import donation_record, needs
from .accounts import record_event
from .models import Account, AccountStatus, FoodListing, NgoProfile, RestaurantProfile


class NeedsIn(BaseModel):
    meals: int | None = Field(default=None, ge=0, le=needs.MAX_MEALS)


def build_router(*, get_db, caller_portal, radius_km: float) -> APIRouter:
    r = APIRouter(prefix="/internal")

    def owner(db: Session, account_id: str, portal: str, role: str) -> Account:
        acc = db.get(Account, account_id)
        if portal != role or acc is None or acc.role != role:
            raise HTTPException(status_code=404, detail="account not found")
        return acc

    # ---- meals needed today
    @r.get("/agents/{agent_id}/needs")
    def get_needs(agent_id: str, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        owner(db, agent_id, portal, "ngo")
        return needs.view(db, agent_id)

    @r.put("/agents/{agent_id}/needs")
    def put_needs(agent_id: str, body: NeedsIn, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        acc = owner(db, agent_id, portal, "ngo")
        profile = db.get(NgoProfile, agent_id)
        if acc.status != AccountStatus.VERIFIED or profile is None:
            raise HTTPException(status_code=403, detail="only verified NGOs can say how many meals they need")
        needs.set_needed(profile, body.meals)
        record_event(db, "ngo.needs_changed", portal=portal, actor_id=agent_id, subject_id=agent_id, meals=body.meals)
        db.commit()
        return needs.view(db, agent_id, profile)

    @r.get("/restaurants/{restaurant_id}/needs-nearby")
    def needs_nearby(restaurant_id: str, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        owner(db, restaurant_id, portal, "restaurant")
        p = db.get(RestaurantProfile, restaurant_id)
        if p is None:
            return {"meals": 0, "ngos": 0, "radius_km": radius_km}
        return needs.near(db, p.latitude, p.longitude, radius_km)

    # ---- donation records
    def role_of(db: Session, portal: str, account_id: str | None) -> str:
        if portal == "admin":
            return "admin"
        acc = db.get(Account, account_id) if account_id else None
        if acc is None or acc.role != PORTAL_ROLE[portal]:
            raise HTTPException(status_code=404, detail="account not found")
        return acc.role

    @r.get("/listings/{listing_id}/record")
    def one(listing_id: str, account_id: str | None = Query(default=None), portal: str = Depends(caller_portal),
            db: Session = Depends(get_db)):
        role = role_of(db, portal, account_id)
        listing = db.get(FoodListing, listing_id)
        if not donation_record.may_read(db, listing, role, account_id):
            raise HTTPException(status_code=404, detail="listing not found")
        return Response(donation_record.as_html(donation_record.record(db, listing)), media_type="text/html")

    @r.get("/donation-records")
    def all_records(account_id: str | None = Query(default=None), portal: str = Depends(caller_portal),
                    db: Session = Depends(get_db)):
        return Response(donation_record.as_csv(db, role_of(db, portal, account_id), account_id),
                        media_type="text/csv; charset=utf-8")

    return r
