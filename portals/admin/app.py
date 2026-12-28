"""Admin / Host portal backend (port 8001). No self-registration: host accounts are created by the project team."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import Depends, FastAPI, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from portals.common import create_portal_app, default_core_client, document_response
from shared.core_client import CoreClient

STATIC = Path(__file__).resolve().parent / "static"


class TrustDecision(BaseModel):
    revision: int
    decision: str
    explanation: str = Field(min_length=3, max_length=500)


class NoteIn(BaseModel):
    note: str = Field(max_length=2000)


class EditDecision(BaseModel):
    accept: bool
    note: str | None = Field(default=None, max_length=2000)
    expires_on: str | None = Field(default=None, max_length=10)
    no_expiry: bool = False


class EraseIn(BaseModel):
    confirm: str = Field(max_length=20)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=300)


class ChatTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=4000)


class ChatIn(BaseModel):
    message: str = Field(min_length=2, max_length=500)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


class ReviewIn(BaseModel):
    decision: str = Field(max_length=20)
    note: str | None = Field(default=None, max_length=2000)


def create_admin_app(core: CoreClient, jwt_secret: str, **kwargs) -> FastAPI:
    app = create_portal_app(portal="admin", core=core, jwt_secret=jwt_secret, static_dir=STATIC,
                            allow_registration=False, title="FRS Admin / Host portal", **kwargs)
    host = app.state.current_account

    @app.get("/api/accounts")
    def accounts(role: str | None = None, status: str | None = None, _: dict = Depends(host)):
        return core.list_accounts(role=role, status=status)

    @app.get("/api/events")
    def events(limit: int = Query(default=50, ge=1, le=500), _: dict = Depends(host)):
        return core.list_events(limit=limit)

    # ---- Phase 2: verification queue, decisions, evidence viewer, agent directory
    @app.get("/api/review-queue")
    def review_queue(status: str = "under_review", _: dict = Depends(host)):
        return core.review_queue(status)

    @app.get("/api/accounts/{account_id}/onboarding")
    def onboarding(account_id: str, _: dict = Depends(host)):
        return core.get_onboarding(account_id)

    @app.post("/api/accounts/{account_id}/review")
    def review(account_id: str, body: ReviewIn, me: dict = Depends(host)):
        return core.review(account_id, body.decision, body.note, reviewer_id=me["id"])

    @app.put("/api/documents/{doc_id}/expiry")
    def set_document_expiry(doc_id: str, body: dict, me: dict = Depends(host)):
        return core.set_document_expiry(doc_id, {"expires_on": body.get("expires_on"),
                                                 "no_expiry": body.get("no_expiry", False), "reviewer_id": me["id"]})

    @app.get("/api/document-edits")
    def document_edits(_: dict = Depends(host)):
        return core.document_edits()

    @app.post("/api/document-edits/{edit_id}/decision")
    def decide_document_edit(edit_id: str, body: EditDecision, me: dict = Depends(host)):
        return core.decide_document_edit(edit_id, {**body.model_dump(), "reviewer_id": me["id"]})

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: str, _: dict = Depends(host)):
        data, ctype = core.document_content(doc_id)
        return document_response(data, ctype)

    @app.get("/api/ngo-directory")
    def ngo_directory(_: dict = Depends(host)):
        return core.ngo_directory()

    # ---- Phase 3: all food listings for host oversight
    @app.get("/api/listings")
    def listings(status: str | None = None, _: dict = Depends(host)):
        return core.all_listings(status)

    # ---- Phase 10: privacy & retention
    @app.get("/api/privacy")
    def privacy(_: dict = Depends(host)):
        return core.privacy_policy()

    @app.post("/api/privacy/purge")
    def privacy_purge(_: dict = Depends(host)):
        return core.privacy_purge()

    @app.get("/api/privacy/accounts/{account_id}/export")
    def export_account(account_id: str, _: dict = Depends(host)):
        data = core.export_account(account_id)
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="account-{account_id}.json"',
                                           "Cache-Control": "private, no-store"})

    @app.post("/api/privacy/accounts/{account_id}/erase")
    def erase_account(account_id: str, body: EraseIn, me: dict = Depends(host)):
        return core.erase_account(account_id, body.confirm, me["id"])

    # ---- Phase 9: learned dispatch (host controls it)
    @app.get("/api/learned-dispatch")
    def learned_dispatch(_: dict = Depends(host)):
        return core.learned_dispatch()

    @app.post("/api/learned-dispatch/train")
    def train_dispatch(body: dict, _: dict = Depends(host)):
        return core.train_dispatch(int(body.get("episodes", 300)))

    @app.put("/api/learned-dispatch")
    def switch_dispatch(body: dict, me: dict = Depends(host)):
        return core.switch_dispatch(bool(body.get("enabled")), me["id"])

    # ---- Phase 8: simulator and evaluation report
    @app.post("/api/simulation/run")
    def run_simulation(body: dict, _: dict = Depends(host)):
        return core.run_simulation(body)

    @app.post("/api/simulation/run-real")
    def run_simulation_real(_: dict = Depends(host)):
        return core.run_simulation_real()

    # ---- AI Coordinator (LangGraph + Groq): suggestions the host approves or dismisses
    @app.get("/api/ai-coordinator")
    def ai_overview(_: dict = Depends(host)):
        return core.ai_coordinator()

    @app.get("/api/help")
    def help_tickets(status: str | None = None, _: dict = Depends(host)):
        return core.help_tickets(status)

    @app.post("/api/help/{ticket_id}/resolve")
    def resolve_help(ticket_id: str, body: dict, me: dict = Depends(host)):
        return core.resolve_help(ticket_id, body, me["id"])

    @app.post("/api/ai-coordinator/run")
    def ai_run(_: dict = Depends(host)):
        return core.run_ai_coordinator()

    @app.post("/api/ai-coordinator/suggestions/{suggestion_id}/{decision}")
    def ai_decide(suggestion_id: str, decision: str, me: dict = Depends(host)):
        return core.decide_ai_suggestion(suggestion_id, decision, me["id"])

    # ---- "Ask the system": answers from our own records and rules (host only)
    @app.post("/api/assistant/ask")
    def ask(body: AskIn, _: dict = Depends(host)):
        return core.ask_assistant(body.question)

    # ---- Chatbot (RAG): rules, guide and live records + Groq, with sources (host only)
    @app.get("/api/assistant/chat")
    def chat_info(_: dict = Depends(host)):
        return core.chat_info()

    @app.post("/api/assistant/chat")
    def chat(body: ChatIn, _: dict = Depends(host)):
        return core.chat(body.message, [t.model_dump() for t in body.history])

    # ---- Phase 7: trust scores (decision support for the host only)
    @app.get("/api/trust")
    def trust_overview(_: dict = Depends(host)):
        return core.trust_overview()

    @app.post("/api/trust/reviews/{outcome_id}")
    def review_trust(outcome_id: int, body: TrustDecision, me: dict = Depends(host)):
        return core.review_trust(outcome_id, reviewer=me["id"], **body.model_dump())

    @app.post("/api/trust/{account_id}/notes", status_code=201)
    def trust_note(account_id: str, body: NoteIn, me: dict = Depends(host)):
        return core.add_trust_note(account_id, body.note, me["id"])

    # ---- Phase 6: agent system oversight
    @app.get("/api/agent-system")
    def agent_system(_: dict = Depends(host)):
        return core.agent_system()

    @app.post("/api/agent-system/run")
    def run_agents(_: dict = Depends(host)):
        return core.run_agents()

    @app.post("/api/listings/{listing_id}/escalate")
    def escalate(listing_id: str, _: dict = Depends(host)):
        return core.escalate_listing(listing_id)

    # ---- Receivers: the private link that shows a receiving place its delivery code
    @app.get("/api/receivers")
    def receivers(_: dict = Depends(host)):
        return core.receivers()

    @app.post("/api/receivers/{recipient_id}/link")
    def receiver_link(recipient_id: str, me: dict = Depends(host)):
        return core.receiver_link(recipient_id, me["id"])

    @app.get("/api/risk")
    def risk(_: dict = Depends(host)):
        return core.risk()

    @app.get("/api/map")
    def host_map(_: dict = Depends(host)):
        return core.host_map()

    @app.get("/api/storage")
    def storage(_: dict = Depends(host)):
        return core.all_storage()

    @app.get("/api/listings/{listing_id}/delivery-photos/{photo_id}")
    def delivery_photo(listing_id: str, photo_id: str, _: dict = Depends(host)):
        return document_response(*core.delivery_photo(listing_id, photo_id))

    @app.get("/api/listings/{listing_id}/photo")
    def listing_photo(listing_id: str, _: dict = Depends(host)):
        return document_response(*core.listing_photo(listing_id))

    return app


def host_emails_from_env() -> set[str] | None:
    """FRS_HOST_EMAILS=host@gmail.com[,second@gmail.com]: the only addresses allowed into the host portal."""
    raw = os.environ.get("FRS_HOST_EMAILS", "")
    emails = {e.strip().lower() for e in raw.split(",") if e.strip()}
    return emails or None


def build_default_app() -> FastAPI:
    core, s = default_core_client("admin")
    return create_admin_app(core, s.jwt_secrets["admin"], cookie_secure=s.cookie_secure,
                            session_ttl_seconds=s.session_ttl_seconds,
                            landing_url=s.landing_url, public_url=s.portal_urls["admin"],
                            allowed_emails=host_emails_from_env())
