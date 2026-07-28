"""
限流中间件
"""
import time
from collections import defaultdict
from fnmatch import fnmatch
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

class RateLimitMiddleware(BaseHTTPMiddleware):
    """简单的窗口限流, 支持按路径前缀/通配符差异化配置 (S-4 + B6)"""

    def __init__(self, app, rate: int = 100, per_seconds: int = 60, path_limits: dict = None):
        super().__init__(app)
        self.rate = rate
        self.per_seconds = per_seconds
        # path_limits: {path_pattern: (rate, per_seconds)}; 命中模式则覆盖全局限流
        # 支持两种匹配：含 * 的通配符模式（fnmatch）+ 普通前缀（startswith）
        self.path_limits = path_limits or {}
        # 桶 key: (client_ip, limit_key) -> list[timestamp], 限流计数彼此隔离
        self._requests: dict = defaultdict(list)

    def _resolve_limit(self, path: str):
        """根据请求路径解析生效的 (rate, per_seconds, limit_key)

        优先级：通配符模式（含 *）> 普通前缀 > 全局
        """
        # 先匹配通配符模式（B6：支持 /api/v1/knowledge/bases/*/upload-batch 等）
        for pattern, (rate, per_seconds) in self.path_limits.items():
            if "*" in pattern and fnmatch(path, pattern):
                return rate, per_seconds, pattern
        # 再匹配普通前缀
        for prefix, (rate, per_seconds) in self.path_limits.items():
            if "*" not in prefix and path.startswith(prefix):
                return rate, per_seconds, prefix
        return self.rate, self.per_seconds, "__global__"

    async def dispatch(self, request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()

        rate, per_seconds, limit_key = self._resolve_limit(request.url.path)
        bucket_key = (client_ip, limit_key)

        # 清理过期记录
        self._requests[bucket_key] = [
            t for t in self._requests[bucket_key]
            if t > now - per_seconds
        ]

        if len(self._requests[bucket_key]) >= rate:
            # 注意: BaseHTTPMiddleware 中 raise HTTPException 会被 Starlette 吞掉返回 500,
            # 必须直接返回 JSONResponse 才能正确返回 429 状态码。
            return JSONResponse(
                status_code=429,
                content={"detail": "请求过于频繁，请稍后再试"},
            )

        self._requests[bucket_key].append(now)
        return await call_next(request)