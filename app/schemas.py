"""请求/响应模型：字段即文档，OpenAPI 里直接可读。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class Health(BaseModel):
    status: str
    readings: int
    days: int
    last_etl_status: str | None = None
    last_etl_at: str | None = None


class Summary(BaseModel):
    start: str
    end: str
    n_hours: int
    n_days: int
    avg_mw: float
    peak_mw: float
    peak_at_utc: str
    min_mw: float
    energy_mwh: float
    load_factor: float = Field(description="平均负荷 / 峰值负荷，衡量曲线平坦度")


class DailyRow(BaseModel):
    day: str
    avg_mw: float
    peak_mw: float
    min_mw: float
    energy_mwh: float
    peak_hour_local: int
    n_hours: int


class DailyResponse(BaseModel):
    start: str
    end: str
    count: int
    rows: list[DailyRow]


class PeakRow(BaseModel):
    ts_utc: str
    ts_local: str
    load_mw: float


class PeaksResponse(BaseModel):
    start: str
    end: str
    top: int
    rows: list[PeakRow]


class HourProfileRow(BaseModel):
    hour_local: int
    avg_mw: float
    n: int


class HourProfileResponse(BaseModel):
    start: str
    end: str
    rows: list[HourProfileRow]


class EtlRun(BaseModel):
    id: int
    started_at: str
    finished_at: str | None
    rows_total: int
    rows_new: int
    status: str
    message: str | None


class EtlRunsResponse(BaseModel):
    count: int
    rows: list[EtlRun]


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
