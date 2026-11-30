"""一条命令起服务：python -m app.main

首次启动会先把 CSV 灌进 SQLite（幂等），然后后台线程按间隔增量抽数，最后起 uvicorn。
"""
from __future__ import annotations

import logging
import os

import uvicorn

from .api import create_app
from .config import settings
from .etl import run_etl

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")


def main() -> None:
    res = run_etl()
    logging.getLogger("data-service").info("bootstrap etl %s rows=%s new=%s", res.status, res.rows_total, res.rows_new)
    app = create_app()
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8100")))


if __name__ == "__main__":
    main()
