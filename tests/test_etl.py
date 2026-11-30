from __future__ import annotations

from app import db
from app.etl import run_etl


def test_etl_loads_all_rows(db_path, sample_csv):
    res = run_etl(db_path=db_path, source=sample_csv)
    assert res.status == "success"
    assert res.rows_total == 72
    assert res.rows_new == 72
    assert res.days == 3

    with db.session(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) c FROM readings").fetchone()["c"] == 72
        assert conn.execute("SELECT COUNT(*) c FROM daily_metrics").fetchone()["c"] == 3


def test_etl_is_idempotent(db_path, sample_csv):
    run_etl(db_path=db_path, source=sample_csv)
    second = run_etl(db_path=db_path, source=sample_csv)
    assert second.status == "success"
    assert second.rows_total == 72
    with db.session(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) c FROM readings").fetchone()["c"] == 72
        runs = conn.execute("SELECT COUNT(*) c FROM etl_runs").fetchone()["c"]
    assert runs == 2


def test_missing_source_is_skipped_not_crashed(db_path, tmp_path):
    res = run_etl(db_path=db_path, source=tmp_path / "nope.csv")
    assert res.status == "skipped"
    assert "源文件不存在" in res.message


def test_daily_energy_matches_sum(db_path, sample_csv, sample_rows):
    run_etl(db_path=db_path, source=sample_csv)
    expected = sum(r[2] for r in sample_rows[:24])
    with db.session(db_path) as conn:
        row = conn.execute("SELECT energy_mwh, n_hours FROM daily_metrics WHERE day='2024-01-01'").fetchone()
    assert row["n_hours"] == 24
    assert round(row["energy_mwh"], 3) == round(expected, 3)
