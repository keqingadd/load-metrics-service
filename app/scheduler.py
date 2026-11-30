"""定时 ETL：一个守护线程，按 ETL_INTERVAL_SECONDS 反复调 run_etl()。

为什么不用 APScheduler/Celery：本项目只有一个作业、跑在单进程里，一行线程 + 可中断的 wait 就够了，
少一个依赖也少一个面试时要解释的组件。
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from .config import settings
from .etl import run_etl

log = logging.getLogger("data-service.etl")


class EtlScheduler:
    def __init__(self, interval: int | None = None, db_path: str | Path | None = None, source: str | Path | None = None):
        self.interval = max(5, interval or settings.etl_interval)
        self.db_path = db_path or settings.db_path
        self.source = source or settings.source_csv
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="etl-scheduler", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                res = run_etl(db_path=self.db_path, source=self.source)
                log.info("etl %s new=%s days=%s %s", res.status, res.rows_new, res.days, res.message)
            except Exception:  # 定时器不能因为一次异常就退出
                log.exception("etl crashed")
            if self._stop.wait(self.interval):
                break

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)


def start_scheduler() -> EtlScheduler | None:
    if not settings.etl_enabled:
        log.info("ETL_ENABLED=0，跳过定时器")
        return None
    sched = EtlScheduler()
    sched.start()
    return sched
