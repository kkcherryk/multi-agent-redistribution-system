"""Donation records: one page per donation, and one table of all of them.

The fields follow what India's Food Safety and Standards (Recovery and Distribution of Surplus Food) Regulations,
2019 ask donors and distributors to keep: who gave, who distributed, the date, the food and a batch number. Everything
is copied from what people recorded here; anything nobody recorded is shown as "Not recorded".
"""
from __future__ import annotations

import csv
import html
import io

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (Account, Assignment, FoodListing, Handover, Inspection, NgoProfile, Recipient,
                     RestaurantProfile)
from .needs import INDIA
from .onboarding import RuleError

COLUMNS = ["Batch number", "Donation date", "Product name", "Quantity", "Unit", "Type", "Prepared", "Best before",
           "Donor", "Donor address", "Donor FSSAI licence", "Distributor", "Distributor address",
           "Distributor registration", "Condition at pickup", "Where it went"]


def _when(dt) -> str:
    return dt.astimezone(INDIA).strftime("%d %b %Y, %I:%M %p") if dt else "Not recorded"


def batch_number(listing: FoodListing) -> str:
    return f"FRS-{listing.created_at.astimezone(INDIA):%Y%m%d}-{listing.id[:6].upper()}"


def record(db: Session, listing: FoodListing) -> dict:
    insp = db.scalar(select(Inspection).where(Inspection.listing_id == listing.id))
    if insp is None or insp.outcome == "rejected":
        raise RuleError("a donation record exists only after an NGO has collected the food", 409)
    donor, dp = db.get(Account, listing.restaurant_id), db.get(RestaurantProfile, listing.restaurant_id)
    ngo, np = db.get(Account, insp.agent_id), db.get(NgoProfile, insp.agent_id)
    went = []
    for h in db.scalars(select(Handover).where(Handover.listing_id == listing.id).order_by(Handover.id)):
        place = db.get(Recipient, h.recipient_id) if h.recipient_id else None
        amount = f"{h.quantity:g} {listing.unit}"
        text = {"delivered": f"{amount} given to {place.name if place else 'a receiver'}",
                "distributed": f"{amount} given to {place.name if place else 'a receiver'} from NGO storage",
                "stored": f"{amount} stored at the NGO",
                "disposed": f"{amount} disposed: {h.notes or 'no reason recorded'}"}[h.kind]
        if h.kind in ("delivered", "distributed"):
            text += " (confirmed by the receiver's code)" if h.confirmed_by_code else " (not confirmed by a code)"
            if h.disputed_at:
                text += " - THE RECEIVER REPORTED THIS DID NOT ARRIVE"
        went.append({"when": _when(h.created_at), "text": text})
    blank = "Not recorded"
    return {
        "Batch number": batch_number(listing), "Donation date": _when(insp.created_at),
        "Product name": listing.food_type, "Quantity": f"{insp.actual_quantity:g}", "Unit": listing.unit,
        "Type": {"veg": "Vegetarian", "non_veg": "Non-vegetarian", "mixed": "Mixed"}[listing.dietary],
        "Prepared": _when(listing.prepared_at), "Best before": _when(listing.expires_at),
        "Donor": (dp.restaurant_name if dp else donor and donor.display_name) or blank,
        "Donor address": (dp.address if dp else None) or blank,
        "Donor FSSAI licence": (dp.licence_number if dp else None) or blank,
        "Distributor": (np.ngo_name if np else ngo and ngo.display_name) or blank,
        "Distributor address": (np.address if np else None) or blank,
        "Distributor registration": (np.ngo_registration_id if np else None) or blank,
        "Condition at pickup": insp.observed_condition.capitalize() + (f" - {insp.notes}" if insp.notes else ""),
        "Where it went": went,
    }


def may_read(db: Session, listing: FoodListing | None, role: str, account_id: str | None) -> bool:
    if listing is None:
        return False
    if role == "admin":
        return True
    if role == "restaurant":
        return listing.restaurant_id == account_id
    a = db.scalar(select(Assignment).where(Assignment.listing_id == listing.id))
    return a is not None and a.agent_id == account_id


def as_html(rec: dict) -> str:
    e = html.escape
    rows = "".join(f"<tr><th>{e(k)}</th><td>{e(rec[k])}</td></tr>" for k in COLUMNS[:-1])
    went = "".join(f"<li><b>{e(w['when'])}</b> - {e(w['text'])}</li>" for w in rec["Where it went"]) \
        or "<li>Not handed over yet</li>"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Donation record {e(rec['Batch number'])}</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;color:#1d2730;max-width:720px;margin:32px auto;padding:0 20px}}
h1{{font-size:24px;margin:0}}h2{{font-size:17px;margin:28px 0 8px}}p{{margin:4px 0 20px;color:#55616b}}
table{{border-collapse:collapse;width:100%}}th,td{{text-align:left;padding:9px 10px;border-bottom:1px solid #d9dfe4;
vertical-align:top;overflow-wrap:anywhere}}th{{width:38%;font-weight:600}}li{{margin:6px 0}}
.sign{{display:flex;gap:40px;margin-top:64px}}.sign div{{flex:1;border-top:1px solid #1d2730;padding-top:6px}}
@media print{{body{{margin:0 auto}}}}</style></head><body>
<h1>Surplus food donation record</h1><p>Batch {e(rec['Batch number'])}</p>
<table>{rows}</table><h2>Where the food went</h2><ul>{went}</ul>
<div class="sign"><div>Donor signature</div><div>Distributor signature</div></div>
<p style="margin-top:36px">Made by the Food Redistribution System from what the restaurant and the NGO recorded. It holds
the record fields of India's 2019 surplus food regulations; it is not an FSSAI certificate. To save it as a PDF, choose
Print, then Save as PDF.</p></body></html>"""


def _safe(cell: str) -> str:
    # a cell starting with = + - @ would run as a formula in a spreadsheet
    return "'" + cell if cell[:1] in "=+-@\t\r" else cell


def as_csv(db: Session, role: str, account_id: str | None) -> str:
    q = (select(FoodListing).join(Inspection, Inspection.listing_id == FoodListing.id)
         .where(Inspection.outcome != "rejected").order_by(Inspection.created_at.desc()))
    if role == "restaurant":
        q = q.where(FoodListing.restaurant_id == account_id)
    elif role == "ngo":
        q = q.where(Inspection.agent_id == account_id)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(COLUMNS)
    for listing in db.scalars(q):
        rec = record(db, listing)
        went = "; ".join(f"{x['when']}: {x['text']}" for x in rec["Where it went"]) or "Not handed over yet"
        w.writerow([_safe(rec[k]) for k in COLUMNS[:-1]] + [_safe(went)])
    return "\ufeff" + out.getvalue()  # the mark makes Excel read it as UTF-8
