"""HTTP client a portal backend uses to talk to the core data service."""
from __future__ import annotations

import httpx


class CoreError(Exception):
    def __init__(self, status_code: int, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class CoreUnavailable(Exception):
    pass


class CoreClient:
    def __init__(self, base_url: str, service_key: str, http: httpx.Client | None = None, timeout: float = 5.0):
        # ``http`` lets tests inject a client bound directly to the core ASGI app.
        self._http = http or httpx.Client(base_url=base_url, timeout=timeout)
        self._headers = {"X-Service-Key": service_key}

    def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            resp = self._http.request(method, path, headers=self._headers, **kwargs)
        except httpx.HTTPError as exc:
            raise CoreUnavailable(str(exc)) from exc
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise CoreError(resp.status_code, detail)
        return resp

    def _request(self, method: str, path: str, **kwargs):
        resp = self._send(method, path, **kwargs)
        return None if resp.status_code == 204 else resp.json()

    def health(self) -> dict:
        return self._request("GET", "/health")

    def register(self, **fields) -> dict:
        return self._request("POST", "/internal/accounts", json=fields)

    def verify_credentials(self, email: str, password: str) -> dict:
        return self._request("POST", "/internal/auth/verify", json={"email": email, "password": password})

    def find_for_signin(self, identifier: str, method: str | None = None) -> dict:
        """{"account": ..., "password_fp": ...} for the account an email/phone belongs to (404 if none)."""
        return self._request("POST", "/internal/auth/find", json={"identifier": identifier, "method": method})

    def set_password(self, account_id: str, password: str, expected_fp: str) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/password",
                             json={"password": password, "expected_fp": expected_fp})

    def get_account(self, account_id: str) -> dict:
        return self._request("GET", f"/internal/accounts/{account_id}")

    def list_accounts(self, role: str | None = None, status: str | None = None) -> list[dict]:
        params = {k: v for k, v in {"role": role, "status": status}.items() if v}
        return self._request("GET", "/internal/accounts", params=params)

    def list_events(self, limit: int = 50) -> list[dict]:
        return self._request("GET", "/internal/events", params={"limit": limit})

    # ---- Phase 2: onboarding, review, availability
    def get_onboarding(self, account_id: str) -> dict:
        return self._request("GET", f"/internal/accounts/{account_id}/onboarding")

    def put_profile(self, account_id: str, profile: dict) -> dict:
        return self._request("PUT", f"/internal/accounts/{account_id}/profile", json=profile)

    def upload_document(self, account_id: str, kind: str, filename: str, data: bytes, content_type: str) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/documents", data={"kind": kind},
                             files={"file": (filename, data, content_type or "application/octet-stream")})

    def delete_document(self, account_id: str, doc_id: str) -> None:
        self._request("DELETE", f"/internal/accounts/{account_id}/documents/{doc_id}")

    def ask_document_edit(self, account_id: str, doc_id: str, filename: str, data: bytes, content_type: str) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/documents/{doc_id}/edit",
                             files={"file": (filename, data, content_type or "application/octet-stream")})

    def cancel_document_edit(self, account_id: str, doc_id: str) -> None:
        self._request("DELETE", f"/internal/accounts/{account_id}/documents/{doc_id}/edit")

    def document_edits(self) -> list[dict]:
        return self._request("GET", "/internal/document-edits")

    def decide_document_edit(self, edit_id: str, body: dict) -> dict:
        return self._request("POST", f"/internal/document-edits/{edit_id}/decision", json=body)

    def document_content(self, doc_id: str, account_id: str | None = None) -> tuple[bytes, str]:
        params = {"account_id": account_id} if account_id else None
        resp = self._send("GET", f"/internal/documents/{doc_id}/content", params=params)
        return resp.content, resp.headers.get("content-type", "application/octet-stream")

    def submit_application(self, account_id: str) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/submit")

    def set_availability(self, account_id: str, available: bool) -> dict:
        return self._request("PUT", f"/internal/accounts/{account_id}/availability", json={"available": available})

    def review_queue(self, status: str = "under_review") -> list[dict]:
        return self._request("GET", "/internal/review-queue", params={"status": status})

    def set_document_expiry(self, doc_id: str, body: dict) -> dict:
        return self._request("PUT", f"/internal/documents/{doc_id}/expiry", json=body)

    def review(self, account_id: str, decision: str, note: str | None, reviewer_id: str) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/review",
                             json={"decision": decision, "note": note, "reviewer_id": reviewer_id})

    def ngo_directory(self) -> list[dict]:
        return self._request("GET", "/internal/ngo-directory")

    # ---- Phase 3: food listings and matching
    def create_listing(self, restaurant_id: str, data_json: str, filename: str, photo: bytes, content_type: str) -> dict:
        return self._request("POST", "/internal/listings", data={"restaurant_id": restaurant_id, "data": data_json},
                             files={"photo": (filename, photo, content_type or "application/octet-stream")})

    def restaurant_listings(self, restaurant_id: str) -> list[dict]:
        return self._request("GET", f"/internal/restaurants/{restaurant_id}/listings")

    def cancel_listing(self, listing_id: str, restaurant_id: str) -> dict:
        return self._request("POST", f"/internal/listings/{listing_id}/cancel", params={"restaurant_id": restaurant_id})

    def agent_feed(self, agent_id: str) -> dict:
        return self._request("GET", f"/internal/agents/{agent_id}/feed")

    def accept_listing(self, listing_id: str, agent_id: str) -> dict:
        return self._request("POST", f"/internal/listings/{listing_id}/accept", params={"agent_id": agent_id})

    def agent_pickups(self, agent_id: str) -> list[dict]:
        return self._request("GET", f"/internal/agents/{agent_id}/pickups")

    def listing_photo(self, listing_id: str, viewer_id: str | None = None) -> tuple[bytes, str]:
        params = {"viewer_id": viewer_id} if viewer_id else None
        resp = self._send("GET", f"/internal/listings/{listing_id}/photo", params=params)
        return resp.content, resp.headers.get("content-type", "application/octet-stream")

    def all_listings(self, status: str | None = None) -> list[dict]:
        return self._request("GET", "/internal/listings", params={"status": status} if status else None)

    # ---- Phase 4: pickup, inspection, delivery, storage
    def pickup_action(self, listing_id: str, action: str, agent_id: str, body: dict | None = None) -> dict:
        return self._request("POST", f"/internal/pickups/{listing_id}/{action}", params={"agent_id": agent_id},
                             json=body or {})

    def add_delivery_photos(self, listing_id: str, agent_id: str, photos: list[tuple[str, bytes, str]]) -> dict:
        return self._request("POST", f"/internal/listings/{listing_id}/delivery-photos", params={"agent_id": agent_id},
                             files=[("photos", p) for p in photos])

    def delivery_photo(self, listing_id: str, photo_id: str, viewer_id: str | None = None) -> tuple[bytes, str]:
        resp = self._send("GET", f"/internal/listings/{listing_id}/delivery-photos/{photo_id}",
                          params={"viewer_id": viewer_id} if viewer_id else None)
        return resp.content, resp.headers.get("content-type", "application/octet-stream")

    def recipients(self, agent_id: str) -> list[dict]:
        return self._request("GET", f"/internal/agents/{agent_id}/recipients")

    def add_recipient(self, agent_id: str, body: dict) -> dict:
        return self._request("POST", f"/internal/agents/{agent_id}/recipients", json=body)

    def set_recipient_location(self, agent_id: str, recipient_id: str, body: dict) -> dict:
        return self._request("PUT", f"/internal/agents/{agent_id}/recipients/{recipient_id}/location", json=body)

    def storage(self, agent_id: str) -> list[dict]:
        return self._request("GET", f"/internal/agents/{agent_id}/storage")

    def storage_action(self, item_id: str, action: str, agent_id: str, body: dict) -> dict:
        return self._request("POST", f"/internal/storage/{item_id}/{action}", params={"agent_id": agent_id}, json=body)

    def all_storage(self) -> list[dict]:
        return self._request("GET", "/internal/storage")

    # ---- Phase 5: live locations and host map
    def put_location(self, agent_id: str, body: dict) -> dict:
        return self._request("PUT", f"/internal/agents/{agent_id}/location", json=body)

    def stop_location(self, agent_id: str) -> None:
        self._request("DELETE", f"/internal/agents/{agent_id}/location")

    def get_location(self, agent_id: str) -> dict:
        return self._request("GET", f"/internal/agents/{agent_id}/location")

    def host_map(self) -> dict:
        return self._request("GET", "/internal/map")

    # ---- Phase 6: agents, backup collections, routes
    def get_backup(self, agent_id: str) -> dict:
        return self._request("GET", f"/internal/agents/{agent_id}/backup")

    def put_backup(self, agent_id: str, body: dict) -> dict:
        return self._request("PUT", f"/internal/agents/{agent_id}/backup", json=body)

    def backup_requests(self, agent_id: str) -> list[dict]:
        return self._request("GET", f"/internal/agents/{agent_id}/backup-requests")

    def backup_request_action(self, request_id: str, action: str, agent_id: str) -> dict:
        return self._request("POST", f"/internal/backup-requests/{request_id}/{action}", params={"agent_id": agent_id})

    def pickup_route(self, listing_id: str, agent_id: str) -> dict:
        return self._request("GET", f"/internal/pickups/{listing_id}/route", params={"agent_id": agent_id})

    def agent_system(self) -> dict:
        return self._request("GET", "/internal/agent-system")

    def run_agents(self) -> dict:
        return self._request("POST", "/internal/agent-system/run")

    def escalate_listing(self, listing_id: str) -> dict:
        return self._request("POST", f"/internal/listings/{listing_id}/escalate")

    # ---- Phase 7: trust assessment (host only)
    def own_trust(self, account_id: str) -> dict:
        return self._request("GET", f"/internal/trust/profile/{account_id}")

    def review_trust(self, outcome_id: int, **fields) -> dict:
        return self._request("POST", f"/internal/trust/reviews/{outcome_id}", json=fields)

    def trust_overview(self) -> dict:
        return self._request("GET", "/internal/trust")

    def ai_coordinator(self) -> dict:
        return self._request("GET", "/internal/ai-coordinator")

    def run_ai_coordinator(self) -> dict:  # the model takes a few seconds
        return self._request("POST", "/internal/ai-coordinator/run", timeout=90)

    def decide_ai_suggestion(self, suggestion_id: str, decision: str, host_id: str) -> dict:
        return self._request("POST", f"/internal/ai-coordinator/suggestions/{suggestion_id}/{decision}",
                             params={"host_id": host_id})

    # ---- Help requests
    def my_help(self, account_id: str) -> dict:
        return self._request("GET", f"/internal/accounts/{account_id}/help")

    def ask_help(self, account_id: str, body: dict) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/help", json=body)

    def help_tickets(self, status: str | None = None) -> dict:
        return self._request("GET", "/internal/help", params={"status": status} if status else None)

    def resolve_help(self, ticket_id: str, body: dict, host_id: str) -> dict:
        return self._request("POST", f"/internal/help/{ticket_id}/resolve", params={"host_id": host_id}, json=body)

    def ask_assistant(self, question: str) -> dict:
        return self._request("POST", "/internal/assistant/ask", json={"question": question})

    def chat_info(self) -> dict:
        return self._request("GET", "/internal/assistant/chat")

    def chat(self, message: str, history: list[dict]) -> dict:  # the AI model can take a while to answer
        return self._request("POST", "/internal/assistant/chat", json={"message": message, "history": history},
                             timeout=60)

    def add_trust_note(self, account_id: str, note: str, author_id: str) -> dict:
        return self._request("POST", f"/internal/trust/{account_id}/notes", json={"note": note, "author_id": author_id})

    # ---- Phase 8: simulation (can take ~30 s, so a longer timeout)
    def run_simulation(self, settings: dict) -> dict:
        return self._request("POST", "/internal/simulation/run", json=settings, timeout=120)

    def run_simulation_real(self) -> dict:
        return self._request("POST", "/internal/simulation/run-real", timeout=120)

    # ---- Phase 9: learned dispatch (training takes ~15-30 s)
    def learned_dispatch(self) -> dict:
        return self._request("GET", "/internal/learned-dispatch")

    def train_dispatch(self, episodes: int) -> dict:
        return self._request("POST", "/internal/learned-dispatch/train", json={"episodes": episodes}, timeout=300)

    def switch_dispatch(self, enabled: bool, host_id: str) -> dict:
        return self._request("PUT", "/internal/learned-dispatch", json={"enabled": enabled, "host_id": host_id})

    # ---- Phase 10: notifications (each portal reads only its own users' inboxes)
    def notifications(self, account_id: str, limit: int = 20) -> dict:
        return self._request("GET", f"/internal/accounts/{account_id}/notifications", params={"limit": limit})

    def mark_notifications_read(self, account_id: str, ids: list[int] | None) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/notifications/read", json={"ids": ids})

    # ---- Phase 10: privacy & retention (host only)
    def privacy_policy(self) -> dict:
        return self._request("GET", "/internal/privacy")

    def privacy_purge(self) -> dict:
        return self._request("POST", "/internal/privacy/purge")

    def export_account(self, account_id: str) -> dict:
        return self._request("GET", f"/internal/privacy/accounts/{account_id}/export")

    def erase_account(self, account_id: str, confirm: str, host_id: str) -> dict:
        return self._request("POST", f"/internal/privacy/accounts/{account_id}/erase",
                             json={"confirm": confirm, "host_id": host_id})

    # ---- chat between the restaurant and the NGO on a pickup
    def chat_messages(self, listing_id: str, account_id: str) -> dict:
        return self._request("GET", f"/internal/listings/{listing_id}/chat", params={"account_id": account_id})

    def send_chat_message(self, listing_id: str, account_id: str, body: dict) -> dict:
        return self._request("POST", f"/internal/listings/{listing_id}/chat", params={"account_id": account_id},
                             json=body)

    # ---- proof of delivery, meals needed, donation records, phone alerts
    def receivers(self) -> list[dict]:
        return self._request("GET", "/internal/receivers")

    def receiver_link(self, recipient_id: str, host_id: str) -> dict:
        return self._request("POST", f"/internal/receivers/{recipient_id}/link", params={"host_id": host_id})

    def risk(self) -> dict:
        return self._request("GET", "/internal/risk")

    def needs(self, agent_id: str) -> dict:
        return self._request("GET", f"/internal/agents/{agent_id}/needs")

    def put_needs(self, agent_id: str, body: dict) -> dict:
        return self._request("PUT", f"/internal/agents/{agent_id}/needs", json=body)

    def needs_nearby(self, restaurant_id: str) -> dict:
        return self._request("GET", f"/internal/restaurants/{restaurant_id}/needs-nearby")

    def donation_record(self, listing_id: str, account_id: str | None = None) -> bytes:
        return self._send("GET", f"/internal/listings/{listing_id}/record",
                          params={"account_id": account_id} if account_id else None).content

    def donation_records(self, account_id: str | None = None) -> bytes:
        return self._send("GET", "/internal/donation-records",
                          params={"account_id": account_id} if account_id else None).content

    def push_key(self, account_id: str) -> dict:
        return self._request("GET", f"/internal/accounts/{account_id}/push")

    def push_on(self, account_id: str, body: dict) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/push", json=body)

    def push_off(self, account_id: str, body: dict) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/push/off", json=body)

    def push_test(self, account_id: str) -> dict:
        return self._request("POST", f"/internal/accounts/{account_id}/push/test", timeout=30)
