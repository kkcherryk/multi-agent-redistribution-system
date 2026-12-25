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
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import fulfilment, handover_proof, id_check, listings, onboarding, trust
from .agents import backup, logistics, routing
from .models import (Account, AccountStatus, Assignment, BackupRequest, Event, FoodListing, Handover, HelpTicket,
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
        {"title": "Expired food", "keys": "expired expire expires expiry food happens best before old dispose disposed throw rule time passes",
         "text": "Food that passes its best-before time is closed automatically as expired and can no longer be accepted, "
                 "collected or delivered. If an NGO had accepted it but not collected it, an uncontested no-show costs 10 points. "
                 "Reported delays and disputed cases require review. Food that was already collected must be recorded as disposed, with a reason."},
        {"title": "Posting food", "keys": "post posting create listing minimum maximum hours photo expiry time",
         "text": f"Only a verified restaurant can post food, with a photo and a confirmation that the food is safe. The "
                 f"best-before time must be at least {listings.MIN_REMAINING_MINUTES} minutes and at most "
                 f"{listings.MAX_LISTING_HOURS} hours away."},
        {"title": "When food is escalated", "keys": "escalate escalated escalation risk at-risk backup widen when nobody no none accept accepts accepted happens if ngo",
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
                 "nearby NGOs again. Each give-back counts as a failure in the historical NGO reliability score. Only unjustified cancellations cost 5 points."},
        {"title": "Trust score", "keys": "trust score calculated decide decided reputation confidence low block blocked rating review reviews feedback ngo",
         "text": "New accounts start at 50. A verified donation or completed delivery or distribution earns 0.5 to "
                 "5 points below 100, plus bonuses at 5, 10 and 20 consecutive successes. Confirmed faults deduct "
                 "points and reset the responsible account's streak. Disputed cases await host review. Historical "
                 "reliability uses (successes + 1) / (successes + failures + 2) x 100 for reference only. "
                 "Trust influences ranking but never automatically blocks participation."},
        {"title": "Trusting a restaurant's food", "keys": "trust restaurant food safe safety quality check checked inspect inspection licence verified surplus genuine fake",
         "text": "A restaurant must be verified by the host, with its food licence and documents, before it can post. Every "
                 "post needs a photo, the time the food was cooked and a best-before time. When an NGO comes to collect it, the NGO "
                 "enters the restaurant's own 6-digit number, then checks the food: full quantity, less than listed, or rejected (spoiled or wrong food). Those checks build "
                 "the restaurant's trust score: the full amount is a success, rejections and short quantities "
                 "need review before deductions. Three rejections or two short quantities in 7 days are flagged for the host."},
        {"title": "One place, one account", "keys": "duplicate second two accounts same place phone licence registration",
         "text": "A phone number, a food licence number and an NGO registration ID can each belong to only one account."},
        {"title": "Verification", "keys": "verify verified verification approve application hold decline documents review",
         "text": "Restaurants and NGOs upload documents and submit an application. The host verifies it, puts it on hold with "
                 "a note, or declines it. Only verified accounts can post or accept food."},
        {"title": "How an NGO is verified", "keys": "ngo verification verify verified register registration government certificate mandatory required compulsory documents document alternative accepted proof fail fails failed failure happens rejected decline declined hold verification fail",
         "text": "An NGO must upload: " + "; ".join(f"{r.label} ({'image or PDF' if 'application/pdf' in r.allowed else 'photo'}, "
                                                 f"{r.min_count}{'' if r.max_count == r.min_count else f' to {r.max_count}'})"
                                                 for r in onboarding.DOC_RULES["ngo"].values())
                 + ", plus its profile with the NGO registration ID. The NGO registration certificate is mandatory - the "
                 "system has no alternative document in its place. Each registration ID can belong to only one account. "
                 "The host compares the documents and photos by hand, then verifies, puts the application on hold with a "
                 "message (the NGO fixes it and resubmits), or declines it with a reason (final - a declined account "
                 "cannot change or resubmit). The host cannot verify an NGO whose ID has expired. Until verified, an NGO "
                 "gets no food alerts and cannot accept food."},
        {"title": "Checks against fake donations", "keys": "fake fraud fraudulent false donation donations genuine real proof track tracking tracked confirm confirmation pickup feedback suspicious suspect activity detect detection cheat misuse",
         "text": "What the system actually does: (1) restaurant verification - licence, identity proof and photos checked by "
                 "the host before any post, and one account per licence number; (2) every post needs a food photo, cooking "
                 "and best-before times and a food-safety confirmation; (3) tracking - every step is recorded with time "
                 "and person: posted, accepted, collected, delivered or stored, given back, expired; (4) pickup "
                 "confirmation - the NGO records a food check at pickup (actual quantity and condition, or rejects it), "
                 "and a delivery needs the recipient and the name of the person who received it; (5) NGO feedback - that "
                 "food check is the feedback on the restaurant (there are no star ratings); (6) suspicious activity - "
                 "trust scores flag 3 rejections or 2 short quantities in 7 days for a restaurant, 2 give-backs in 7 days "
                 "for an NGO, and any low score. Flags go to the host's Trust tab; nothing is blocked automatically."},
        {"title": "Food safety rules", "keys": "photo picture image valid donate donating donated give safety safe unsafe partially partly consumed contaminated contamination chemical pesticide partially consumed eaten half leftover plate spoiled rotten stale expired hygiene allowed approve approved",
         "text": "Never allowed, whatever anyone says: expired food, partly eaten food or food from customers' plates, "
                 "spoiled food, and food contaminated by chemicals, pests or anything else. The server enforces it: a "
                 f"post must be confirmed safe ({listings.SAFETY_DECLARATION}); posts that mention words like "
                 "half-eaten, spoiled, stale or contaminated are refused; when the AI is on, a photo that does not show "
                 "food is refused and the restaurant is asked for a valid food photo; the best-before time must be at least "
                 f"{listings.MIN_REMAINING_MINUTES} minutes away; expired food closes automatically and cannot be "
                 "collected or delivered; and at pickup the NGO must reject spoiled or unsafe food instead of collecting "
                 "it. The assistant cannot approve or change any food."},
        {"title": "Travel time and distance", "keys": "travel route distance speed time estimate km far road long take takes minutes reach",
         "text": f"Road distance is the straight-line distance x {routing.ROAD_FACTOR}, at {routing.CITY_SPEED_KMH:.0f} km/h, "
                 f"plus {routing.STOP_MINUTES:.0f} minutes per stop. These are estimates, not live traffic."},
        {"title": "Representative ID expiry", "keys": "id identity card proof document expire expiry expires expired renew renewal new upload valid validity aadhaar licence passport",
         "text": f"When an NGO uploads its representative's ID, the AI reads the expiry date from the picture; an ID with no "
                 f"expiry date (like Aadhaar) never expires. From {id_check.RENEW_DAYS} days before the date the NGO can "
                 "upload a new ID (otherwise a verified NGO cannot change its documents). Once it has expired the NGO gets "
                 "no food alerts and cannot accept pickups until a new valid ID is added. The host sees the date that was "
                 "read and can correct it, and cannot verify an NGO whose ID has expired."},
        {"title": "Where the food goes", "keys": "destination drop deliver delivered delivery recipient recipients orphanage shelter home storage store where go goes",
         "text": "After collecting, the NGO takes the food to its nearest recipient (an orphanage, shelter, old-age home and "
                 "so on, marked on a map) or, if it has none, to its own storage. Recipients saved more than "
                 f"{fulfilment.MAX_RECIPIENT_KM:g} km from the NGO are treated as a wrong place and never used for routes. "
                 "Handing food over needs two photos; the restaurant, the NGO and the host can see them for 90 days."},
        {"title": "Phone numbers, privacy and how long data is kept", "keys": "privacy data kept keep long delete deleted retention erase export location phone number safe private personal details share shared",
         "text": f"Movement trails are deleted after {RETENTION_DAYS['location_pings']} days and agent messages after "
                 f"{RETENTION_DAYS['agent_messages']} days. Restaurant-NGO chats are deleted after {RETENTION_DAYS['pickup_messages']} "
                 f"days and delivery photos after {RETENTION_DAYS['delivery_photos']} days. Phone numbers are shared only between the restaurant and the NGO, "
                 "while a pickup is in progress. The host can export or erase an account."},
        {"title": "What this project is", "keys": "project platform website app system about purpose aim goal idea use uses user users portal portals work works step steps process flow end explain overview restaurant ngo host receiver",
         "text": "This is a multi-agent food redistribution system. Restaurants give away good surplus food instead of "
                 "wasting it, NGOs collect it, and it reaches orphanages, shelters and old-age homes. Step by step: "
                 "(1) a verified restaurant posts food with a photo; (2) nearby NGOs are alerted and one accepts; "
                 "(3) the NGO enters the restaurant's 6-digit number at the counter and checks the food; (4) it takes the "
                 "food to the recipient using the map; (5) it submits 2 photos of the delivery. There are three portals: "
                 "restaurant, NGO and host. The host verifies accounts and helps when something goes wrong."},
        {"title": "Restaurant's 6-digit pickup number (code)", "keys": "6 six digit number code pin otp pickup permanent change enter entered enters wrong prove proof reached arrive arrived restaurant counter lock locked tries times restaurant code where see",
         "text": "Every restaurant has its own permanent 6-digit number, different from every other restaurant's. The restaurant sees "
                 "it on a food post once an NGO has accepted, and tells it to the person who comes. The NGO must enter it "
                 "before it can check or collect the food, which shows that it reached the restaurant. A wrong number is "
                 f"refused, and {handover_proof.MAX_WRONG} wrong tries lock that pickup for "
                 f"{handover_proof.LOCK.seconds // 60} minutes. NGOs do not have a number, and neither the NGO's nor the "
                 "host's pages show the restaurant's number."},
        {"title": "Delivery photos", "keys": "2 two photo photos picture pictures image delivery deliver delivered proof see view who why need upload submit camera",
         "text": f"An NGO must add {handover_proof.PHOTOS} different photos when it hands food over; without them the delivery cannot be "
                 "submitted. They are proof that the food reached the place. Only the restaurant and the NGO of that food, "
                 f"and the host, can see them, and they are deleted after {RETENTION_DAYS['delivery_photos']} days. The "
                 "photos are not checked by AI, and NGOs are asked to keep children's faces out of them."},
        {"title": "Chat and calls between restaurant and NGO", "keys": "chat message messages talk contact call calling phone mobile number restaurant ngo each other communicate",
         "text": "After an NGO accepts a pickup, the restaurant and that NGO see each other's name and trust score and can "
                 "chat both ways in the app. A Call button appears when the other side has saved a phone number. Chat and "
                 "phone numbers are for that pickup only: when it ends or is given back, no new messages can be sent, and "
                 "another NGO cannot read the old chat."},
        {"title": "The software agents", "keys": "agent agents multi multiagent software how many do does work role logistics backup housekeeping warning risk network ai",
         "text": "Five software agents run in the background: (1) Logistics ranks the best NGOs for new food and plans "
                 "routes; (2) NGO agents answer with a bid or a refusal for each NGO; (3) Backup widens the alert and asks "
                 "backup NGOs when nobody accepts; (4) Early-warning predicts food that may not be collected in time; "
                 "(5) Housekeeping deletes old data. A separate AI Coordinator suggests actions, and the host must approve "
                 "each one."},
        {"title": "Languages", "keys": "language languages translate translation telugu hindi kannada tamil english indian supported support change",
         "text": "The restaurant and NGO portals can be shown in English and 22 Indian languages, chosen from the language "
                 "list at the top. Some are marked as drafts because no native speaker has checked them yet, and some newer "
                 "texts are still in English only."},
        {"title": "Where the data is stored", "keys": "data store stored storage database saved save server postgresql backend where cloud",
         "text": "On the live site, accounts, food posts, pickups, uploaded documents and photos are kept in one online PostgreSQL "
                 "database. The website itself and the server that answers it are hosted separately. When the project runs "
                 "on a developer's computer it uses a local SQLite file instead."},
        {"title": "What the AI does", "keys": "ai artificial intelligence groq model free cost paid price used uses use llm",
         "text": "AI is used to check that a food photo shows food, to read the expiry date on an NGO's ID, to suggest "
                 "actions in the AI Coordinator, and to answer in this chat. It runs on Groq's free plan. When the AI is "
                 "not available, the rest of the platform keeps working and this chat gives basic answers. The AI never "
                 "approves accounts or assigns food by itself."},
        {"title": "Receiver's code and page", "keys": "receiver receivers code link qr orphanage shelter confirm confirmed optional dispute report page",
         "text": "This is an optional extra check. The host can give a receiving place its own private link in the "
                 "Receivers tab. Its page shows a 6-digit code that changes every minute, and the NGO must enter that code "
                 "at the delivery. The page also lists what NGOs say they delivered there, with a button to report food "
                 "that never came. A place without a link needs no code; the delivery is then marked as not confirmed by a code."},
        {"title": "Adding a recipient", "keys": "add adding new create recipient recipients orphanage shelter home place address map",
         "text": "The NGO adds its own recipients in the NGO portal: name, type of place, address and the spot on the map. "
                 "At delivery it picks one from the list. An NGO with no recipient yet can store the food at the NGO, or "
                 "add a recipient first."},
        {"title": "When an NGO is late or cannot come", "keys": "late delay delayed traffic breakdown come coming arrive arrived cannot cant help button problem ngo restaurant",
         "text": "The NGO presses Help and chooses running late: the restaurant is told the new time and the NGO keeps the "
                 "pickup. If it can't come, the pickup is given back and offered to other NGOs, and the Backup agent widens "
                 "the search. A restaurant can also press Help when nobody has arrived; the host can then find another NGO."},
    ]


