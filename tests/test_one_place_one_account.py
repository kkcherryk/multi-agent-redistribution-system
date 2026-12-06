"""One place, one account: the same phone number, food licence or NGO registration ID cannot be used twice."""
from fastapi.testclient import TestClient

from portals.ngo.app import create_ngo_app
from portals.restaurant.app import create_restaurant_app
from shared.messaging import SignInServices
from tests.conftest import JWT, _core_client_for, applicant
from tests.test_onboarding import NGO_PROFILE, RESTAURANT_PROFILE


def browser(core_app, make, portal):
    """A separate signed-in browser for the same portal."""
    return TestClient(make(_core_client_for(core_app, portal), JWT[portal], signin_services=SignInServices()))


def test_phone_number_belongs_to_one_account(portals):
    assert portals["restaurant"].post("/api/register", json=applicant(email="one@example.org", phone="+91 99000 11111")).status_code == 201
    r = portals["ngo"].post("/api/register", json=applicant(email="two@example.org", phone="099000-11111"))
    assert r.status_code == 409 and "phone number" in r.json()["detail"]


def test_same_licence_or_registration_is_refused(core_app):
    for make, portal, profile, field in ((create_restaurant_app, "restaurant", RESTAURANT_PROFILE, "licence_number"),
                                         (create_ngo_app, "ngo", NGO_PROFILE, "ngo_registration_id")):
        first, second = browser(core_app, make, portal), browser(core_app, make, portal)
        assert first.post("/api/register", json=applicant(email=f"first-{portal}@example.org")).status_code == 201
        assert second.post("/api/register", json=applicant(email=f"second-{portal}@example.org")).status_code == 201
        assert first.put("/api/profile", json=profile).status_code == 200
        assert first.put("/api/profile", json=profile).status_code == 200  # saving your own details again is fine
        typed_differently = {**profile, field: " " + profile[field].lower().replace("-", " ") + " "}
        r = second.put("/api/profile", json=typed_differently)
        assert r.status_code == 409 and "only one account" in r.json()["detail"]
        assert second.put("/api/profile", json={**profile, field: "OTHER-123"}).status_code == 200
