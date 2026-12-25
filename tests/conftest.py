import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from shared.messaging import SignInServices
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from core_service import accounts
from core_service.app import create_core_app
from portals.admin.app import create_admin_app
from portals.ngo.app import create_ngo_app
from portals.restaurant.app import create_restaurant_app
from shared.core_client import CoreClient

SERVICE_KEYS = {"admin": "key-admin-test", "restaurant": "key-restaurant-test", "ngo": "key-ngo-test"}
JWT = {"admin": "jwt-admin-secret-for-tests-000000000001", "restaurant": "jwt-restaurant-secret-tests-0000000000001",
       "ngo": "jwt-ngo-secret-for-tests-0000000000001"}
HOST_EMAIL, HOST_PASSWORD = "host@frs.test", "host-test-pass-1"


@pytest.fixture
def test_database_url():
    url = os.getenv("FRS_TEST_POSTGRES_URL")
    if not url:
        yield "sqlite://"
        return

    # Isolate each test from existing tables and other concurrent test runs.
    schema = "frs_test_" + uuid4().hex
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        try:
            isolated = make_url(url).update_query_dict({"options": f"-csearch_path={schema}"})
            yield isolated.render_as_string(hide_password=False)
        finally:
            with engine.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


CORE = {}  # the core app of the running test, for helpers that must look something up in its database


@pytest.fixture
def core_app(tmp_path, test_database_url):
    app = create_core_app(test_database_url, SERVICE_KEYS, upload_dir=tmp_path / "uploads",
                          policy_path=tmp_path / "learned_policy.json")
    with sessionmaker(app.state.engine)() as s:
        accounts.create_account(s, role="host", email=HOST_EMAIL, password=HOST_PASSWORD, display_name="Test Host")
        s.commit()
    CORE["app"] = app
    yield app
    app.state.engine.dispose()


@pytest.fixture
def core(core_app):
    return TestClient(core_app)


class InProcessCoreClient(TestClient):
    def request(self, method, url, **kwargs):
        # In-process ASGI calls have no network timeout.
        kwargs.pop("timeout", None)
        return super().request(method, url, **kwargs)


def _core_client_for(core_app, portal):
    client = InProcessCoreClient(core_app, base_url="http://core")
    return CoreClient("http://core", SERVICE_KEYS[portal], http=client)


@pytest.fixture
def portals(core_app):
    factories = {"admin": create_admin_app, "restaurant": create_restaurant_app, "ngo": create_ngo_app}
    # tests never use the real Google / SMS / email settings from a developer's .env
    return {p: TestClient(f(_core_client_for(core_app, p), JWT[p], signin_services=SignInServices()))
            for p, f in factories.items()}


def svc(portal):
    return {"X-Service-Key": SERVICE_KEYS[portal]}


def applicant(email="cook@example.org", name="Green Bowl", password="secret-pass-1", phone=None):
    """Each test email gets its own phone number, because one number may belong to only one account."""
    if phone is None:
        phone = "+91 98765 43210" if email == "cook@example.org" else "+91 9" + str(int.from_bytes(email.encode(), "big") % 10**9).zfill(9)
    return {"email": email, "password": password, "display_name": name, "phone": phone}
