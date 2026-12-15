"""AI Coordinator: the LangGraph loop with a scripted stand-in for the Groq model (no key or internet needed)."""
import json

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from core_service import ai_coordinator
from tests.test_agents import MID, age_listing, run_agents
from tests.test_listings import post, world  # noqa: F401  (fixture)


class ScriptedModel(BaseChatModel):
    """Behaves like a tool-calling LLM: list food -> find NGOs -> submit -> finish. ``choose`` picks the NGO."""
    choose: object = None
    seen: list = []

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        tools = [m for m in messages if isinstance(m, ToolMessage)]
        def call(name, **args):
            return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{len(tools)}"}])
        if not tools:
            msg = call("list_food_at_risk")
        elif tools[-1].name == "list_food_at_risk":
            food = json.loads(tools[-1].content)[0]
            self._food = food["listing_id"]
            msg = call("find_candidate_ngos", listing_id=food["listing_id"])
        elif tools[-1].name == "find_candidate_ngos":
            ngo = self.choose(json.loads(tools[-1].content))
            msg = call("submit_suggestion", listing_id=self._food, action="alert_ngo", ngo_id=ngo,
                       reason="Closest NGO that can accept; plenty of time left.")
        elif tools[-1].name == "submit_suggestion" and tools[-1].content.startswith("error"):
            msg = call("submit_suggestion", listing_id=self._food, action="escalate", reason="Nobody suitable.")
        else:
            msg = AIMessage(content="One suggestion is ready for the host.")
        return ChatResult(generations=[ChatGeneration(message=msg)])


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(ai_coordinator, "MIN_SECONDS_BETWEEN_RUNS", 0)


def run(core_app, choose):
    with core_app.state.SessionLocal() as db:
        return ai_coordinator.run(db, ScriptedModel(choose=choose), bus=core_app.state.runtime.bus)


def test_off_without_a_key(world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("FRS_GROQ_API_KEY", raising=False)
    d = world["host"].get("/api/ai-coordinator").json()
    assert d["configured"] is False and d["framework"] == "LangGraph" and d["suggestions"] == []
    r = world["host"].post("/api/ai-coordinator/run")
    assert r.status_code == 409 and "FRS_GROQ_API_KEY" in r.json()["detail"]


def test_suggest_then_host_approves(core_app, world):  # noqa: F811
    post(world["rest"])
    out = run(core_app, lambda c: next(x["ngo_id"] for x in c if x["can_accept"]))
    assert out["summary"] == "One suggestion is ready for the host."
    assert out["steps"][:2] == ["called list_food_at_risk", out["steps"][1]] and "find_candidate_ngos" in out["steps"][1]
    s = out["suggestions"][0]
    assert s["action"] == "alert_ngo" and s["status"] == "pending" and s["ngo"].startswith("NGO ")
    listed = world["host"].get("/api/ai-coordinator").json()["suggestions"]
    assert [x["id"] for x in listed] == [s["id"]]
    topics = [m["topic"] for m in world["host"].get("/api/agent-system").json()["messages"]]
    assert "ai_suggestion" in topics
    r = world["host"].post(f"/api/ai-coordinator/suggestions/{s['id']}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved"
    titles = [n["title"] for n in world["ngo"].get("/api/notifications").json()["items"]]
    assert any(t.startswith("Food needs a collector") for t in titles)
    again = world["host"].post(f"/api/ai-coordinator/suggestions/{s['id']}/approve")
    assert again.status_code == 409


def test_invalid_choice_is_refused_and_the_model_corrects_itself(core_app, world):  # noqa: F811
    post(world["rest"])
    out = run(core_app, lambda c: "not-a-real-ngo")
    s = out["suggestions"][0]
    assert s["action"] == "escalate" and s["ngo"] is None
    assert out["steps"].count("called submit_suggestion for " + s["listing_id"][:8]) == 2


def test_an_ngo_that_cannot_accept_cannot_be_alerted(core_app, world):  # noqa: F811
    far = world["make_ngo"]("far-ai@example.org", location=MID)  # 7 km away, food not escalated
    lid = post(world["rest"]).json()["id"]
    with core_app.state.SessionLocal() as db:
        far_id = far.get("/api/me").json()["id"]
        assert "cannot accept" in ai_coordinator.check(db, lid, "alert_ngo", far_id)
        assert ai_coordinator.check(db, lid, "teleport", None).startswith("action must be one of")


def test_dismiss_and_outdated(core_app, world):  # noqa: F811
    lid = post(world["rest"]).json()["id"]
    first = run(core_app, lambda c: c[0]["ngo_id"])["suggestions"][0]
    assert world["host"].post(f"/api/ai-coordinator/suggestions/{first['id']}/dismiss").json()["status"] == "dismissed"
    second = run(core_app, lambda c: c[0]["ngo_id"])["suggestions"][0]
    assert world["ngo"].post(f"/api/listings/{lid}/accept").status_code == 200   # someone took the food meanwhile
    r = world["host"].post(f"/api/ai-coordinator/suggestions/{second['id']}/approve")
    assert r.status_code == 409 and "no longer fits" in r.json()["detail"]


def test_nothing_waiting_means_no_model_call(core_app, world):  # noqa: F811
    model = ScriptedModel(choose=lambda c: None)
    with core_app.state.SessionLocal() as db:
        out = ai_coordinator.run(db, model)
    assert out["suggestions"] == [] and model.seen == []


def test_model_sees_no_personal_details(core_app, world):  # noqa: F811
    post(world["rest"])
    model = ScriptedModel(choose=lambda c: c[0]["ngo_id"])
    with core_app.state.SessionLocal() as db:
        ai_coordinator.run(db, model)
    text = " ".join(str(m.content) for msgs in model.seen for m in msgs)
    assert "@example.org" not in text.replace("NGO near@example.org", "") and "+91" not in text


def test_failure_of_the_model_is_safe(core_app, world):  # noqa: F811
    post(world["rest"])
    class Broken(ScriptedModel):
        def _generate(self, *a, **k):
            raise ConnectionError("Groq is down")
    with core_app.state.SessionLocal() as db:
        out = ai_coordinator.run(db, Broken())
    assert out["suggestions"] == [] and "could not finish" in out["summary"]
    run_agents(world)  # the rule-based agents still work


def test_host_only(world, portals):  # noqa: F811
    assert world["ngo"].get("/api/ai-coordinator").status_code in (404, 405)
    fresh = portals["admin"].__class__(portals["admin"].app)
    assert fresh.post("/api/ai-coordinator/run").status_code == 401


def test_escalated_food_can_go_to_a_farther_backup_ngo(core_app, world):  # noqa: F811
    lid = post(world["rest"]).json()["id"]
    age_listing(core_app, lid, 25)
    run_agents(world)
    with core_app.state.SessionLocal() as db:
        cands = ai_coordinator.candidates(db, lid)
    assert all(c["travel_minutes"] >= 0 and "phone" not in c and "email" not in c for c in cands)
