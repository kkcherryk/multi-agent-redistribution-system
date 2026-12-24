"""AI Coordinator: an agentic LLM (LangGraph + Groq) that advises the host on food at risk of being wasted.

The model decides by itself which read-only tools to call, then submits at most a few suggestions through
``submit_suggestion``. Every suggestion is checked by code (it may only name NGOs the tools returned, and only ones
that can actually accept) and waits for the host, who approves or dismisses it. The coordinator never acts on its own.

Boundaries: read-only tools; no phone numbers, emails, addresses or documents are sent to the model; the run stops
after a fixed number of steps; one run at a time, at most once every 30 seconds. Without FRS_GROQ_API_KEY the
feature is off and the rule-based agents keep doing all the work, exactly as before.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import listings, trust
from .ai_log import ai_failed
from .agents import backup as backup_rules
from .agents.routing import road_km, travel_minutes
from .models import (Account, AccountStatus, AiSuggestion, BackupRequest, BackupVolunteer, FoodListing,
                     ListingEscalation, ListingNotification, ListingStatus, NgoProfile, utcnow)
from .notifications import notify

DEFAULT_MODEL = "openai/gpt-oss-120b"  # Groq retires models: see console.groq.com/docs/deprecations
ACTIONS = ("alert_ngo", "request_backup", "escalate", "wait")
MAX_SUGGESTIONS = 3
MAX_STEPS = 16          # LangGraph recursion limit: model and tool steps together
MIN_SECONDS_BETWEEN_RUNS = 30

SYSTEM = f"""You are the AI Coordinator of a food redistribution platform in Bengaluru. Restaurants post surplus
food; NGOs collect it before it expires. Rule-based agents already alert NGOs within {listings.DEFAULT_RADIUS_KM:.0f} km
and escalate food that nobody accepts. Your job is to advise the human host on food that is still waiting.

Work like this:
1. Call list_food_at_risk.
2. For the most urgent food (at most {MAX_SUGGESTIONS}), call find_candidate_ngos. Call get_ngo_history if trust matters.
3. For each of those foods call submit_suggestion exactly once, with one action:
   - alert_ngo: alert one NGO that has can_accept=true and is not busy. Prefer short travel, enough time left,
     higher trust, and NGOs not yet alerted.
   - request_backup: ask one NGO with backup_volunteer=true and within_backup_limit=true (it may be off duty).
   - escalate: let the Backup agent take over now (use when nobody suitable is found).
   - wait: nothing useful to do yet (for example plenty of time left and NGOs already alerted).
4. When you are done, reply with one short sentence and no tool call.