STOP = set("a an the is are was were be been do does did of to in on at for and or it its this that these those with by from "
           "what whats which who when where how why can could should would will i we you our my me there any all about "
           "please tell show give us if has have had not no s t".split())


SYNONYMS = {"hotel": "restaurant", "hotels": "restaurant", "dhaba": "restaurant", "u": "you", "ur": "your",
            "ngos": "ngo", "pic": "photo", "pics": "photo", "picks": "photo", "bot": "ai", "organisation": "ngo", "organization": "ngo", "charity": "ngo"}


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


def ask_report(db: Session, q: str, _widened: bool = False) -> dict:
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
        if span < timedelta(days=30) and not _widened:  # nothing in the window: look further back instead of stopping
            wider = ask_report(db, "month", _widened=True)
            if wider["items"] or "successful" in wider["answer"]:
                wider["answer"] = f"Nothing was finished or lost in {label}. " + wider["answer"]
                return wider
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


def ask_attention(db: Session, q: str) -> dict:
    """What is waiting for the host now."""
    def count(model, *where) -> int:
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0
    found = [(n, one if n == 1 else many, where) for n, one, many, where in (
        (count(ListingEscalation, ListingEscalation.stage == "needs_host"), "food post nobody could be found for",
         "food posts nobody could be found for", "See Food listings."),
        (count(HelpTicket, HelpTicket.status == "open"), "open help request", "open help requests", "See Help requests."),
        (count(Account, Account.role.in_(("restaurant", "ngo")), Account.status == AccountStatus.UNDER_REVIEW),
         "application to review", "applications to review", "See Review queue."),
        (count(FoodListing, FoodListing.status == ListingStatus.ACTIVE, FoodListing.expires_at > utcnow()),
         "food post waiting for an NGO", "food posts waiting for an NGO", "See Food listings.")) if n]
    if not found:
        return _reply("records", "Nothing needs you right now: no open help requests, no applications to review and no food "
                                 "waiting.", "Live records")
    return _reply("records", "These need your attention now:", "Live records",
                  [{"title": f"{n} {what}", "text": where, "at": None} for n, what, where in found])


