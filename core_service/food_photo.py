"""Food photo check: Groq's free vision model looks at the photo a restaurant posts and says whether it shows food.

A photo that is clearly not food (a screenshot, a map, a selfie, a document...) is refused with a request for a
valid food photo. The check never blocks posting when it cannot run: without FRS_GROQ_API_KEY, for a photo too
big to send, or when the AI call fails, the photo is accepted as before (the NGO still checks the food at pickup).
"""
from __future__ import annotations

import json
import os
import re

from . import id_check
from .ai_log import ai_failed

PROMPT = ("Look at this photo. Does it show real food or drink that could be given away (cooked dishes, rice, bread, "
          "curries, snacks, fruit, vegetables, raw ingredients, packed or boxed food)? Screenshots, maps, documents, "
          "people, animals, objects and empty plates or containers are not food. "
          'Answer with JSON only: {"is_food": true or false}.')

NOT_FOOD_MESSAGE = ("This photo doesn't look like food. Please post a valid photo - a clear picture of the food "
                    "you are giving")


def parse_answer(text: str) -> str | None:
    """The model's reply -> "food" / "not_food" / None (could not tell)."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        ans = json.loads(m.group(0)) if m else {}
    except ValueError:
        ans = {}
    if ans.get("is_food") is True:
        return "food"
    if ans.get("is_food") is False:
        return "not_food"
    return None


def check_photo(data: bytes, content_type: str) -> str | None:
    if not os.environ.get("FRS_GROQ_API_KEY", "").strip():
        return None
    if not content_type.startswith("image/") or len(data) > id_check.MAX_IMAGE_BYTES:
        return None
    try:
        return parse_answer(id_check._ask_groq(data, content_type, PROMPT))
    except Exception as exc:  # network, quota, model change - never block posting
        ai_failed("food photo", exc)
        return None


reader = check_photo  # tests replace this
