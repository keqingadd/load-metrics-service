"""HTTP 接口层：4 个指标查询接口 + 健康检查 + ETL 运维接口。

错误统一成 {"error": {"code", "message", "details"}}，前端只需要认 code。
"""
from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from datetime import date

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from . import __version__, db
from .config import Settings, settings as default_settings
from .guard import GuardMiddleware
from .etl import run_etl, EtlResult
from .schemas import (
    DailyResponse,
    DailyRow,
    ErrorResponse,
    EtlRun,
    EtlRunsResponse,
    Health,
    HourProfileResponse,
    HourProfileRow,
    PeakRow,
    PeaksResponse,
    Summary,
)
from .scheduler import start_scheduler, EtlScheduler

ERR_STATUS = {
    "INVALID_DATE": 400,
    "INVALID_RANGE": 400,
    "NO_DATA": 404,
    "DB_NOT_READY": 503,
    "INTERNAL_ERROR": 500,
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        self.code = code
        self.message = message
        self.details = details
        self.status_code = ERR_STATUS.get(code, 500)


def _parse_date(value: str | None, name: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError("INVALID_DATE", f"{name} 必须是 YYYY-MM-DD，收到 {value!r}")


def _range(start: str | None, end: str | None, max_range_days: int) -> tuple[str, str]:
    s = _parse_date(start, "start")
    e = _parse_date(end, "end")
    if s and e and s > e:
        raise ApiError("INVALID_RANGE", "start 不能晚于 end", {"start": str(s), "end": str(e)})
    if s and e and (e - s).days + 1 > max_range_days:
        raise ApiError("INVALID_RANGE", f"查询区间最多 {max_range_days} 天")
    s = s or date(1970, 1, 1)
    e = e or date(2999, 12, 31)
    return s.isoformat(), e.isoformat()


def create_app(
    db_path: str | None = None,
    start_etl: bool | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    settings = settings or default_settings
    path = db_path or str(settings.resolve(settings.db_path))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with db.session(path) as conn:
            db.init_db(conn)
        if start_etl if start_etl is not None else settings.etl_enabled:
            app.state.scheduler = start_scheduler()
        yield
        sched: EtlScheduler | None = app.state.scheduler
        if sched:
            sched.stop()

    app = FastAPI(title="Load Metrics Service", version=__version__, lifespan=lifespan)
    app.state.db_path = path
    app.state.scheduler = None
    app.add_middleware(GuardMiddleware, api_keys=settings.api_keys, rate_limit_per_min=settings.rate_limit_per_min)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        body = ErrorResponse(error={"code": exc.code, "message": exc.message, "details": exc.details})
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        body = ErrorResponse(error={"code": "INTERNAL_ERROR", "message": str(exc)})
        return JSONResponse(status_code=500, content=body.model_dump())

    @app.get("/health", response_model=Health)
    def health() -> Health:
        with db.session(path) as conn:
            try:
                readings = conn.execute("SELECT COUNT(*) c FROM readings").fetchone()["c"]
                days = conn.execute("SELECT COUNT(*) c FROM daily_metrics").fetchone()["c"]
                last = conn.execute(
                    "SELECT status, started_at FROM etl_runs ORDER BY id DESC LIMIT 1"
                ).fetchone()
            except sqlite3.OperationalError:
                raise ApiError("DB_NOT_READY", "数据库还没初始化")
        status = "ok" if readings else "degraded"
        return Health(
            status=status,
            readings=readings,
            days=days,
            last_etl_status=last["status"] if last else None,
            last_etl_at=last["started_at"] if last else None,
        )

    @app.get("/metrics/summary", response_model=Summary, responses={400: {"model": ErrorResponse}})
    def summary(start: str | None = None, end: str | None = None) -> Summary:
        s, e = _range(start, end, settings.max_range_days)
        with db.session(path) as conn:
            row = conn.execute(
                """SELECT COUNT(*) n_hours, COUNT(DISTINCT substr(ts_local,1,10)) n_days,
                          AVG(load_mw) avg_mw, MAX(load_mw) peak_mw, MIN(load_mw) min_mw,
                          SUM(load_mw) energy, MAX(ts_utc) dummy
                   FROM readings WHERE substr(ts_local,1,10) BETWEEN ? AND ?""",
                (s, e),
            ).fetchone()
            if not row or not row["n_hours"]:
                raise ApiError("NO_DATA", f"{s} ~ {e} 没有数据", {"start": s, "end": e})
            peak = conn.execute(
                "SELECT ts_utc FROM readings WHERE substr(ts_local,1,10) BETWEEN ? AND ? ORDER BY load_mw DESC, ts_utc LIMIT 1",
                (s, e),
            ).fetchone()
        return Summary(
            start=s,
            end=e,
            n_hours=row["n_hours"],
            n_days=row["n_days"],
            avg_mw=round(row["avg_mw"], 2),
            peak_mw=round(row["peak_mw"], 2),
            peak_at_utc=peak["ts_utc"],
            min_mw=round(row["min_mw"], 2),
            energy_mwh=round(row["energy"], 2),
            load_factor=round(row["avg_mw"] / row["peak_mw"], 4) if row["peak_mw"] else 0.0,
        )

    @app.get("/metrics/daily", response_model=DailyResponse)
    def daily(
        start: str | None = None,
        end: str | None = None,
        limit: int = Query(400, ge=1, le=5000),
    ) -> DailyResponse:
        s, e = _range(start, end, settings.max_range_days)
        with db.session(path) as conn:
            rows = conn.execute(
                """SELECT day, avg_mw, peak_mw, min_mw, energy_mwh, n_hours,
                          CAST(substr(peak_ts_utc, 12, 2) AS INTEGER) peak_hour
                   FROM daily_metrics WHERE day BETWEEN ? AND ? ORDER BY day LIMIT ?""",
                (s, e, limit),
            ).fetchall()
        if not rows:
            raise ApiError("NO_DATA", f"{s} ~ {e} 没有日汇总", {"start": s, "end": e})
        return DailyResponse(
            start=s,
            end=e,
            count=len(rows),
            rows=[
                DailyRow(
                    day=r["day"],
                    avg_mw=round(r["avg_mw"], 2),
                    peak_mw=round(r["peak_mw"], 2),
                    min_mw=round(r["min_mw"], 2),
                    energy_mwh=round(r["energy_mwh"], 2),
                    peak_hour_local=r["peak_hour"],
                    n_hours=r["n_hours"],
                )
                for r in rows
            ],
        )

    @app.get("/metrics/peaks", response_model=PeaksResponse)
    def peaks(
        start: str | None = None,
        end: str | None = None,
        top: int = Query(10, ge=1, le=200),
        order: str = Query("desc", pattern="^(desc|asc)$"),
    ) -> PeaksResponse:
        s, e = _range(start, end, settings.max_range_days)
        direction = "DESC" if order == "desc" else "ASC"
        with db.session(path) as conn:
            rows = conn.execute(
                f"""SELECT ts_utc, ts_local, load_mw FROM readings
                    WHERE substr(ts_local,1,10) BETWEEN ? AND ?
                    ORDER BY load_mw {direction}, ts_utc LIMIT ?""",
                (s, e, top),
            ).fetchall()
        if not rows:
            raise ApiError("NO_DATA", f"{s} ~ {e} 没有数据", {"start": s, "end": e})
        return PeaksResponse(
            start=s, end=e, top=top,
            rows=[PeakRow(ts_utc=r["ts_utc"], ts_local=r["ts_local"], load_mw=round(r["load_mw"], 2)) for r in rows],
        )

    @app.get("/metrics/hourly_profile", response_model=HourProfileResponse)
    def hourly_profile(start: str | None = None, end: str | None = None) -> HourProfileResponse:
        s, e = _range(start, end, settings.max_range_days)
        with db.session(path) as conn:
            rows = conn.execute(
                """SELECT CAST(substr(ts_local, 12, 2) AS INTEGER) h, AVG(load_mw) avg_mw, COUNT(*) n
                   FROM readings WHERE substr(ts_local, 1, 10) BETWEEN ? AND ?
                   GROUP BY h ORDER BY h""",
                (s, e),
            ).fetchall()
        if not rows:
            raise ApiError("NO_DATA", f"{s} ~ {e} 没有数据", {"start": s, "end": e})
        return HourProfileResponse(
            start=s, end=e,
            rows=[HourProfileRow(hour_local=r["h"], avg_mw=round(r["avg_mw"], 2), n=r["n"]) for r in rows],
        )

    @app.get("/etl/runs", response_model=EtlRunsResponse)
    def etl_runs(limit: int = Query(10, ge=1, le=200)) -> EtlRunsResponse:
        with db.session(path) as conn:
            rows = conn.execute("SELECT * FROM etl_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return EtlRunsResponse(
            count=len(rows),
            rows=[
                EtlRun(
                    id=r["id"], started_at=r["started_at"], finished_at=r["finished_at"],
                    rows_total=r["rows_total"], rows_new=r["rows_new"], status=r["status"], message=r["message"],
                )
                for r in rows
            ],
        )

    @app.post("/etl/run", response_model=EtlRun)
    def etl_run_once() -> EtlRun:
        res: EtlResult = run_etl(db_path=path)
        with db.session(path) as conn:
            row = conn.execute("SELECT * FROM etl_runs WHERE id = ?", (res.run_id,)).fetchone() if res.run_id else None
        if row is None:
            return EtlRun(id=0, started_at="", finished_at=None, rows_total=res.rows_total,
                          rows_new=res.rows_new, status=res.status, message=res.message)
        return EtlRun(
            id=row["id"], started_at=row["started_at"], finished_at=row["finished_at"],
            rows_total=row["rows_total"], rows_new=row["rows_new"], status=row["status"], message=row["message"],
        )

    return app