def ask_counts(db: Session, q: str) -> dict:
    """How many accounts and food posts there are, by status."""
    def by_status(role: str) -> Counter:
        return Counter(db.scalars(select(Account.status).where(Account.role == role)))
    ngos, rests = by_status("ngo"), by_status("restaurant")
    now = utcnow()
    posts = list(db.scalars(select(FoodListing.status).where(FoodListing.created_at >= now - timedelta(days=1))))
    waiting = db.scalar(select(func.count()).select_from(FoodListing).where(
        FoodListing.status == ListingStatus.ACTIVE, FoodListing.expires_at > now)) or 0
    available = db.scalar(select(func.count()).select_from(Account).join(NgoProfile, NgoProfile.account_id == Account.id)
                          .where(Account.status == AccountStatus.VERIFIED, NgoProfile.available.is_(True))) or 0
    def line(c: Counter) -> str:
        parts = [f"{c[s]} {s.replace('_', ' ')}" for s in (AccountStatus.VERIFIED, AccountStatus.UNDER_REVIEW,
                                                          AccountStatus.ON_HOLD, AccountStatus.APPLICANT,
                                                          AccountStatus.DECLINED) if c[s]]
        return f"{sum(c.values())} in all" + (f" ({', '.join(parts)})" if parts else "")
    items = [{"title": "NGOs", "text": line(ngos) + f"; {available} available now.", "at": None},
             {"title": "Restaurants", "text": line(rests) + ".", "at": None},
             {"title": "Food posts in the last 24 hours", "text": f"{len(posts)} posted; {waiting} waiting for an NGO now.", "at": None}]
    wants_rest = re.search(r"restaurant|hotel|kitchen", q) and not re.search(r"ngo", q)
    wants_food = re.search(r"food|post|listing", q) and not re.search(r"ngo|restaurant", q)
    lead = items[2] if wants_food else items[1] if wants_rest else items[0]
    return _reply("records", f"{lead['title']}: {lead['text']}", "Account and food records", [i for i in items if i is not lead])


