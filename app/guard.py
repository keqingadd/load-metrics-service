"""鉴权 + 限流：一个 ASGI 中间件搞定，逻辑集中在一处，测试也好造场景。

- 鉴权：API_KEYS 非空时要求 X-API-Key；用 secrets.compare_digest 做常量时间比较，避免按字符提前返回。
- 限流：按身份（有 key 用 key，没 key 用客户端 IP）做 60 秒固定窗口计数，超了返回 429 + Retry-After。
- 豁免：/health、/docs、/openapi.json、/redoc —— 探活和看文档不该被限流，也不该要 key。
"""
from __future__ import annotations

import secrets
import threading
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

EXEMPT_PATHS = {"/health", "/docs", "/openapi.json", "/redoc", "/docs/oauth2-redirect"}


def _error(code: str, message: str, status: int, details: dict | None = None, headers: dict | None = None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details}}
    return JSONResponse(status_code=status, content=body, headers=headers)


class GuardMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, api_keys: tuple[str, ...] = (), rate_limit_per_min: int = 0):
        super().__init__(app)
        self.api_keys = tuple(k for k in api_keys if k)
        self.rate_limit = max(0, int(rate_limit_per_min))
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, int], int] = {}

    def _identity(self, request: Request) -> str:
        if self.api_keys:
            return request.headers.get("x-api-key", "")
        client = request.client
        return client.host if client else "unknown"

    async def dispatch(self, request: Request, call_next):
        if request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        key = request.headers.get("x-api-key", "")
        if self.api_keys:
            if not key:
                return _error("AUTH_REQUIRED", "缺少 X-API-Key 请求头", 401)
            if not any(secrets.compare_digest(key, k) for k in self.api_keys):
                return _error("INVALID_API_KEY", "API Key 无效", 401)

        if self.rate_limit:
            now = int(time.time())
            window = now // 60
            identity = self._identity(request)
            with self._lock:
                # 顺手清掉过期窗口，避免长跑后字典无限增长
                if len(self._counters) > 4096:
                    self._counters = {k: v for k, v in self._counters.items() if k[1] >= window - 1}
                k = (identity, window)
                self._counters[k] = self._counters.get(k, 0) + 1
                used = self._counters[k]
            if used > self.rate_limit:
                retry_after = max(1, 60 - (now % 60))
                return _error(
                    "RATE_LIMITED",
                    f"超过限流：{self.rate_limit} 次/分钟",
                    429,
                    {"limit": self.rate_limit, "used": used, "retry_after_s": retry_after},
                    {"Retry-After": str(retry_after)},
                )

        return await call_next(request)
