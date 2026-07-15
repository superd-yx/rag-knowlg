"""
限流中间件
"""
import time
from collections import defaultdict
from fastapi import Request, HTTPException, status
from starlette.middleware.base import BaseHTTPMiddleware


class RateLimitMiddleware(BaseHTTPMiddleware):
    """简单的令牌桶限流"""

    def __init__(self, app, rate: int = 100, per_seconds: int = 60):
        super().__init__(app)
        self.rate = rate
        self.per_seconds = per_seconds
        self._requests: dict = defaultdict(list)

    async def dispatch(self, request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()

        # 清理过期记录
        self._requests[client_ip] = [
            t for t in self._requests[client_ip]
            if t > now - self.per_seconds
        ]

        if len(self._requests[client_ip]) >= self.rate:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="请求过于频繁，请稍后再试")

        self._requests[client_ip].append(now)
        return await call_next(request)