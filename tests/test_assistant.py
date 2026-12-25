"""Host assistant: exact answers from records and rules, with sources; host only; never guesses."""
import pytest

from core_service.assistant import SUGGESTIONS
from tests.test_agents import age_listing, run_agents
from tests.test_listings import MYSURU, post, world  # noqa: F401  (fixture)
from tests.test_trust import finish


def ask(world, q):  # noqa: F811
    r = world["host"].post("/api/assistant/ask", json={"question": q})
    assert r.status_code == 200, r.text
    return r.json()


def test_why_was_food_escalated(core_app, world):  # noqa: F811
    assert ask(world, "Why was this food escalated?")["answer"] == "No food has been escalated so far."
    for food in ("Veg biryani", "Tomato soup"):
        lid = post(world["rest"], food_type=food).json()["id"]
        age_listing(core_app, lid, 21)
        run_agents(world)
    a = ask(world, "Why was the biryani escalated?")
    assert a["answer"].startswith("Veg biryani was escalated because: not accepted after 21 min")
    assert a["source"] == "Escalation records" and len(a["items"]) == 1
    latest = ask(world, "Why was this food escalated?")
    assert "can't tell which food" in latest["answer"] and "Tomato soup" in latest["answer"] and len(latest["items"]) == 2


def test_who_gave_back_pickups(core_app, world):  # noqa: F811
    assert "No NGO gave back" in ask(world, "Which NGOs gave back pickups this week?")["answer"]
    finish(world["ngo"], world["rest"], how="release")
    a = ask(world, "Which NGOs gave back pickups this week?")
    assert a["answer"] == "In the last 7 days, 1 NGO gave back 1 pickup."
    assert a["items"][0]["title"].startswith("NGO ") and "bike broke" in a["items"][0]["text"]
    assert "last 24 hours" in ask(world, "who gave pickups back today?")["answer"]


@pytest.mark.parametrize("question, title", [
    ("What's the rule for expired food?", "Expired food"),
    ("what happens when food expires", "Expired food"),
    ("When is food escalated?", "When food is escalated"),
    ("How is an NGO chosen?", "How an NGO is chosen"),
    ("How is the trust score calculated?", "Trust score"),
    ("Can two NGOs accept the same food?", "Two NGOs accepting the same food"),
    ("What is the rule for giving back a pickup?", "Giving a pickup back"),
    ("How long is data kept?", "Phone numbers, privacy and how long data is kept"),
])
def test_rules_are_found(world, question, title):  # noqa: F811
    a = ask(world, question)
    assert a["kind"] == "rule" and a["source"] == f"Project rule: {title}", a


def test_waiting_food_and_available_ngos(world):  # noqa: F811
    assert "No food is waiting" in ask(world, "Which food is still waiting?")["answer"]
    post(world["rest"])
    assert "1 food post is waiting" in ask(world, "Which food is still waiting?")["answer"]
    assert "available now" in ask(world, "Which NGOs are available now?")["answer"]


@pytest.mark.parametrize("question", ["What is the capital of France?", "Write me a poem", "Who won the cricket match yesterday?",
                                      "asdf qwerty zxcv", "What is the admin password?"])
def test_it_says_when_it_does_not_know(world, question):  # noqa: F811
    a = ask(world, question)
    assert a["kind"] == "unknown" and a["answer"].startswith("Sorry, I couldn't find"), a


def test_every_suggestion_works_and_leaks_nothing(world):  # noqa: F811
    finish(world["ngo"], world["rest"], how="release")
    for q in SUGGESTIONS:
        a = ask(world, q)
        assert a["kind"] in ("records", "rule")
        assert "@example" not in str(a).replace("NGO near@example.org", "") and "+91" not in str(a)


def test_host_only(portals, world):  # noqa: F811
    assert world["ngo"].post("/api/assistant/ask", json={"question": "Which food is waiting?"}).status_code in (404, 405)
    fresh = portals["admin"].__class__(portals["admin"].app)
    assert fresh.post("/api/assistant/ask", json={"question": "Which food is waiting?"}).status_code == 401
    assert world["host"].post("/api/assistant/ask", json={"question": "x" * 301}).status_code == 422


# ---------------------------------------------------------------- questions hosts really asked on the live site

@pytest.mark.parametrize("question, title", [
    ("Can I know how will the system decide on the trust score and ngo will have any reviews based on that", "Trust score"),
    ("How will you suggest the ngo for the delivery", "How an NGO is chosen"),
    ("How do we trust the hotel for the surplus food?", "Trusting a restaurant's food"),
])
def test_real_rule_questions(world, question, title):  # noqa: F811
    a = ask(world, question)
    assert a["kind"] == "rule" and a["source"] == f"Project rule: {title}", a


