"""Host assistant ("Ask the system"): retrieval over our own records and rules, with the source of every answer.

There is no language model here, on purpose: it runs on the free server, costs nothing, sends no data anywhere and
cannot invent facts. A question is matched either to a kind of record (escalations, pickups given back, waiting food,
available NGOs) and looked up in the database, or to the project's rules by text similarity (TF-IDF). When nothing
matches well, it says so. Read only; phone numbers, emails and documents are never part of an answer.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import listings
from .agents import backup, logistics, routing
from .models import (Account, AccountStatus, Assignment, BackupRequest, Event, FoodListing, Handover,
                     ListingEscalation, ListingStatus, NgoProfile, utcnow)
from .privacy import RETENTION_DAYS

SUGGESTIONS = ["Why was this food escalated?", "Which NGOs gave back pickups this week?",
               "What's the rule for expired food?", "Which food is still waiting?", "Which NGOs are available now?",
               "How is an NGO chosen?", "Today's delivery report"]
MAX_ITEMS = 8
MIN_SCORE = 0.16       # below this similarity a rule is not a real match
STAGES = {"widened": f"alert widened to {backup.EXTENDED_RADIUS_KM:.0f} km", "backup_requested": "backup NGO asked",
          "needs_host": "nobody left to ask: needs the host", "resolved": "resolved"}


# ---------------------------------------------------------------- rules (numbers come from the code, so they stay true)

def rules() -> list[dict]:
    km, wide = listings.DEFAULT_RADIUS_KM, backup.EXTENDED_RADIUS_KM
    return [
        {"title": "Expired food", "keys": "expired expire expiry best before spoiled old dispose disposed throw rule",
         "text": "Food that passes its best-before time is closed automatically as expired and can no longer be accepted, "
                 "collected or delivered. If an NGO had accepted it but not collected it, the pickup ends and counts "
                 "against that NGO's trust score. Food that was already collected must be recorded as disposed, with a reason."},
        {"title": "Posting food", "keys": "post posting create listing minimum maximum hours photo expiry time",
         "text": f"Only a verified restaurant can post food, with a photo. The best-before time must be at least "
                 f"{listings.MIN_REMAINING_MINUTES} minutes and at most {listings.MAX_LISTING_HOURS} hours away."},
        {"title": "When food is escalated", "keys": "escalate escalated escalation risk at-risk backup widen when nobody accepts",
         "text": f"Food is at risk when nobody accepted it within {backup.NO_ACCEPT_MINUTES} minutes, when no NGO could be "
                 f"alerted within {backup.NO_AGENT_MINUTES} minutes, or when {backup.EXPIRY_RISK_MINUTES} minutes or less are "
                 f"left. The Backup agent then widens the alert from {km:.0f} km to {wide:.0f} km. After "
                 f"{backup.WIDEN_WAIT_MINUTES} more minutes it asks opted-in backup NGOs one at a time "
                 f"({backup.BACKUP_RESPONSE_MINUTES} minutes each). If nobody is left, the host is told."},
        {"title": "How an NGO is chosen", "keys": "choose chosen choice select assign assigned recommend recommended suggest suggestion bid ranking best score decide nearest ngo delivery pickup",
         "text": f"The Logistics agent asks NGOs within {km:.0f} km for a bid. Bid = travel minutes + a low-trust penalty "
                 f"(at most 10 minutes) + {logistics.FAIRNESS_MIN_PER_RECENT_JOB:.0f} minutes per pickup in the last 24 hours. "
                 f"The {logistics.TOP_N} lowest bids are marked Recommended. The first person to press Accept gets the food."},
        {"title": "Two NGOs accepting the same food", "keys": "two same both lock double accept simultaneously one order",
         "text": "Only one NGO can get a food post. The first Accept changes the food to assigned in one step, the database "
                 "allows one assignment per post, and anyone later is told it has already been taken. An NGO can have "
                 f"{listings.MAX_ACTIVE_ASSIGNMENTS_PER_AGENT} pickup in progress at a time; while delivering it is alerted "
                 f"only about food within {listings.ON_THE_WAY_KM:g} km and about {listings.ON_THE_WAY_MINUTES:g} minutes "
                 f"of where it is now, and may take that one on the way."},
        {"title": "Giving a pickup back", "keys": "give back returned release cancel pickup happens after rule",
         "text": "An NGO can give a pickup back before collecting the food. If the food has not expired it is offered to other "
                 "nearby NGOs again. Each give-back counts as a failure in that NGO's trust score."},
        {"title": "Trust score", "keys": "trust score calculated decide decided reputation confidence low block blocked rating review reviews feedback ngo",
         "text": "Trust = (successes + 1) / (successes + failures + 2) x 100, so a new account starts at 50. For an NGO, food "
                 "delivered or stored is a success; a give-back, a pickup that expired before collection or collected food "
                 "that had to be disposed is a failure. Confidence is low under 5 finished pickups, medium under 20, then "
                 "high. Two or more give-backs in 7 days are flagged for review. There are no public star reviews: the "
                 "score, its reasons and the host's own trust notes are shown only to the host in the Trust tab. Trust "
                 "never blocks anyone automatically; the host decides."},
        {"title": "Trusting a restaurant's food", "keys": "trust restaurant food safe safety quality check checked inspect inspection licence verified surplus genuine fake",
         "text": "A restaurant must be verified by the host, with its food licence and documents, before it can post. Every "
                 "post needs a photo, the time the food was cooked and a best-before time. When an NGO collects it, the NGO "
                 "checks the food: full quantity, less than listed, or rejected (spoiled or wrong food). Those checks build "
                 "the restaurant's trust score: the full amount is a success, a rejection is a failure and a short quantity "
                 "half a failure. Three rejections or two short quantities in 7 days are flagged for the host."},
        {"title": "One place, one account", "keys": "duplicate second two accounts same place phone licence registration",
         "text": "A phone number, a food licence number and an NGO registration ID can each belong to only one account."},
        {"title": "Verification", "keys": "verify verified verification approve application hold decline documents review",
         "text": "Restaurants and NGOs upload documents and submit an application. The host verifies it, puts it on hold with "
                 "a note, or declines it. Only verified accounts can post or accept food."},
        {"title": "Travel time and distance", "keys": "travel route distance speed time estimate km far road",
         "text": f"Road distance is the straight-line distance x {routing.ROAD_FACTOR}, at {routing.CITY_SPEED_KMH:.0f} km/h, "
                 f"plus {routing.STOP_MINUTES:.0f} minutes per stop. These are estimates, not live traffic."},
        {"title": "Privacy and how long data is kept", "keys": "privacy data kept keep long delete deleted retention erase export location phone",
         "text": f"Movement trails are deleted after {RETENTION_DAYS['location_pings']} days and agent messages after "
                 f"{RETENTION_DAYS['agent_messages']} days. Phone numbers are shared only between the restaurant and the NGO, "
                 "while a pickup is in progress. The host can export or erase an account."},
    ]


STOP = set("a an the is are was were be been do does did of to in on at for and or it its this that these those with by from "
           "what whats which who when where how why can could should would will i we you our my me there any all about "
           "please tell show give us if has have had not no s t".split())


SYNONYMS = {"hotel": "restaurant", "hotels": "restaurant", "dhaba": "restaurant", "u": "you", "ur": "your",
            "organisation": "ngo", "organization": "ngo", "charity": "ngo"}


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower().replace("'", "")):
        w = SYNONYMS.get(w, w)
        if w in STOP:
            continue
        for end in ("ing", "ies", "es", "ed", "s"):  # light stemming: expired / expires / expiry stay close
            if w.endswith(end) and len(w) - len(end) >= 4:
                w = w[: -len(end)]
                break
        out.append(w)
    return out


def best_rule(question: str) -> tuple[dict | None, float]:
    docs = rules()
    bags = [Counter(words(d["title"]) * 3 + words(d["keys"]) * 2 + words(d["text"])) for d in docs]
    df = Counter(w for b in bags for w in b)
    idf = {w: math.log((1 + len(docs)) / (1 + n)) + 0.3 for w, n in df.items()}
    q = Counter(words(question))
    unknown = math.log(1 + len(docs)) + 0.3     # words no rule contains make the match weaker
    qn = math.sqrt(sum((c * idf.get(w, unknown)) ** 2 for w, c in q.items()))
    best, score = None, 0.0
    for d, b in zip(docs, bags):
        dot = sum(c * idf[w] * b[w] * idf[w] for w, c in q.items() if w in b)
        norm = math.sqrt(sum((c * idf[w]) ** 2 for w, c in b.items()))
        s = dot / (qn * norm) if qn and norm else 0.0
        if s > score:
            best, score = d, s
    return best, score


# ---------------------------------------------------------------- records

def _iso(t: datetime) -> str:
    return t.isoformat()


def _name(db: Session, account_id: str | None) -> str:
    acc = db.get(Account, account_id) if account_id else None
    return acc.display_name if acc else "Unknown account"


def _window(q: str) -> tuple[timedelta, str]:
    m = re.search(r"(\d{1,3})\s*day", q)
    if m and 1 <= int(m.group(1)) <= 365:
        n = int(m.group(1))
        return timedelta(days=n), f"the last {n} day" + ("" if n == 1 else "s")
    if "month" in q:
        return timedelta(days=30), "the last 30 days"
    if "today" in q or "24 h" in q:
        return timedelta(days=1), "the last 24 hours"
    return timedelta(days=7), "the last 7 days"


def ask_escalations(db: Session, q: str) -> dict:
    rows = list(db.execute(select(ListingEscalation, FoodListing)
                           .join(FoodListing, FoodListing.id == ListingEscalation.listing_id)
                           .order_by(ListingEscalation.created_at.desc()).limit(200)))
    if not rows:
        return _reply("records", "No food has been escalated so far.", "Escalation records")
    asked = set(words(q)) - set(words("food escalated escalation risk reason happened latest last recent"))
    named = [r for r in rows if asked & set(words(f"{r[1].food_type} {_name(db, r[1].restaurant_id)}"))] if asked else []
    shown = named or rows
    items = []
    for esc, food in shown[:MAX_ITEMS]:
        asked_ngos = [f"{_name(db, b.volunteer_id)} ({b.status.replace('_', ' ')})" for b in db.scalars(
            select(BackupRequest).where(BackupRequest.listing_id == food.id).order_by(BackupRequest.created_at))]
        text = f"{esc.reason}. Stage: {STAGES.get(esc.stage, esc.stage)}. Food is now {food.status}."
        if asked_ngos:
            text += " Backup NGOs asked: " + ", ".join(asked_ngos) + "."
        items.append({"title": f"{food.food_type} from {_name(db, food.restaurant_id)}", "text": text,
                      "at": _iso(esc.created_at)})
    esc, food = shown[0]
    lead = "" if named else "I can't tell which food you mean, so here is the most recent. " if len(rows) > 1 else ""
    return _reply("records", f"{lead}{food.food_type} was escalated because: {esc.reason}.", "Escalation records", items)


def ask_givebacks(db: Session, q: str) -> dict:
    span, label = _window(q)
    events = list(db.scalars(select(Event).where(Event.type == "pickup.released", Event.created_at >= utcnow() - span)
                             .order_by(Event.created_at.desc())))
    if not events:
        return _reply("records", f"No NGO gave back a pickup in {label}.", "Activity records")
    by: dict[str, list[Event]] = {}
    for e in events:
        by.setdefault(e.actor_id or "", []).append(e)
    items = []
    for aid, evs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        reasons = [e.payload.get("reason") for e in evs if e.payload.get("reason")]
        items.append({"title": _name(db, aid), "at": _iso(evs[0].created_at),
                      "text": f"{len(evs)} given back. " + ("Reasons: " + "; ".join(reasons[:3]) + "." if reasons
                                                            else "No reason was given.")})
    n, k = len(events), len(by)
    return _reply("records", f"In {label}, {k} NGO{'' if k == 1 else 's'} gave back {n} pickup{'' if n == 1 else 's'}.",
                  "Activity records", items[:MAX_ITEMS])


def ask_waiting(db: Session, q: str) -> dict:
    now = utcnow()
    foods = list(db.scalars(select(FoodListing).where(FoodListing.status == ListingStatus.ACTIVE,
                                                      FoodListing.expires_at > now).order_by(FoodListing.expires_at)))
    if not foods:
        return _reply("records", "No food is waiting for an NGO right now.", "Food listings")
    items = [{"title": f"{f.food_type} from {_name(db, f.restaurant_id)}", "at": _iso(f.created_at),
              "text": f"{f.quantity:g} {f.unit}, {max(0, int((f.expires_at - now).total_seconds() // 60))} minutes left."}
             for f in foods[:MAX_ITEMS]]
    return _reply("records", f"{len(foods)} food post{' is' if len(foods) == 1 else 's are'} waiting for an NGO, "
                             "the most urgent first.", "Food listings", items)


def ask_available(db: Session, q: str) -> dict:
    names = list(db.scalars(select(Account.display_name).join(NgoProfile, NgoProfile.account_id == Account.id).where(
        Account.role == "ngo", Account.status == AccountStatus.VERIFIED, NgoProfile.available.is_(True))
        .order_by(Account.display_name)))
    if not names:
        return _reply("records", "No verified NGO is marked as available right now.", "NGO directory")
    return _reply("records", f"{len(names)} verified NGO{' is' if len(names) == 1 else 's are'} available now.",
                  "NGO directory", [{"title": n, "text": "Marked as available.", "at": None} for n in names[:MAX_ITEMS]])


def _amount(qty: float, unit: str) -> str:
    return f"{qty:g} {unit}"


def ask_report(db: Session, q: str) -> dict:
    """Successful and unsuccessful pickups in a window, with the NGOs behind them and the most active NGOs."""
    span, label = _window(q)
    since = utcnow() - span
    done = list(db.execute(select(Handover, FoodListing).join(FoodListing, FoodListing.id == Handover.listing_id)
                           .where(Handover.kind.in_(("delivered", "stored")), Handover.created_at >= since)
                           .order_by(Handover.created_at.desc())))
    released = list(db.scalars(select(Event).where(Event.type == "pickup.released", Event.created_at >= since)))
    failed_status = (ListingStatus.EXPIRED, ListingStatus.DISPOSED, ListingStatus.REJECTED, ListingStatus.CANCELLED)
    failed = list(db.scalars(select(FoodListing).where(FoodListing.status.in_(failed_status),
                                                       FoodListing.updated_at >= since)
                             .order_by(FoodListing.updated_at.desc())))

    seen, per_ngo = set(), {}
    for h, food in done:
        if food.id in seen:
            continue
        seen.add(food.id)
        row = per_ngo.setdefault(h.agent_id, {"done": 0, "qty": {}, "minutes": 0.0, "back": 0})
        row["done"] += 1
        row["qty"][food.unit] = row["qty"].get(food.unit, 0) + h.quantity
        acc = db.scalar(select(Assignment.accepted_at).where(Assignment.listing_id == food.id))
        if acc:
            row["minutes"] += max(0.0, (h.created_at - acc).total_seconds() / 60)
    for e in released:
        per_ngo.setdefault(e.actor_id or "", {"done": 0, "qty": {}, "minutes": 0.0, "back": 0})["back"] += 1

    ok = len(seen)
    kinds = Counter(f.status for f in failed)
    bad = len(failed) + len(released)
    if not ok and not bad:
        return _reply("records", f"No pickups were finished or lost in {label}. Nothing to report yet.", "Pickup records")

    parts = [f"{n} {name}" for name, n in (("expired", kinds[ListingStatus.EXPIRED]), ("given back", len(released)),
                                           ("disposed", kinds[ListingStatus.DISPOSED]),
                                           ("rejected at pickup", kinds[ListingStatus.REJECTED]),
                                           ("cancelled", kinds[ListingStatus.CANCELLED])) if n]
    answer = (f"In {label}: {ok} successful pickup{'' if ok == 1 else 's'} (delivered or stored) and {bad} unsuccessful"
              + (f" ({', '.join(parts)})." if parts else "."))
    ranked = sorted(per_ngo.items(), key=lambda kv: (-kv[1]["done"], -kv[1]["minutes"], kv[1]["back"]))
    if ranked and ranked[0][1]["done"]:
        answer += f" Top NGO: {_name(db, ranked[0][0])} with {ranked[0][1]['done']} completed."
    items = []
    for i, (aid, r) in enumerate(ranked[:MAX_ITEMS], 1):
        qty = ", ".join(_amount(v, u) for u, v in r["qty"].items()) or "no food"
        hours = r["minutes"] / 60
        text = (f"{r['done']} completed ({qty}), about {hours:.1f} h on pickups from accept to handover"
                + (f", {r['back']} given back" if r["back"] else "") + ".")
        items.append({"title": f"#{i} {_name(db, aid)}", "text": text, "at": None})
    for f in failed[:max(0, MAX_ITEMS - len(items))]:
        ngo = db.scalar(select(Assignment.agent_id).where(Assignment.listing_id == f.id))
        who = f", NGO: {_name(db, ngo)}" if ngo else ""
        items.append({"title": f"Unsuccessful: {f.food_type} from {_name(db, f.restaurant_id)}",
                      "text": f"{_amount(f.quantity, f.unit)}, ended as {f.status}{who}.", "at": _iso(f.updated_at)})
    return _reply("records", answer, "Pickup records", items)


HELP_TEXT = ("I answer questions about this platform from its own records and rules. For example: a delivery report for "
             "today or this week (successful and unsuccessful pickups, top NGOs), which food is waiting or escalated, which "
             "NGOs gave pickups back or are available, and how the rules work - expired food, how an NGO is chosen, trust "
             "scores, checking a restaurant's food, verification, travel estimates and privacy. I can't change anything, "
             "and I don't answer questions that aren't about this platform.")


def _reply(kind: str, answer: str, source: str | None, items: list[dict] | None = None) -> dict:
    return {"kind": kind, "answer": answer, "source": source, "items": items or [], "suggestions": SUGGESTIONS}


GIVE_BACK = re.compile(r"g[ai]ve?n?\b.{0,24}\bback|giving back|give-?backs?|returned|released|dropped")


def answer(db: Session, question: str) -> dict:
    listings.expire_due(db)  # the same freshness rule as everywhere else
    db.commit()
    q = " ".join(question.lower().split())
    if re.search(r"\bwhat (can|do|all) (you|u)\b|\bwhat (questions|things) can\b|\bhelp me\b|^help\b|what do you know", q):
        return _reply("help", HELP_TEXT, None)
    wants_rule = bool(re.search(r"\brules?\b|\bpolicy\b|^how\b|^when\b|what happens|^can\b", q))
    if not wants_rule:
        if GIVE_BACK.search(q):
            return ask_givebacks(db, q)
        if re.search(r"escalat|at[- ]risk", q):
            return ask_escalations(db, q)
        if re.search(r"\b(waiting|unclaimed|open)\b", q) and "applic" not in q:
            return ask_waiting(db, q)
        if re.search(r"\bavailable\b|on duty", q) and re.search(r"ngo|agent|collector|who", q):
            return ask_available(db, q)
        if re.search(r"analy|report|summary|statistic|stats|how many|successful|unsuccessful|failed|top ngo|most active|"
                     r"best ngo|perform|deliver(ed|ies|y)", q):
            return ask_report(db, q)
    rule, score = best_rule(q)
    if rule is None or score < MIN_SCORE:
        return _reply("unknown", "I don't know. I can only answer from this system's records and rules. "
                                 "Try one of the questions below.", None)
    return _reply("rule", rule["text"], f"Project rule: {rule['title']}")


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=300)


def build_router(*, get_db, require_admin) -> APIRouter:
    r = APIRouter(prefix="/internal/assistant")

    @r.post("/ask")
    def ask(body: AskIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
        return answer(db, body.question)

    return r