Rules: use only ngo_id values returned by find_candidate_ngos for that food. Never invent data. Keep each reason to
one or two sentences that mention the facts you used (minutes left, travel minutes, trust). If submit_suggestion
returns an error, fix the problem and try again. The host makes the final decision."""


def settings() -> dict:
    return {"api_key": os.environ.get("FRS_GROQ_API_KEY", "").strip(),
            "model": os.environ.get("FRS_GROQ_MODEL", "").strip() or DEFAULT_MODEL}


def default_llm():
    """The Groq chat model, or None when no key is set (the feature is then off)."""
    s = settings()
    if not s["api_key"]:
        return None
    from langchain_groq import ChatGroq  # imported only when used, to keep the server small
    extra = {"reasoning_effort": "low"} if s["model"].startswith("openai/gpt-oss") else {}  # quicker, fewer tokens
    return ChatGroq(model=s["model"], api_key=s["api_key"], temperature=0, timeout=40, max_retries=1, **extra)


# ---------------------------------------------------------------- facts the tools return (nothing personal)

def _minutes(delta) -> int:
    return int(delta.total_seconds() // 60)


def food_at_risk(db: Session) -> list[dict]:
    now = utcnow()
    out = []
    for f in db.scalars(select(FoodListing).where(FoodListing.status == ListingStatus.ACTIVE,
                                                  FoodListing.expires_at > now).order_by(FoodListing.expires_at)):
        esc = db.get(ListingEscalation, f.id)
        alerted = len(list(db.scalars(select(ListingNotification.agent_id).where(ListingNotification.listing_id == f.id))))
        open_backup = db.scalar(select(BackupRequest.id).where(BackupRequest.listing_id == f.id,
                                                              BackupRequest.status == "offered")) is not None
        rest = db.get(Account, f.restaurant_id)
        out.append({"listing_id": f.id, "food": f.food_type, "quantity": f"{f.quantity:g} {f.unit}",
                    "restaurant": rest.display_name if rest else "unknown",
                    "minutes_left": max(0, _minutes(f.expires_at - now)),
                    "minutes_since_posted": max(0, _minutes(now - f.created_at)),
                    "ngos_alerted": alerted, "escalation_stage": esc.stage if esc else "none",
                    "backup_request_waiting": open_backup})
    return out[:10]


def candidates(db: Session, listing_id: str) -> list[dict]:
    food = db.get(FoodListing, listing_id)
    if food is None or food.status != ListingStatus.ACTIVE:
        return []
    reach = listings.pickup_radius(db, food, listings.DEFAULT_RADIUS_KM)
    alerted = set(db.scalars(select(ListingNotification.agent_id).where(ListingNotification.listing_id == listing_id)))
    asked = set(db.scalars(select(BackupRequest.volunteer_id).where(BackupRequest.listing_id == listing_id)))
    out = []
    for acc, prof in db.execute(select(Account, NgoProfile).join(NgoProfile, NgoProfile.account_id == Account.id)
                                .where(Account.role == "ngo", Account.status == AccountStatus.VERIFIED)):
        km = road_km((prof.latitude, prof.longitude), (food.latitude, food.longitude))
        straight = km / 1.35
        if straight > backup_rules.EXTENDED_RADIUS_KM * 1.5:
            continue
        vol = db.get(BackupVolunteer, acc.id)
        busy = listings.active_assignment_count(db, acc.id) >= listings.MAX_ACTIVE_ASSIGNMENTS_PER_AGENT
        t = trust.ngo_trust(db, acc.id)
        out.append({"ngo_id": acc.id, "name": acc.display_name, "km_by_road": round(km, 1),
                    "travel_minutes": round(travel_minutes(km)), "available": bool(prof.available), "busy": busy,
                    "can_accept": bool(prof.available) and not busy and straight <= reach
                                  and not listings.id_check.expired(db, acc.id),
                    "backup_volunteer": bool(vol and vol.active),
                    "within_backup_limit": bool(vol and vol.active and straight <= vol.max_distance_km),
                    "already_alerted": acc.id in alerted, "already_asked_as_backup": acc.id in asked,
                    "trust_score": t["score"], "trust_confidence": t["confidence"]})
    return sorted(out, key=lambda c: c["travel_minutes"])[:12]


def history(db: Session, ngo_id: str) -> dict:
    acc = db.get(Account, ngo_id)
    if acc is None or acc.role != "ngo":
        return {"error": "unknown ngo_id"}
    t = trust.ngo_trust(db, ngo_id)
    return {"name": acc.display_name, "trust_score": t["score"], "confidence": t["confidence"],
            "history": t["reasons"], "flags": t["flags"]}


def check(db: Session, listing_id: str, action: str, ngo_id: str | None) -> str | None:
    """Why a suggestion is not allowed, or None if it is."""
    food = db.get(FoodListing, listing_id)
    if food is None or food.status != ListingStatus.ACTIVE:
        return "that listing_id is not food that is still waiting"
    if action not in ACTIONS:
        return f"action must be one of {', '.join(ACTIONS)}"
    if action in ("alert_ngo", "request_backup"):
        c = next((c for c in candidates(db, listing_id) if c["ngo_id"] == ngo_id), None)
        if c is None:
            return "ngo_id must be one returned by find_candidate_ngos for this food"
        if action == "alert_ngo" and not c["can_accept"]:
            return "this NGO cannot accept this food now (unavailable, busy or too far); choose another or escalate"
        if action == "request_backup" and not c["within_backup_limit"]:
            return "this NGO is not an opted-in backup collector within its own distance limit"
        if action == "request_backup" and (c["busy"] or c["already_asked_as_backup"]):
            return "this NGO is busy or was already asked as a backup collector"
    return None


# ---------------------------------------------------------------- the LangGraph agent

def build_graph(db: Session, llm, found: list[dict]):
    from langchain_core.tools import tool
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode, tools_condition

    @tool
    def list_food_at_risk() -> str:
        """Food that is still waiting for an NGO, most urgent first (minutes left, alerts sent, escalation stage)."""
        return json.dumps(food_at_risk(db))

    @tool
    def find_candidate_ngos(listing_id: str) -> str:
        """Verified NGOs near this food: travel minutes, availability, whether they can accept now, backup opt-in,
        whether they were already alerted, and their trust score."""
        return json.dumps(candidates(db, listing_id))

    @tool
    def get_ngo_history(ngo_id: str) -> str:
        """An NGO's trust score with the plain-language reasons behind it."""
        return json.dumps(history(db, ngo_id))

    @tool
    def submit_suggestion(listing_id: str, action: str, reason: str, ngo_id: str = "") -> str:
        """Give the host one suggestion for one food. action: alert_ngo, request_backup, escalate or wait.
        ngo_id is required for alert_ngo and request_backup."""
        if len(found) >= MAX_SUGGESTIONS:
            return "error: the limit of suggestions for this run is reached; stop now"
        if any(f["listing_id"] == listing_id for f in found):
            return "error: you already gave a suggestion for this food"
        problem = check(db, listing_id, action.strip(), ngo_id.strip() or None)
        if problem:
            return "error: " + problem
        found.append({"listing_id": listing_id, "action": action.strip(), "ngo_id": ngo_id.strip() or None,
                      "reason": " ".join(reason.split())[:500]})
        return "saved; the host will review it"

    tools = [list_food_at_risk, find_candidate_ngos, get_ngo_history, submit_suggestion]
    model = llm.bind_tools(tools)

    def coordinator(state: MessagesState):
        return {"messages": [model.invoke(state["messages"])]}

    g = StateGraph(MessagesState)
    g.add_node("coordinator", coordinator)
    g.add_node("tools", ToolNode(tools))
    g.add_edge(START, "coordinator")
    g.add_conditional_edges("coordinator", tools_condition)
    g.add_edge("tools", "coordinator")
    return g.compile()


