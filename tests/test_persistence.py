import json
from unittest.mock import AsyncMock

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core_service.agents.dispatch_features import HAND_SET_WEIGHTS, NAMES
from core_service.app import create_core_app
from core_service.db import make_engine
from core_service.migrations import baseline, migrate, versions
from core_service.models import AppSetting, DispatchPolicy, DocumentEdit
from deploy.gateway import Gateway
from tests.conftest import SERVICE_KEYS, svc


def test_upgrade_existing_database_twice(test_database_url):
    engine = make_engine(test_database_url)
    try:
        with engine.begin() as connection:
            baseline(connection)
            DocumentEdit.__table__.drop(connection)  # an older database does not have this table yet
            connection.execute(AppSetting.__table__.insert().values(key="existing", value="on"))
        migrate(engine)
        migrate(engine)
        with Session(engine) as db:
            assert db.get(AppSetting, "existing").value == "on"
            assert db.get(DispatchPolicy, 1) is None
            assert db.scalar(select(func.count()).select_from(DocumentEdit)) == 0
            assert list(db.scalars(select(versions.c.version).order_by(versions.c.version))) == [1, 2, 3, 4, 5, 6, 7, 8]
    finally:
        engine.dispose()


def test_trained_policy_survives_restart(tmp_path, test_database_url, monkeypatch):
    url = test_database_url
    if url == "sqlite://":
        url = "sqlite:///" + (tmp_path / "restart.db").as_posix()
    path = tmp_path / "policy.json"
    endpoint = "/internal/learned-dispatch"
    headers = svc("admin")
    policy = {"features": NAMES, "weights": HAND_SET_WEIGHTS}
    monkeypatch.setattr("simulation.learning.train_and_save", lambda **kwargs: policy)
    first = create_core_app(url, SERVICE_KEYS, policy_path=path)
    with TestClient(first) as client:
        assert client.post(endpoint + "/train", json={"episodes": 20}, headers=headers).json()["trained"]
        assert client.put(endpoint, json={"enabled": True}, headers=headers).json()["enabled"]
    first.state.engine.dispose()
    assert not path.exists()

    second = create_core_app(url, SERVICE_KEYS, policy_path=path)
    with TestClient(second) as client:
        status = client.get(endpoint, headers=headers).json()
        assert status["enabled"] and status["policy"]["weights"] == list(HAND_SET_WEIGHTS)
        with second.state.SessionLocal() as db:
            assert second.state.runtime.get("logistics").learned_weights(db) == list(HAND_SET_WEIGHTS)
        config = {"restaurants": 8, "ngos": 5, "posts_per_day": 10, "days": 1, "runs": 1}
        result = client.post("/internal/simulation/run", json=config, headers=headers)
        assert "learned" in result.json()["summary"]
    second.state.engine.dispose()


def test_existing_policy_is_imported_once(tmp_path):
    url = "sqlite:///" + (tmp_path / "legacy.db").as_posix()
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"features": NAMES, "weights": HAND_SET_WEIGHTS}), encoding="utf-8")
    first = create_core_app(url, SERVICE_KEYS, policy_path=path)
    first.state.engine.dispose()
    path.write_text(json.dumps({"features": NAMES, "weights": [0] * len(NAMES)}), encoding="utf-8")
    second = create_core_app(url, SERVICE_KEYS, policy_path=path)
    with second.state.SessionLocal() as db:
        assert db.get(DispatchPolicy, 1).policy["weights"] == HAND_SET_WEIGHTS
    second.state.engine.dispose()


def test_gateway_waits_for_startup(monkeypatch):
    gateway = Gateway({}, set())
    gateway.core_url = "http://core"
    probe = AsyncMock(return_value=httpx.Response(200))
    monkeypatch.setattr(httpx.AsyncClient, "get", probe)
    with TestClient(gateway) as client:
        assert client.get("/health").status_code == 503
        probe.assert_not_called()
        gateway.ready = True
        assert client.get("/health").status_code == 200
        probe.assert_awaited_once_with("http://core/health")
        probe.return_value = httpx.Response(503)
        assert client.get("/health").status_code == 503
        probe.side_effect = httpx.ConnectError("core offline")
        assert client.get("/health").status_code == 503
        gateway.error = True
        assert client.get("/health").json()["status"] == "failed, see the log"
