"""NGO portal backend (port 8003). Photo verification, availability, collection and delivery come in later phases."""
from __future__ import annotations

from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Response, UploadFile
from pydantic import BaseModel

from portals.common import MAX_UPLOAD_BYTES, create_portal_app, default_core_client, document_response
from shared.core_client import CoreClient

STATIC = Path(__file__).resolve().parent / "static"


PICKUP_ACTIONS = ("start", "arrive", "release", "inspection", "deliver", "store", "dispose")


class AvailabilityIn(BaseModel):
    available: bool


def create_ngo_app(core: CoreClient, jwt_secret: str, **kwargs) -> FastAPI:
    app = create_portal_app(portal="ngo", core=core, jwt_secret=jwt_secret, static_dir=STATIC,
                            allow_registration=True, title="FRS NGO portal", **kwargs)
    agent = app.state.current_account

    @app.put("/api/availability")
    def set_availability(body: AvailabilityIn, account: dict = Depends(agent)):
        """Module 3/5: the NGO agent marks themselves available (green) or unavailable (red)."""
        return core.set_availability(account["id"], body.available)

    # ---- Phase 3 (Module 7): nearby food feed and accept
    @app.get("/api/feed")
    def feed(account: dict = Depends(agent)):
        return core.agent_feed(account["id"])

    @app.post("/api/listings/{listing_id}/accept")
    def accept(listing_id: str, account: dict = Depends(agent)):
        return core.accept_listing(listing_id, account["id"])

    @app.get("/api/pickups")
    def pickups(account: dict = Depends(agent)):
        return core.agent_pickups(account["id"])

    @app.get("/api/listings/{listing_id}/photo")
    def photo(listing_id: str, account: dict = Depends(agent)):
        return document_response(*core.listing_photo(listing_id, viewer_id=account["id"]))

    # ---- Phase 4 (Modules 8, 9): pickup steps, food check, delivery, storage
    @app.post("/api/pickups/{listing_id}/{action}")
    def pickup_action(listing_id: str, action: str, body: dict | None = None, account: dict = Depends(agent)):
        if action not in PICKUP_ACTIONS:
            raise HTTPException(status_code=404, detail="unknown action")
        return core.pickup_action(listing_id, action, account["id"], body)

    @app.post("/api/listings/{listing_id}/delivery-photos", status_code=201)
    async def add_delivery_photos(listing_id: str, photos: list[UploadFile] = File(...), account: dict = Depends(agent)):
        if len(photos) != 2:
            raise HTTPException(status_code=422, detail="take 2 photos of the delivery")
        out = []
        for p in photos:
            blob = await p.read(MAX_UPLOAD_BYTES + 1)
            if len(blob) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="the photo is larger than 5 MB")
            out.append((p.filename or "photo", blob, p.content_type or "application/octet-stream"))
        return core.add_delivery_photos(listing_id, account["id"], out)

    @app.get("/api/listings/{listing_id}/delivery-photos/{photo_id}")
    def delivery_photo(listing_id: str, photo_id: str, account: dict = Depends(agent)):
        return document_response(*core.delivery_photo(listing_id, photo_id, viewer_id=account["id"]))

    # ---- Phase 5 (Module 10): live location sharing for the host map
    @app.put("/api/location")
    def put_location(body: dict, account: dict = Depends(agent)):
        return core.put_location(account["id"], body)

    @app.delete("/api/location", status_code=204)
    def stop_location(account: dict = Depends(agent)):
        core.stop_location(account["id"])
        return Response(status_code=204)

    @app.get("/api/location")
    def get_location(account: dict = Depends(agent)):
        return core.get_location(account["id"])

    # ---- Phase 6 (Module 11): pickup routes and backup collections
    @app.get("/api/pickups/{listing_id}/route")
    def pickup_route(listing_id: str, account: dict = Depends(agent)):
        return core.pickup_route(listing_id, account["id"])

    @app.get("/api/backup")
    def get_backup(account: dict = Depends(agent)):
        return core.get_backup(account["id"])

    @app.put("/api/backup")
    def put_backup(body: dict, account: dict = Depends(agent)):
        return core.put_backup(account["id"], body)

    @app.get("/api/backup-requests")
    def backup_requests(account: dict = Depends(agent)):
        return core.backup_requests(account["id"])

    @app.post("/api/backup-requests/{request_id}/{action}")
    def backup_request_action(request_id: str, action: str, account: dict = Depends(agent)):
        if action not in ("accept", "decline"):
            raise HTTPException(status_code=404, detail="unknown action")
        return core.backup_request_action(request_id, action, account["id"])

    @app.get("/api/recipients")
    def recipients(account: dict = Depends(agent)):
        return core.recipients(account["id"])

    @app.post("/api/recipients", status_code=201)
    def add_recipient(body: dict, account: dict = Depends(agent)):
        return core.add_recipient(account["id"], body)

    @app.put("/api/recipients/{recipient_id}/location")
    def set_recipient_location(recipient_id: str, body: dict, account: dict = Depends(agent)):
        return core.set_recipient_location(account["id"], recipient_id, body)

    @app.get("/api/needs")
    def get_needs(account: dict = Depends(agent)):
        return core.needs(account["id"])

    @app.put("/api/needs")
    def put_needs(body: dict, account: dict = Depends(agent)):
        return core.put_needs(account["id"], body)

    @app.get("/api/storage")
    def storage(account: dict = Depends(agent)):
        return core.storage(account["id"])

    @app.post("/api/storage/{item_id}/{action}")
    def storage_action(item_id: str, action: str, body: dict, account: dict = Depends(agent)):
        if action not in ("distribute", "dispose"):
            raise HTTPException(status_code=404, detail="unknown action")
        return core.storage_action(item_id, action, account["id"], body)


    # ---- Chat with the other side of a pickup
    @app.get("/api/listings/{listing_id}/chat")
    def chat_messages(listing_id: str, account: dict = Depends(agent)):
        return core.chat_messages(listing_id, account["id"])

    @app.post("/api/listings/{listing_id}/chat", status_code=201)
    def send_chat_message(listing_id: str, body: dict, account: dict = Depends(agent)):
        return core.send_chat_message(listing_id, account["id"], body)

    # ---- Help button (top right): report a problem with an order to the support team
    @app.get("/api/help")
    def my_help(account: dict = Depends(agent)):
        return core.my_help(account["id"])

    @app.post("/api/help", status_code=201)
    def ask_help(body: dict, account: dict = Depends(agent)):
        return core.ask_help(account["id"], body)

    return app


def build_default_app() -> FastAPI:
    core, s = default_core_client("ngo")
    return create_ngo_app(core, s.jwt_secrets["ngo"], cookie_secure=s.cookie_secure,
                          session_ttl_seconds=s.session_ttl_seconds,
                          landing_url=s.landing_url, public_url=s.portal_urls["ngo"])