_lock = threading.Lock()
_last_run = {"at": 0.0}


class Busy(Exception):
    pass


def run(db: Session, llm=None, *, by: str | None = None, bus=None) -> dict:
    """One coordinator run. Returns the new suggestions and the steps the model took."""
    llm = llm or default_llm()
    if llm is None:
        raise ValueError("the AI Coordinator is not set up: add FRS_GROQ_API_KEY to the server's settings")
    if not _lock.acquire(blocking=False):
        raise Busy("the AI Coordinator is already running")
    try:
        wait = MIN_SECONDS_BETWEEN_RUNS - (time.monotonic() - _last_run["at"])
        if wait > 0:
            raise Busy(f"please wait {int(wait) + 1} seconds before running it again")
        _last_run["at"] = time.monotonic()
        listings.expire_due(db)
        db.commit()
        if not food_at_risk(db):
            return {"summary": "No food is waiting, so there is nothing to coordinate.", "suggestions": [], "steps": []}
        from langchain_core.messages import HumanMessage, SystemMessage
        found: list[dict] = []
        graph = build_graph(db, llm, found)
        try:
            out = graph.invoke({"messages": [SystemMessage(SYSTEM), HumanMessage("Check the food that is waiting now.")]},
                               {"recursion_limit": MAX_STEPS})
            messages, stopped = out["messages"], None
        except Exception as exc:  # the model or the network failed, or the step limit was reached
            messages, stopped = [], type(exc).__name__
            ai_failed("AI coordinator", exc)
        steps = []
        for m in messages[2:]:
            for c in getattr(m, "tool_calls", None) or []:
                steps.append(f"called {c['name']}" + (f" for {c['args'].get('listing_id', '')[:8]}" if c['args'].get('listing_id') else ""))
        model_name = getattr(llm, "model_name", None) or getattr(llm, "model", None) or "test model"
        saved = []
        for f in found:
            s = AiSuggestion(listing_id=f["listing_id"], action=f["action"], ngo_id=f["ngo_id"], reason=f["reason"],
                             steps=steps[-20:], model=str(model_name)[:60])
            db.add(s)
            db.flush()
            saved.append(s)
            if bus is not None:
                bus.send(db, "ai-coordinator", "host", "ai_suggestion", listing_id=f["listing_id"],
                         action=f["action"], ngo_id=f["ngo_id"], reason=f["reason"])
        db.commit()
        final = next((m.content for m in reversed(messages) if getattr(m, "type", "") == "ai" and m.content), "")
        if stopped and not saved:
            summary = f"The AI model could not finish ({stopped}). The rule-based agents keep working as usual."
        else:
            summary = (final if isinstance(final, str) and final.strip() else
                       f"{len(saved)} suggestion{'' if len(saved) == 1 else 's'} for you to review.")
        return {"summary": summary[:400], "suggestions": [view(db, s) for s in saved], "steps": steps}
    finally:
        _lock.release()


