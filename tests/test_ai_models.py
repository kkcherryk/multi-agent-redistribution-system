"""What is really sent to Groq (the network is replaced): current models, and a clear log line when a call fails."""
import json
import logging

import httpx
import pytest

from core_service import ai_coordinator, food_photo, id_check

RETIRED = ("llama-3.3-70b-versatile", "llama-3.1-8b-instant", "llama-4-scout", "qwen3-32b", "qwen3.6-27b")


@pytest.fixture
def groq(monkeypatch):
    """Answers every request with `reply` and keeps what was sent."""
    monkeypatch.setenv("FRS_GROQ_API_KEY", "test-key-not-real")
    for name in ("FRS_GROQ_MODEL", "FRS_GROQ_VISION_MODEL"):
        monkeypatch.delenv(name, raising=False)
    box = {"sent": [], "status": 200, "text": "ok"}

    def send(self, request, **_):
        box["sent"].append((str(request.url), json.loads(request.content)))
        body = {"id": "x", "object": "chat.completion", "created": 1, "model": "m", "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": box["text"]}}]}
        return httpx.Response(box["status"], json=body if box["status"] == 200 else {"error": {"message": "no"}},
                              request=request)
    monkeypatch.setattr(httpx.Client, "send", send)
    return box


def test_default_models_are_not_retired():
    for model in (ai_coordinator.DEFAULT_MODEL, id_check.DEFAULT_VISION_MODEL):
        assert not any(old in model for old in RETIRED), model


def test_text_model_request(groq):
    assert ai_coordinator.default_llm().invoke("hello").content == "ok"
    url, sent = groq["sent"][0]
    assert url == "https://api.groq.com/openai/v1/chat/completions"
    assert sent["model"] == "openai/gpt-oss-120b" and sent["reasoning_effort"] == "low"


def test_other_text_models_get_no_reasoning_setting(groq, monkeypatch):
    monkeypatch.setenv("FRS_GROQ_MODEL", "some/other-model")
    ai_coordinator.default_llm().invoke("hello")
    assert groq["sent"][0][1].get("reasoning_effort") is None


def test_photo_request_and_answers(groq):
    groq["text"] = '{"is_food": false}'
    assert food_photo.check_photo(b"picture", "image/jpeg") == "not_food"
    sent = groq["sent"][0][1]
    assert sent["model"] == "qwen/qwen3.8-27b" and sent["reasoning_effort"] == "none"
    assert sent["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    groq["text"] = '{"has_expiry": true, "expiry_date": "2030-01-31"}'
    status, when = id_check.read_expiry(b"picture", "image/png")
    assert status == "found" and when.isoformat() == "2030-01-31"


def test_failed_call_is_logged_without_the_key_and_blocks_nothing(groq, caplog):
    groq["status"] = 404
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        logging.getLogger("uvicorn.error").addHandler(caplog.handler)
        try:
            assert food_photo.check_photo(b"picture", "image/jpeg") is None
            assert id_check.read_expiry(b"picture", "image/jpeg") == ("unreadable", None)
        finally:
            logging.getLogger("uvicorn.error").removeHandler(caplog.handler)
    assert "food photo" in caplog.text and "status 404 - the model does not exist any more" in caplog.text
    assert "ID expiry" in caplog.text and "test-key-not-real" not in caplog.text
