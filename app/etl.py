"""ETL：CSV -> readings -> daily_metrics，可重复执行（幂等）。

单独跑一次：

    python -m app.etl --source data/raw/load_hourly.csv

服务里的定时器也调用同一个 run_etl()，所以"手动补数"和"定时抽数"是同一条代码路径。
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import db
from .config import settings


@dataclass
class EtlResult:
    status: str
    rows_total: int = 0
    rows_new: int = 0
    days: int = 0
    message: str = ""
    run_id: int | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_rows(path: Path):
    """容忍列名顺序变化：只认 utc_timestamp / local_timestamp / load_mw 三个名字。"""
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        need = {"utc_timestamp", "local_timestamp", "load_mw"}
        missing = need - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"缺少列: {sorted(missing)}")
        for row in reader:
            ts_utc = (row["utc_timestamp"] or "").strip()
            ts_local = (row["local_timestamp"] or "").strip()
            raw = (row["load_mw"] or "").strip()
            if not ts_utc or not ts_local or not raw:
                continue  # 空行/缺值直接跳过，不让一条坏记录挂掉整批
            try:
                load = float(raw)
            except ValueError:
                continue
            yield ts_utc, ts_local, load


def recompute_daily(conn: sqlite3.Connection) -> int:
    """按 local 日期重算日汇总；只有 24 小时齐全的日子才算完整（n_hours 记下来供接口判断）。"""
    rows = conn.execute(
        """
        SELECT substr(ts_local, 1, 10) AS day,
               AVG(load_mw)  AS avg_mw,
               MAX(load_mw)  AS peak_mw,
               MIN(load_mw)  AS min_mw,
               SUM(load_mw)  AS energy_mwh,
               COUNT(*)      AS n_hours
        FROM readings
        GROUP BY day
        """
    ).fetchall()
    payload = []
    for r in rows:
        peak = conn.execute(
            "SELECT ts_utc FROM readings WHERE substr(ts_local, 1, 10) = ? ORDER BY load_mw DESC, ts_utc LIMIT 1",
            (r["day"],),
        ).fetchone()
        payload.append(
            (r["day"], r["avg_mw"], r["peak_mw"], r["min_mw"], r["energy_mwh"], peak["ts_utc"], r["n_hours"], _now())
        )
    conn.executemany(
        """INSERT INTO daily_metrics(day, avg_mw, peak_mw, min_mw, energy_mwh, peak_ts_utc, n_hours, updated_at)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(day) DO UPDATE SET
             avg_mw=excluded.avg_mw, peak_mw=excluded.peak_mw, min_mw=excluded.min_mw,
             energy_mwh=excluded.energy_mwh, peak_ts_utc=excluded.peak_ts_utc,
             n_hours=excluded.n_hours, updated_at=excluded.updated_at""",
        payload,
    )
    conn.commit()
    return len(payload)


def run_etl(db_path: str | Path | None = None, source: str | Path | None = None) -> EtlResult:
    db_path = Path(db_path or settings.resolve(settings.db_path))
    source = Path(source or settings.resolve(settings.source_csv))
    if not source.exists():
        return EtlResult(status="skipped", message=f"源文件不存在: {source}")

    with db.session(db_path) as conn:
        db.init_db(conn)
        cur = conn.execute(
            "INSERT INTO etl_runs(started_at, status) VALUES(?, 'running')", (_now(),)
        )
        conn.commit()
        run_id = int(cur.lastrowid)

        total = new = 0
        try:
            before = conn.total_changes
            for ts_utc, ts_local, load in _parse_rows(source):
                total += 1
                conn.execute(
                    "INSERT OR IGNORE INTO readings(ts_utc, ts_local, load_mw) VALUES(?,?,?)",
                    (ts_utc, ts_local, load),
                )
            conn.commit()
            new = conn.total_changes - before
            days = recompute_daily(conn)
            status, message = "success", ""
        except Exception as exc:  # 批处理失败要留下痕迹，不能让定时器静默死掉
            conn.rollback()
            conn.execute(
                "UPDATE etl_runs SET finished_at=?, status='failed', message=?, rows_total=? WHERE id=?",
                (_now(), str(exc)[:500], total, run_id),
            )
            conn.commit()
            return EtlResult(status="failed", rows_total=total, message=str(exc)[:500], run_id=run_id)

        conn.execute(
            "UPDATE etl_runs SET finished_at=?, rows_total=?, rows_new=?, status=? WHERE id=?",
            (_now(), total, new, status, run_id),
        )
        conn.commit()
        return EtlResult(status=status, rows_total=total, rows_new=new, days=days, message=message, run_id=run_id)


def main() -> int:
    ap = argparse.ArgumentParser(description="把小时级负荷 CSV 灌进 SQLite")
    ap.add_argument("--source", default=None)
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    res = run_etl(db_path=args.db, source=args.source)
    print(res)
    return 0 if res.status in {"success", "skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
