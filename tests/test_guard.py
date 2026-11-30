from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import settings as base_settings
from app.etl import run_etl


@pytest.fixture()
def secured_client(db_path, sample_csv):
    run_etl(db_path=db_path, source=sample_csv)
    app = create_app(
        db_path=str(db_path),
        start_etl=False,
        settings=replace(base_settings, api_keys=("test-key",), rate_limit_per_min=0),
    )
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def limited_client(db_path, sample_csv):
    run_etl(db_path=db_path, source=sample_csv)
    app = create_app(
        db_path=str(db_path),
        start_etl=False,
        settings=replace(base_settings, api_keys=(), rate_limit_per_min=3),
    )
    with TestClient(app) as c:
        yield c


def test_missing_key_returns_401(secured_client):
    r = secured_client.get("/metrics/summary")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "AUTH_REQUIRED"


def test_wrong_key_returns_401(secured_client):
    r = secured_client.get("/metrics/summary", headers={"X-API-Key": "nope"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "INVALID_API_KEY"


def test_correct_key_passes(secured_client):
    r = secured_client.get("/metrics/summary", headers={"X-API-Key": "test-key"})
    assert r.status_code == 200
    assert r.json()["n_hours"] == 72


def test_health_is_exempt_from_auth(secured_client):
    assert secured_client.get("/health").status_code == 200


def test_rate_limit_returns_429_with_retry_after(limited_client):
    codes = [limited_client.get("/metrics/daily").status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200]
    assert codes[3] == 429
    r = limited_client.get("/metrics/daily")
    assert r.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r.headers["Retry-After"]) >= 1


def test_health_not_rate_limited(limited_client):
    for _ in range(10):
        assert limited_client.get("/health").status_code == 200
