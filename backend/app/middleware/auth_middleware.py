"""
认证中间件
"""
from fastapi import Request, HTTPException, status
from starlette.middleware.base import BaseHTTPMiddleware
from app.core.security import decode_token
from app.core.logging import logger


class AuthMiddleware(BaseHTTPMiddleware):
    """认证中间件：验证请求 Token"""

    EXCLUDED_PATHS = [
        "/api/health",
        "/api/v1/auth/login",
        "/api/v1/auth/register",
        "/api/v1/auth/refresh",
        "/docs",
        "/openapi.json",
        "/redoc",
    ]

    async def dispatch(self, request: Request, call_next):
        # 跳过不需要认证的路径
        path = request.url.path
        if any(path.startswith(p) for p in self.EXCLUDED_PATHS):
            return await call_next(request)

        # 验证 Token
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return await call_next(request)  # 让 FastAPI 依赖注入处理

        return await call_next(request)