def ask_restaurants(db: Session, q: str) -> dict:
    """Which restaurants posted the most food, and how much of it was saved."""
    span, label = _window(q)
    rows = list(db.scalars(select(FoodListing).where(FoodListing.created_at >= utcnow() - span)))
    if not rows:
        return _reply("records", f"No food was posted in {label}.", "Food listings")
    per: dict[str, dict] = {}
    for f in rows:
        r = per.setdefault(f.restaurant_id, {"posts": 0, "saved": 0, "qty": Counter()})
        r["posts"] += 1
        r["qty"][f.unit] += f.quantity
        if f.status in (ListingStatus.DELIVERED, ListingStatus.STORED):
            r["saved"] += 1
    ranked = sorted(per.items(), key=lambda kv: (-kv[1]["posts"], -kv[1]["saved"]))
    items = [{"title": f"#{i} {_name(db, rid)}", "at": None,
              "text": f"{r['posts']} post{'' if r['posts'] == 1 else 's'} ("
                      + ", ".join(_amount(v, u) for u, v in r["qty"].items()) + f"), {r['saved']} saved."}
             for i, (rid, r) in enumerate(ranked[:MAX_ITEMS], 1)]
    top_id, top = ranked[0]
    return _reply("records", f"In {label}, {len(per)} restaurant{'' if len(per) == 1 else 's'} posted {len(rows)} time"
                             f"{'' if len(rows) == 1 else 's'}. Most posts: {_name(db, top_id)} ({top['posts']}).",
                  "Food listings", items)


