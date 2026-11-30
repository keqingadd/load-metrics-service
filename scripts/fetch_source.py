"""下载公开数据并把 OPSD 宽表裁成 data/raw/load_hourly.csv（本仓库已带一份，可跳过）。

数据来源：Open Power System Data — time_series_60min_singleindex.csv（CC-BY 4.0）。
默认取德国实际负荷列 load_actual_entsoe_transparency，2015-01-01 起。

    python scripts/fetch_source.py            # 已有 data/raw/load_hourly.csv 就跳过
    python scripts/fetch_source.py --force
"""
from __future__ import annotations

import argparse
import csv
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
URL = "https://data.open-power-system-data.org/time_series/latest/time_series_60min_singleindex.csv"
WIDE = RAW / "opsd_time_series_60min.csv"
OUT = RAW / "load_hourly.csv"
COLUMN = "load_actual_entsoe_transparency"


def download(dest: Path, force: bool) -> Path:
    if dest.exists() and dest.stat().st_size > 1_000_000 and not force:
        print(f"[skip] 已存在 {dest} ({dest.stat().st_size/1e6:.1f} MB)")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"[get ] {URL}")
    urllib.request.urlretrieve(URL, dest)
    return dest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if OUT.exists() and not args.force:
        print(f"[skip] 已有 {OUT}，--force 重新生成")
        return 0
    wide = download(WIDE, args.force)
    n = 0
    with wide.open("r", encoding="utf-8", newline="") as fh, OUT.open("w", encoding="utf-8", newline="") as out:
        reader = csv.DictReader(fh)
        if COLUMN not in (reader.fieldnames or []):
            print(f"找不到列 {COLUMN}", file=sys.stderr)
            return 1
        w = csv.writer(out)
        w.writerow(["utc_timestamp", "local_timestamp", "load_mw"])
        for row in reader:
            raw = (row.get(COLUMN) or "").strip()
            if not raw:
                continue
            w.writerow([row["utc_timestamp"], row.get("cet_cest_timestamp") or row["utc_timestamp"], raw])
            n += 1
    print(f"[done] {OUT} rows={n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