# ---------------------------------------------------------------- the host decides

def view(db: Session, s: AiSuggestion) -> dict:
    food = db.get(FoodListing, s.listing_id)
    ngo = db.get(Account, s.ngo_id) if s.ngo_id else None
    return {"id": s.id, "listing_id": s.listing_id, "food": f"{food.food_type} ({food.quantity:g} {food.unit})" if food else None,
            "food_status": food.status if food else None, "action": s.action, "ngo": ngo.display_name if ngo else None,
            "reason": s.reason, "status": s.status, "steps": s.steps or [], "model": s.model, "created_at": s.created_at,
            "decided_at": s.decided_at}


def decide(db: Session, s: AiSuggestion, approve: bool, host_id: str | None, backup_agent=None) -> dict:
    if s.status != "pending":
        raise ValueError(f"this suggestion is already {s.status}")
    s.decided_at, s.decided_by = utcnow(), host_id
    if not approve:
        s.status = "dismissed"
        db.commit()
        return view(db, s)
    problem = check(db, s.listing_id, s.action, s.ngo_id)
    if problem:  # things changed since the suggestion was made
        s.status = "outdated"
        db.commit()
        raise ValueError("this suggestion no longer fits: " + problem)
    food = db.get(FoodListing, s.listing_id)
    if s.action == "alert_ngo":
        if db.scalar(select(ListingNotification).where(ListingNotification.listing_id == food.id,
                                                       ListingNotification.agent_id == s.ngo_id)) is None:
            c = next(c for c in candidates(db, food.id) if c["ngo_id"] == s.ngo_id)
            db.add(ListingNotification(listing_id=food.id, agent_id=s.ngo_id, distance_km=round(c["km_by_road"] / 1.35, 3)))
        notify(db, s.ngo_id, "food_nearby", f"Food needs a collector: {food.food_type}",
               f"{food.quantity:g} {food.unit}. The host asked you to check it. Open your feed to accept.", food.id)
    elif s.action == "request_backup":
        esc = db.get(ListingEscalation, food.id)
        if esc is None:
            esc = ListingEscalation(listing_id=food.id, stage="widened", reason="AI Coordinator suggestion approved by the host")
            db.add(esc)
        c = next(c for c in candidates(db, food.id) if c["ngo_id"] == s.ngo_id)
        db.add(BackupRequest(listing_id=food.id, volunteer_id=s.ngo_id, distance_km=round(c["km_by_road"], 2),
                             eta_minutes=c["travel_minutes"]))
        esc.stage, esc.updated_at = "backup_requested", utcnow()
        notify(db, s.ngo_id, "backup_request", f"Backup collection requested: {food.food_type}",
               f"{food.quantity:g} {food.unit}. Please answer within {backup_rules.BACKUP_RESPONSE_MINUTES} minutes.", food.id)
    elif s.action == "escalate":
        if backup_agent is None:
            raise ValueError("the Backup agent is not available")
        backup_agent.escalate_now(db, food, by="host (AI Coordinator suggestion)")
    s.status = "approved"
    db.commit()
    return view(db, s)


def overview(db: Session) -> dict:
    s = settings()
    rows = db.scalars(select(AiSuggestion).order_by(AiSuggestion.created_at.desc()).limit(30))
    return {"configured": bool(s["api_key"]), "model": s["model"], "provider": "Groq", "framework": "LangGraph",
            "suggestions": [view(db, r) for r in rows]}
