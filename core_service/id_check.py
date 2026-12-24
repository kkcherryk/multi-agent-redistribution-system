"""Representative ID expiry (NGO agents).

When an NGO uploads its representative's ID picture, Groq's free vision model reads the expiry date printed on it
(only that - the answer is a date or "no expiry date"). IDs without an expiry date (for example Aadhaar or PAN)
never expire. One week before an ID expires the NGO may upload a new one, even though a verified account cannot
otherwise change its documents; once it has expired the NGO cannot take new pickups until a new, valid ID is
added. A PDF, a picture the AI cannot read, or no FRS_GROQ_API_KEY leaves the date to the host, who can also
correct any date the AI read.
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .ai_log import ai_failed
from .models import Account, Document

ID_KIND = "representative_id"
RENEW_DAYS = 7
DEFAULT_VISION_MODEL = "qwen/qwen3.8-27b"  # Groq retires models: see console.groq.com/docs/deprecations
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_IMAGE_BYTES = 3_500_000  # Groq accepts base64 pictures up to about 4 MB
KNOWN = ("found", "none", "host")  # statuses whose date (or lack of one) can be trusted

PROMPT = ("This is a picture of a person's identity document. Find its expiry date (it may be labelled Valid till, "
          "Valid upto, Expiry, Date of expiry, Expires or Validity). Do not use the date of birth or the date of issue. "
          'Answer with JSON only: {"has_expiry": true or false, "expiry_date": "YYYY-MM-DD" or null}. '
          "If the document has no expiry date at all, answer has_expiry false. If you cannot read it, answer "
          '{"has_expiry": null, "expiry_date": null}.')


def today() -> date:
    return datetime.now(timezone.utc).date()


def _ask_groq(data: bytes, content_type: str, prompt: str = PROMPT) -> str:
    import httpx
    key = os.environ.get("FRS_GROQ_API_KEY", "").strip()
    model = os.environ.get("FRS_GROQ_VISION_MODEL", "").strip() or DEFAULT_VISION_MODEL
    picture = f"data:{content_type};base64,{base64.b64encode(data).decode()}"
    extra = {"reasoning_effort": "none"} if model.startswith("qwen/") else {}  # else its thinking uses up the answer
    r = httpx.post(GROQ_URL, timeout=25, headers={"Authorization": f"Bearer {key}"}, json={
        **extra, "model": model, "temperature": 0, "max_completion_tokens": 60,
        "messages": [{"role": "user", "content": [{"type": "text", "text": prompt},
                                                  {"type": "image_url", "image_url": {"url": picture}}]}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def parse_answer(text: str) -> tuple[str, date | None]:
    """The model's reply -> ("found", date) / ("none", None) / ("unreadable", None)."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        ans = json.loads(m.group(0)) if m else {}
    except ValueError:
        ans = {}
    if ans.get("has_expiry") is False:
        return "none", None
    try:
        when = date.fromisoformat(str(ans.get("expiry_date") or "")[:10])
    except ValueError:
        return "unreadable", None
    return ("found", when) if date(2000, 1, 1) <= when <= date(2100, 1, 1) else ("unreadable", None)


def read_expiry(data: bytes, content_type: str) -> tuple[str | None, date | None]:
    """Ask the AI for the expiry date. Anything that goes wrong leaves the date to the host. Without
    FRS_GROQ_API_KEY the check is off: (None, None), and nothing waits for the host."""
    if not os.environ.get("FRS_GROQ_API_KEY", "").strip():
        return None, None
    if not content_type.startswith("image/") or len(data) > MAX_IMAGE_BYTES:
        return "unreadable", None
    try:
        return parse_answer(_ask_groq(data, content_type))
    except Exception as exc:  # network, quota, model change - never block the upload
        ai_failed("ID expiry", exc)
        return "unreadable", None


reader = read_expiry  # tests replace this


def check_document(doc: Document, data: bytes) -> None:
    doc.expiry_status, doc.expires_on = reader(data, doc.content_type)


# ---------------------------------------------------------------- state

def id_documents(db: Session, account_id: str) -> list[Document]:
    return list(db.scalars(select(Document).where(Document.account_id == account_id, Document.kind == ID_KIND)
                           .order_by(Document.created_at.desc())))


def state(db: Session, account: Account) -> dict | None:
    """The NGO's ID status, decided by the newest ID whose date is known (a picture still waiting for the host
    does not count yet, so uploading any picture cannot lift a block)."""
    if account.role != "ngo":
        return None
    docs = id_documents(db, account.id)
    if not docs:
        return None
    waiting = any(d.expiry_status == "unreadable" for d in docs[:1])
    known = next((d for d in docs if d.expiry_status in KNOWN), None)
    if known is None:  # older uploads from before this check, or only pictures waiting for the host
        return {"status": "waiting" if waiting else "unknown", "expires_on": None, "days_left": None,
                "can_upload": False, "waiting_for_host": waiting}
    if known.expires_on is None:
        status, days = "no_expiry", None
    else:
        days = (known.expires_on - today()).days
        status = "expired" if days < 0 else "renew" if days <= RENEW_DAYS else "valid"
    return {"status": status, "expires_on": known.expires_on, "days_left": days,
            "can_upload": status in ("renew", "expired") and not waiting, "waiting_for_host": waiting}


def expired(db: Session, account_id: str) -> bool:
    acc = db.get(Account, account_id)
    st = state(db, acc) if acc else None
    return bool(st and st["status"] == "expired")


def expired_message(st: dict) -> str:
    return (f"your ID expired on {st['expires_on']:%d/%m/%Y} - upload a new ID on your dashboard before taking "
            f"more pickups")


def send_reminders(db: Session) -> int:
    """Once per ID: tell the NGO a week before it expires, and again when it has expired."""
    from .models import Notification
    from .notifications import notify
    sent = 0
    for acc in db.scalars(select(Account).where(Account.role == "ngo", Account.status == "verified")):
        st = state(db, acc)
        if not st or st["status"] not in ("renew", "expired"):
            continue
        kind = "id_expired" if st["status"] == "expired" else "id_expiring"
        since = datetime.combine(st["expires_on"] - timedelta(days=RENEW_DAYS + 1), datetime.min.time(), timezone.utc)
        if db.scalar(select(Notification.id).where(Notification.account_id == acc.id, Notification.kind == kind,
                                                   Notification.created_at >= since).limit(1)):
            continue
        if kind == "id_expired":
            notify(db, acc.id, kind, "Your ID has expired",
                   f"The representative ID expired on {st['expires_on']:%d/%m/%Y}. You cannot take pickups until "
                   f"you upload a new ID on your dashboard.")
        else:
            notify(db, acc.id, kind, "Your ID expires soon",
                   f"The representative ID expires on {st['expires_on']:%d/%m/%Y}. Upload a new ID on your dashboard "
                   f"so you can keep collecting food.")
        sent += 1
    return sent
