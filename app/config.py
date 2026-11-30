"""配置：全部走环境变量，默认值保证"克隆下来就能跑"。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str) -> str:
    v = os.environ.get(name)
    return default if v is None or v == "" else v


def _int_env(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    db_path: str = _env("DB_PATH", "data/load.db")
    source_csv: str = _env("SOURCE_CSV", "data/raw/load_hourly.csv")
    etl_interval: int = _int_env("ETL_INTERVAL_SECONDS", 300)
    etl_enabled: bool = _env("ETL_ENABLED", "1") not in {"0", "false", "False"}
    max_range_days: int = _int_env("MAX_RANGE_DAYS", 3660)

    def resolve(self, p: str) -> Path:
        path = Path(p)
        if not path.is_absolute():
            path = Path(__file__).resolve().parents[1] / path
        return path


settings = Settings()