def ask_trust(db: Session, q: str) -> dict:
    """Restaurants or NGOs ordered by trust score, best or lowest first."""
    role, word = ("restaurant", "restaurant") if re.search(r"restaurant|hotel", q) else ("ngo", "NGO")
    low = bool(re.search(r"\blow|worst|least|bad|poor", q))
    scored = [(trust.trust_for(db, a), a.display_name) for a in db.scalars(
        select(Account).where(Account.role == role, Account.status == AccountStatus.VERIFIED))]
    if not scored:
        return _reply("records", f"There is no verified {word} yet.", "Trust scores")
    scored.sort(key=lambda x: (x[0]["score"] if low else -x[0]["score"], x[1]))
    items = [{"title": f"#{i} {name}", "at": None, "text": f"{t['score']:.0f} out of 100 ({t['confidence']} confidence)."}
             for i, (t, name) in enumerate(scored[:MAX_ITEMS], 1)]
    top = scored[0][0]["score"]
    names = [name for t, name in scored if round(t["score"]) == round(top)]
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    return _reply("records", f"{'Lowest' if low else 'Highest'} {word} trust score: {shown} with {top:.0f} out of 100.",
                  "Trust scores", items)


def ask_delivery_time(db: Session, q: str) -> dict:
    """How long pickups really take, from accepting the food to handing it over."""
    span, label = _window(q if re.search(r"today|day|week|month", q) else "month")
    rows = list(db.execute(select(Handover, Assignment).join(Assignment, Assignment.listing_id == Handover.listing_id)
                           .where(Handover.kind.in_(("delivered", "stored")), Handover.created_at >= utcnow() - span)))
    mins = sorted(max(0.0, (h.created_at - a.accepted_at).total_seconds() / 60) for h, a in rows if a.accepted_at)
    rule = (f"Estimates use road distance = straight line x {routing.ROAD_FACTOR} at {routing.CITY_SPEED_KMH:.0f} km/h, "
            f"plus {routing.STOP_MINUTES:.0f} minutes per stop.")
    if not mins:
        return _reply("rule", f"No pickups were finished in {label}, so there is no real time yet. {rule}",
                      "Project rule: Travel time and distance")
    avg, mid = sum(mins) / len(mins), mins[len(mins) // 2]
    return _reply("records", f"In {label}, {len(mins)} pickup{'' if len(mins) == 1 else 's'} took on average "
                             f"{avg:.0f} minutes from accepting the food to handing it over (middle value {mid:.0f}, "
                             f"fastest {mins[0]:.0f}, slowest {mins[-1]:.0f}). {rule}", "Pickup records")


GREETING = ("Hi! Ask me about this platform: today's delivery report, which food is waiting, which NGOs are available, "
            "how many NGOs or restaurants there are, or how a rule works (trust score, how an NGO is chosen, ID expiry, "
            "expired food).")

HELP_TEXT = ("I answer questions about this platform from its own records and rules. For example: a delivery report for "
             "today or this week (successful and unsuccessful pickups, top NGOs), which food is waiting or escalated, which "
             "NGOs gave pickups back or are available, and how the rules work - expired food, how an NGO is chosen, trust "
             "scores, ID expiry, checking a restaurant's food, verification, travel estimates and privacy. I can also count "
             "NGOs, restaurants and food posts, rank restaurants by posts and give real pickup times. I can't change anything, "
             "and I don't answer questions that aren't about this platform.")


def _reply(kind: str, answer: str, source: str | None, items: list[dict] | None = None) -> dict:
    return {"kind": kind, "answer": answer, "source": source, "items": items or [], "suggestions": SUGGESTIONS}


GIVE_BACK = re.compile(r"g[ai]ve?n?\b.{0,24}\bback|giving back|give-?backs?|returned|released|dropped")


def answer(db: Session, question: str) -> dict:
    listings.expire_due(db)  # the same freshness rule as everywhere else
    db.commit()
    q = " ".join(question.lower().split())
    if re.fullmatch(r"(hi+|hello+|hey+|hii+|good (morning|afternoon|evening)|namaste|yo)( there)?[!. ]*", q):
        return _reply("help", GREETING, None)
    if re.fullmatch(r"(thanks?|thank you|thx|ok(ay)?|cool|great|nice)( bro| so much)?[!. ]*", q):
        return _reply("help", "You're welcome! Ask me anything else about the platform.", None)
    if re.search(r"\bwhat (can|do|all) (you|u)\b|\bwhat (questions|things) can\b|\bhelp me\b|^help\b|what do you know", q):
        return _reply("help", HELP_TEXT, None)
    if re.search(r"trust", q) and re.search(r"\b(high|low|best|worst|top|least|most|poor|bad)", q) and not re.search(
            r"^(how|why|when)\b|\brules?\b|what happens", q):
        return ask_trust(db, q)
    wants_rule = bool(re.search(r"\brules?\b|\bpolicy\b|^how\b(?! many| long| much)|^when\b|what happens|^can\b", q)
                      or re.search(r"photo|picture|\bpics?\b|\bdata\b|\bcodes?\b|\bdigit", q)
                      or (re.search(r"\bagents?\b", q) and not re.search(r"available|on duty|gave|given", q)))
    if not wants_rule:
        if re.search(r"attention|urgent|to do\b|pending", q):
            return ask_attention(db, q)
        if re.search(r"what'?s? (is )?(up|new)\b|\bwh?ats? .*hap+en|going on|happening", q):
            return ask_report(db, q)
        if GIVE_BACK.search(q):
            return ask_givebacks(db, q)
        if re.search(r"escalat|at[- ]risk", q):
            return ask_escalations(db, q)
        if re.search(r"\b(waiting|unclaimed|open)\b", q) and "applic" not in q:
            return ask_waiting(db, q)
        if re.search(r"\bavailable\b|on duty", q) and re.search(r"ngo|agent|collector|who", q):
            return ask_available(db, q)
        if re.search(r"how many|number of|count|total", q) and re.search(r"ngo|restaurant|hotel|account|user|people|food post|post|listing", q) \
                and not re.search(r"deliver|pickup|picked|saved|success|fail", q):
            return ask_counts(db, q)
        if re.search(r"(which|top|most|best|active) (restaurant|hotel)|restaurants? (posted|post|gave|giving)|most food", q):
            return ask_restaurants(db, q)
        if (re.search(r"how long|how much time", q) and re.search(r"deliver|pick|take|reach|collect", q)) or \
                re.search(r"average (time|delivery)|delivery time|pickup time|time (to|for) (deliver|pick)", q):
            return ask_delivery_time(db, q)
        if re.search(r"analy|report|summary|statistic|stats|how many|successful|unsuccessful|failed|top ngo|most active|"
                     r"best ngo|perform|deliver(ed|ies|y)", q):
            return ask_report(db, q)
    rule, score = best_rule(q)
    if rule is None or score < MIN_SCORE:
        near = f" The closest thing I know about is \"{rule['title']}\" - ask about that, or" if rule and score >= 0.08 else ""
        return _reply("unknown", "Sorry, I couldn't find that in this system's records or rules."
                                 + (near or " I answer questions about deliveries, food, NGOs, restaurants and the "
                                            "platform's rules -") + " try one of the questions below.", None)
    return _reply("rule", rule["text"], f"Project rule: {rule['title']}")


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=300)


def build_router(*, get_db, require_admin) -> APIRouter:
    r = APIRouter(prefix="/internal/assistant")

    @r.post("/ask")
    def ask(body: AskIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
        return answer(db, body.question)

    return r
