"""Writes why a Groq call failed to the server log. The portals only say that AI is unavailable, so without this
a retired model or a wrong key looks the same as a slow network. Never logs the key, the question or the picture."""
from __future__ import annotations

import logging

log = logging.getLogger("uvicorn.error")
HINT = {401: "the key was refused", 403: "the key may not use this model", 404: "the model does not exist any more",
        413: "the request is too big for the plan", 429: "the free limit is used up for now"}


def ai_failed(what: str, exc: Exception) -> None:
    code = getattr(getattr(exc, "response", None), "status_code", None)
    log.warning("AI call failed (%s): %s, status %s%s", what, type(exc).__name__, code,
                f" - {HINT[code]}" if code in HINT else "")
