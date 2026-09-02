"""
限流中间件
"""
import ipaddress
import time
from collections import defaultdict
from fnmatch import fnmatch

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# 读方法：承载页面加载/列表/统计等高频请求，使用独立放宽的限流桶
READ_METHODS = {"GET", "HEAD", "OPTIONS"}


def _client_ip(request: Request) -> str:
    """解析真实客户端 IP。

    Docker 部署中 backend 仅经 nginx 反向代理访问：uvicorn 未配置
    --forwarded-allow-ips 时不会信任代理头，request.client.host 恒为 nginx 容器 IP，
    若直接用其作限流 key，所有用户/所有页面将共享同一个桶而被误限。
    故优先采用 nginx 透传的 X-Real-IP，回退 X-Forwarded-For 首项，最后用 socket 对端。
    """
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        ip = real_ip.split(",")[0].strip()
        try:
            ipaddress.ip_address(ip)
            return ip
        except ValueError:
            pass
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        ip = fwd.split(",")[0].strip()
        try:
            ipaddress.ip_address(ip)
            return ip
        except ValueError:
            pass
    return request.client.host if request.client else "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """窗口限流, 支持按路径前缀/通配符差异化配置 (S-4 + B6) + 按 HTTP 方法拆分独立桶 (B)。

    限流桶 key = (client_ip, method, limit_key):
    - method 拆分为读写两类，使高频读请求不挤占写请求的严格限制；
    - path_limits 命中则覆盖该方法默认值（如登录、批量上传等敏感/重负载接口始终严格限制）。
    """

    def __init__(self, app, rate: int = 100, per_seconds: int = 60, read_rate: int = 300,
                 path_limits: dict = None):
        super().__init__(app)
        self.rate = rate           # 写方法默认限流
        self.read_rate = read_rate  # 读方法默认限流
        self.per_seconds = per_seconds
        # path_limits: {path_pattern: (rate, per_seconds)}; 命中模式则覆盖方法默认限流
        # 支持两种匹配：含 * 的通配符模式（fnmatch）+ 普通前缀（startswith）
        self.path_limits = path_limits or {}
        # 桶 key: (client_ip, method, limit_key) -> list[timestamp], 限流计数彼此隔离
        self._requests: dict = defaultdict(list)

    def _resolve_limit(self, path: str, method: str):
        """根据请求路径+方法解析生效的 (rate, per_seconds, limit_key)

        优先级：通配符模式（含 *）> 普通前缀 > 方法默认（读写拆分）

        path_limits 仅对写方法(POST/PUT/PATCH/DELETE)生效——敏感/重负载操作需要独立严格桶;
        读方法(GET/HEAD/OPTIONS)一律走宽松读桶，避免带轮询的读接口(如备份列表每2s轮询)被路径前缀误伤。
        """
        is_read = method.upper() in READ_METHODS
        # 先匹配通配符模式（B6：支持 /api/v1/knowledge/bases/*/upload-batch 等）
        if not is_read:
            for pattern, (rate, per_seconds) in self.path_limits.items():
                if "*" in pattern and fnmatch(path, pattern):
                    return rate, per_seconds, pattern
            # 再匹配普通前缀
            for prefix, (rate, per_seconds) in self.path_limits.items():
                if "*" not in prefix and path.startswith(prefix):
                    return rate, per_seconds, prefix
        # 方法默认：读方法放宽，写方法保持严格
        default = self.read_rate if is_read else self.rate
        return default, self.per_seconds, f"__method__:{method.upper()}"

    async def dispatch(self, request: Request, call_next):
        client_ip = _client_ip(request)
        now = time.time()

        rate, per_seconds, limit_key = self._resolve_limit(request.url.path, request.method or "GET")
        bucket_key = (client_ip, request.method or "GET", limit_key)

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
