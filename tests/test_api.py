from __future__ import annotations

import csv

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.etl import run_etl


@pytest.fixture()
def client(db_path, sample_csv):
    run_etl(db_path=db_path, source=sample_csv)
    app = create_app(db_path=str(db_path), start_etl=False)
    with TestClient(app) as c:
        yield c


def _expectations(sample_rows):
    loads = [r[2] for r in sample_rows]
    return {
        "n": len(loads),
        "avg": round(sum(loads) / len(loads), 2),
        "peak": max(loads),
        "min": min(loads),
        "energy": round(sum(loads), 2),
    }


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["readings"] == 72
    assert body["days"] == 3
    assert body["last_etl_status"] == "success"


def test_summary_matches_manual_calculation(client, sample_rows):
    exp = _expectations(sample_rows)
    body = client.get("/metrics/summary", params={"start": "2024-01-01", "end": "2024-01-03"}).json()
    assert body["n_hours"] == exp["n"]
    assert body["n_days"] == 3
    assert body["avg_mw"] == exp["avg"]
    assert body["peak_mw"] == exp["peak"]
    assert body["min_mw"] == exp["min"]
    assert body["energy_mwh"] == exp["energy"]
    assert 0 < body["load_factor"] <= 1


def test_summary_default_range_covers_all(client):
    body = client.get("/metrics/summary").json()
    assert body["n_hours"] == 72
    assert body["start"] == "1970-01-01"


def test_daily_returns_one_row_per_day(client):
    body = client.get("/metrics/daily").json()
    assert body["count"] == 3
    assert [r["day"] for r in body["rows"]] == ["2024-01-01", "2024-01-02", "2024-01-03"]
    # 夹具里 12 点最高（load = 40000 + 4000*(12-3)）
    assert body["rows"][0]["peak_hour_local"] == 12
    assert body["rows"][0]["peak_mw"] == 76000.0


def test_daily_limit(client):
    body = client.get("/metrics/daily", params={"limit": 2}).json()
    assert body["count"] == 2


def test_peaks_order_and_size(client):
    body = client.get("/metrics/peaks", params={"top": 5}).json()
    loads = [r["load_mw"] for r in body["rows"]]
    assert loads == sorted(loads, reverse=True)
    assert len(loads) == 5
    assert loads[0] == 76000.0


def test_peaks_ascending(client):
    body = client.get("/metrics/peaks", params={"top": 3, "order": "asc"}).json()
    loads = [r["load_mw"] for r in body["rows"]]
    assert loads == sorted(loads)
    assert loads[0] == 28000.0


def test_hourly_profile_has_24_buckets(client):
    body = client.get("/metrics/hourly_profile").json()
    assert [r["hour_local"] for r in body["rows"]] == list(range(24))
    assert all(r["n"] == 3 for r in body["rows"])


def test_bad_date_returns_400(client):
    r = client.get("/metrics/summary", params={"start": "2024/01/01"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "INVALID_DATE"


def test_reversed_range_returns_400(client):
    r = client.get("/metrics/summary", params={"start": "2024-01-03", "end": "2024-01-01"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "INVALID_RANGE"


def test_no_data_returns_404(client):
    r = client.get("/metrics/summary", params={"start": "2030-01-01", "end": "2030-01-02"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NO_DATA"


def test_invalid_top_is_422(client):
    assert client.get("/metrics/peaks", params={"top": 0}).status_code == 422
    assert client.get("/metrics/peaks", params={"top": 999}).status_code == 422


def test_etl_runs_and_manual_trigger(client):
    runs = client.get("/etl/runs").json()
    assert runs["count"] == 1
    assert runs["rows"][0]["status"] == "success"

    r = client.post("/etl/run")
    assert r.status_code == 200
    assert r.json()["status"] == "success"


def test_openapi_contract(client):
    spec = client.get("/openapi.json").json()
    for path in ("/health", "/metrics/summary", "/metrics/daily", "/metrics/peaks", "/metrics/hourly_profile"):
        assert path in spec["paths"]
