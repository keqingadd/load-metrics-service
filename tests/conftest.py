"""固定一份可手算的 72 小时夹具，测试不依赖真实数据文件。"""
from __future__ import annotations

import csv
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _rows():
    start = datetime(2024, 1, 1, 0, tzinfo=timezone.utc)
    out = []
    for h in range(72):
        ts = start + timedelta(hours=h)
        # 三角形状：中午 12 点 76000 最高，午夜 28000 最低，便于手算断言
        load = 76000 - 4000 * abs((h % 24) - 12)
        out.append((ts, ts, float(load)))
    return out


@pytest.fixture()
def sample_rows():
    return _rows()


@pytest.fixture()
def sample_csv(tmp_path: Path) -> Path:
    path = tmp_path / "sample.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["utc_timestamp", "local_timestamp", "load_mw"])
        for ts, ts_local, load in _rows():
            w.writerow([ts.isoformat(), ts_local.isoformat(), load])
    return path


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.db"