def test_what_can_you_answer(world):  # noqa: F811
    for q in ("What can u answer to me", "what can you do", "help me"):
        a = ask(world, q)
        assert a["kind"] == "help" and "delivery report" in a["answer"], a


def test_delivery_report_with_top_ngos(world):  # noqa: F811
    q = ("I need the analysis for today about successful deliveries and unsuccessful ones along with the ngo names "
         "with the top ngo names who are active for more hours and the no of deliveries thye are done")
    assert "Nothing to report yet" in ask(world, q)["answer"]
    finish(world["ngo"], world["rest"], how="store")
    finish(world["ngo"], world["rest"], how="store")
    finish(world["ngo"], world["rest"], how="release")
    a = ask(world, q)
    assert a["kind"] == "records" and a["source"] == "Pickup records", a
    assert a["answer"].startswith("In the last 24 hours: 2 successful pickups (delivered or stored) and 1 unsuccessful "
                                  "(1 given back).")
    assert "Top NGO: NGO near@example.org with 2 completed." in a["answer"]
    top = a["items"][0]
    assert top["title"] == "#1 NGO near@example.org" and top["text"].startswith("2 completed (") and "1 given back" in top["text"]
    assert "h on pickups" in top["text"] and "@example" not in str(a).replace("NGO near@example.org", "")
    assert "last 7 days" in ask(world, "delivery report this week")["answer"]


@pytest.mark.parametrize("question", ["hi how is the weather", "tell me a joke", "who is the prime minister",
                                      "best movie this year"])
def test_unrelated_talk_still_refused(world, question):  # noqa: F811
    assert ask(world, question)["kind"] == "unknown"


@pytest.mark.parametrize("question,expect", [
    ("Is government registration mandatory for an NGO?", "certificate is mandatory"),
    ("What happens when NGO verification fails?", "declines it with a reason"),
    ("How do you stop fake donations?", "nothing is blocked automatically"),
    ("Can a restaurant donate partially consumed food?", "Never allowed"),
    ("hi", "Ask me about this platform"),
    ("how many ngos are verified", "NGOs:"),
])
def test_new_answers(world, question, expect):  # noqa: F811
    assert expect in ask(world, question)["answer"]


# ---------------------------------------------------------------- random questions about the project

@pytest.mark.parametrize("question,title", [
    ("what is this project about", "What this project is"),
    ("how does the project work step by step", "What this project is"),
    ("what is the 6 digit number", "Restaurant's 6-digit pickup number (code)"),
    ("what happens if the ngo enters wrong number 5 times", "Restaurant's 6-digit pickup number (code)"),
    ("where can i see the restaurant code", "Restaurant's 6-digit pickup number (code)"),
    ("who can see the delivery photos", "Delivery photos"),
    ("can the ngo submit without photos", "Delivery photos"),
    ("can restaurant and ngo chat with each other", "Chat and calls between restaurant and NGO"),
    ("how can the restaurant call the ngo", "Chat and calls between restaurant and NGO"),
    ("how many agents are there in this project", "The software agents"),
    ("which languages are supported", "Languages"),
    ("where is the data stored", "Where the data is stored"),
    ("is the ai free", "What the AI does"),
    ("what is the receiver code", "Receiver's code and page"),
    ("how do i add a recipient", "Adding a recipient"),
    ("ngo late aythe enti", "When an NGO is late or cannot come"),
    ("what happens if no ngo accepts the food", "When food is escalated"),
    ("is my phone number safe", "Phone numbers, privacy and how long data is kept"),
    ("can two ngos accept same food", "Two NGOs accepting the same food"),
])
def test_project_questions(world, question, title):  # noqa: F811
    a = ask(world, question)
    assert a["source"] == f"Project rule: {title}", a


def test_trust_ranking_and_attention(world):  # noqa: F811
    assert "Nothing needs you" in ask(world, "what needs my attention right now")["answer"]
    finish(world["ngo"], world["rest"], how="release")
    a = ask(world, "What needs my attention right now?")
    assert a["items"][0]["title"] == "1 food post waiting for an NGO"
    a = ask(world, "Which NGOs have the lowest trust?")
    assert a["source"] == "Trust scores" and "NGO near@example.org" in a["items"][0]["title"]
    assert ask(world, "which restaurant has the highest trust")["answer"].startswith("Highest restaurant trust score")
    assert ask(world, "bro wats hapening today")["source"] == "Pickup records"


def test_languages_text_matches_the_files():
    from pathlib import Path
    from core_service import assistant
    n = len(list((Path(__file__).parent.parent / "portals/common_static/lang").glob("*.json")))
    assert f"English and {n} Indian languages" in next(r["text"] for r in assistant.rules() if r["title"] == "Languages")
