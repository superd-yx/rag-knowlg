"""
审计中间件：记录操作日志到 DB + 文件

扩展说明（Phase 10）：
- 原 AuditMiddleware 仅写 logger.info 日志文件，无法查询统计
- 现扩展为双写：文件日志保留 + DB 审计日志（audit_logs 表）
- DB 写入失败不阻塞响应（try/except 吞异常）
- 仅对 POST/PUT/DELETE/PATCH 写审计 DB（避免 GET + 探针路径污染）

扩展说明（Phase C - 实时推送）：
- DB 写入成功后追加 Redis pubsub 发布到 ops:audit:events 通道
- 前端 SSE 端点订阅该通道，实现 live tail 实时日志流
- 发布失败仅 debug 日志，不影响审计主流程

扩展说明（制造业合规增强 - Task 2）：
- PUT/PATCH 请求在 call_next 前异步预读旧资源快照（before_value）
- call_next 后从响应 body 解析新状态（after_value），重新包装响应以让 body 可被后续读取
- 异常或读取失败时 before_value/after_value 置 null，不阻塞响应
- 仅对 knowledge/items/{uuid} 等支持 diff 的资源路径预读快照
"""
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Optional, Tuple
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response as StarletteResponse
from jose import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.logging import logger
from app.models.analytics import AuditLog


class AuditMiddleware(BaseHTTPMiddleware):
    """审计中间件：记录 API 调用日志到 DB + 文件"""

    # 不记录审计的路径前缀（避免日志爆炸）
    EXCLUDE_PATHS = {
        "/api/health",
        "/metrics",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/favicon.ico",
        "/grafana",
        "/alertmanager",
    }

    async def dispatch(self, request: Request, call_next):
        start_time = time.time()

        # Task 2.1: PUT/PATCH 预读旧资源快照（before_value）
        # 仅对支持 diff 的资源路径读取，失败置 None 不阻塞请求
        before_snapshot = None
        is_diff_method = request.method in ("PUT", "PATCH")
        if (
            settings.AUDIT_LOG_ENABLED
            and self._should_audit(request)
            and is_diff_method
        ):
            try:
                before_snapshot = await self._read_before_snapshot(request)
            except Exception as e:
                logger.warning(f"读取 before_snapshot 失败: {e}")
                before_snapshot = None

        response = await call_next(request)
        duration = (time.time() - start_time) * 1000

        # 1. 文件日志（保留原有行为）
        logger.info(
            f"{request.method} {request.url.path} | "
            f"status={response.status_code} | "
            f"duration={duration:.2f}ms"
        )

        # 2. DB 审计日志（仅对需审计的请求）
        if settings.AUDIT_LOG_ENABLED and self._should_audit(request):
            try:
                # Task 2.2: 仅对 before_snapshot 存在的 2xx PUT/PATCH 响应读取 body 解析 after_value
                after_value = None
                if (
                    before_snapshot is not None
                    and 200 <= response.status_code < 300
                ):
                    response, after_value = await self._extract_after_value(response)

                await self._write_audit_log(
                    request, response, duration, before_snapshot, after_value
                )
            except Exception as e:
                logger.warning(f"审计日志写入 DB 失败: {e}")

        return response

    def _should_audit(self, request: Request) -> bool:
        """判断是否需要写 DB 审计：仅 POST/PUT/DELETE/PATCH + 非 EXCLUDE 路径"""
        if request.method not in ("POST", "PUT", "DELETE", "PATCH"):
            return False
        path = request.url.path
        for prefix in self.EXCLUDE_PATHS:
            if path.startswith(prefix):
                return False
        return True

    async def _write_audit_log(
        self,
        request: Request,
        response,
        duration: float,
        before_value: Optional[dict] = None,
        after_value: Optional[dict] = None,
    ):
        """异步写 DB（失败不阻塞响应）+ Redis pubsub 实时推送

        Task 2: before_value/after_value 记录 PUT/PATCH 资源修改前/后快照，
        POST 创建资源时均为 None，GET 不审计。
        """
        # 从 JWT 提取 user_id/tenant_id
        user_id, tenant_id = self._extract_user(request)
        # 解析 resource_type/resource_id 从 path
        resource_type, resource_id = self._parse_resource(request.url.path)
        # action 由 method + path 推导
        action = self._derive_action(request.method, request.url.path)

        async with async_session_factory() as db:
            log = AuditLog(
                user_id=user_id,
                tenant_id=tenant_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                detail={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": round(duration, 2),
                    "query_params": dict(request.query_params),
                },
                before_value=before_value,
                after_value=after_value,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent", ""),
            )
            db.add(log)
            await db.commit()
            await db.refresh(log)  # 取 server_default 生成的 id/created_at

        # Redis pubsub 实时推送（仅在 DB 写入成功后）
        if settings.AUDIT_REALTIME_PUSH_ENABLED:
            await self._publish_audit_event(log, response.status_code, duration)

    async def _publish_audit_event(self, log: AuditLog, status: int, duration: float):
        """发布审计事件到 Redis ops:audit:events 通道

        发布失败仅 debug 日志，不影响审计主流程。
        """
        try:
            import redis.asyncio as aioredis
            event = {
                "id": str(log.id),
                "user_id": str(log.user_id) if log.user_id else None,
                "tenant_id": str(log.tenant_id) if log.tenant_id else None,
                "action": log.action,
                "resource_type": log.resource_type,
                "resource_id": str(log.resource_id) if log.resource_id else None,
                "ip_address": log.ip_address,
                "status": status,
                "duration_ms": round(duration, 2),
                "path": log.detail.get("path") if log.detail else None,
                "method": log.detail.get("method") if log.detail else None,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
            try:
                await r.publish("ops:audit:events", json.dumps(event, ensure_ascii=False))
            finally:
                await r.close()
        except Exception as e:
            logger.debug(f"Redis pubsub 发布失败（不影响审计）: {e}")

    def _extract_user(self, request: Request):
        """从 Authorization 头解析 JWT payload（不验签，仅取 claim）"""
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            try:
                payload = jwt.decode(
                    auth[7:],
                    settings.JWT_SECRET_KEY,
                    algorithms=[settings.JWT_ALGORITHM],
                    options={"verify_exp": False, "verify_aud": False},
                )
                uid = payload.get("sub")
                tid = payload.get("tenant_id")
                return (
                    uuid.UUID(uid) if uid else None,
                    uuid.UUID(tid) if tid else None,
                )
            except Exception:
                return (None, None)
        return (None, None)

    def _parse_resource(self, path: str):
        """从 URL path 解析 resource_type/resource_id

        例：/api/v1/admin/users/abc-123 → ("admin", UUID("abc-123"))
            /api/v1/ops/audit/logs → ("ops", None)
        """
        parts = path.strip("/").split("/")
        if len(parts) >= 4 and parts[0] == "api" and parts[1] == "v1":
            resource_type = parts[2]  # knowledge/approval/admin/ops/auth/chat/analytics
            if len(parts) >= 5:
                try:
                    return (resource_type, uuid.UUID(parts[4]))
                except ValueError:
                    pass
            return (resource_type, None)
        return (None, None)

    def _derive_action(self, method: str, path: str) -> str:
        """由 method + path 推导 action"""
        if "/login" in path:
            return "login"
        if "/logout" in path:
            return "logout"
        if "/deploy" in path:
            return "deploy"
        if "/config" in path:
            return "config_update"
        if "/approve" in path:
            return "approve"
        if "/reject" in path:
            return "approve"
        return {"POST": "create", "PUT": "update", "DELETE": "delete", "PATCH": "update"}.get(method, "other")

    # ==================== Task 2: diff 快照辅助方法 ====================

    def _parse_diff_resource(self, path: str) -> Tuple[Optional[str], Optional[uuid.UUID]]:
        """解析需要 diff 的资源类型和 ID

        仅返回支持 before/after 快照的资源：
        - /api/v1/knowledge/items/{uuid} → ("knowledge_item", UUID)
        - /api/v1/admin/users/{uuid}     → ("admin_user", UUID)
        其他路径返回 (None, None)
        """
        parts = path.strip("/").split("/")
        if len(parts) < 5 or parts[0] != "api" or parts[1] != "v1":
            return (None, None)
        if parts[2] == "knowledge" and parts[3] == "items":
            try:
                return ("knowledge_item", uuid.UUID(parts[4]))
            except ValueError:
                return (None, None)
        if parts[2] == "admin" and parts[3] == "users":
            try:
                return ("admin_user", uuid.UUID(parts[4]))
            except ValueError:
                return (None, None)
        return (None, None)

    async def _read_before_snapshot(self, request: Request) -> Optional[dict]:
        """Task 2.1: 读取旧资源快照（仅对支持的资源类型）

        使用独立 session 查询，不影响主请求事务。
        资源不存在或路径不匹配时返回 None。
        """
        resource_kind, resource_id = self._parse_diff_resource(request.url.path)
        if resource_kind is None or resource_id is None:
            return None

        async with async_session_factory() as db:
            if resource_kind == "knowledge_item":
                from app.models.knowledge import KnowledgeItem
                result = await db.execute(
                    select(KnowledgeItem).where(KnowledgeItem.id == resource_id)
                )
                item = result.scalar_one_or_none()
                if item is None:
                    return None
                return {
                    "title": item.title,
                    "content": item.content,
                    "content_type": item.content_type,
                    "tags": list(item.tags) if item.tags else [],
                    "classification": item.classification,
                    "status": item.status,
                    "version": item.version,
                }
            if resource_kind == "admin_user":
                from app.models.user import User
                result = await db.execute(
                    select(User).where(User.id == resource_id)
                )
                user = result.scalar_one_or_none()
                if user is None:
                    return None
                return {
                    "username": user.username,
                    "email": user.email,
                    "role": user.role,
                    "status": user.status,
                    "display_name": user.display_name,
                }
        return None

    async def _extract_after_value(self, response) -> Tuple:
        """Task 2.2: 读取响应 body 流并解析 after_value，重新包装响应以让 body 可被后续读取

        StreamingResponse 的 body_iterator 只能消费一次，读取后需重新包装为
        普通 Response（缓存 body 字节），参考 Starlette 中间件 body 缓存模式。

        返回 (new_response, after_value)
        - after_value 为响应 body JSON 的 data 字段（若存在），否则为整个 body 解析结果
        - body 非 JSON 或解析失败时 after_value = None
        """
        # 消费 body_iterator 收集完整 body
        chunks = []
        async for chunk in response.body_iterator:
            if isinstance(chunk, str):
                chunks.append(chunk.encode("utf-8"))
            else:
                chunks.append(chunk)
        body = b"".join(chunks)

        # 重新包装响应（保留状态码与头部，body 以缓存字节形式提供）
        new_response = StarletteResponse(
            content=body,
            status_code=response.status_code,
            headers=dict(response.headers),
            media_type=response.media_type,
        )

        # 解析 after_value
        after_value = None
        try:
            data = json.loads(body)
            if isinstance(data, dict) and "data" in data:
                after_value = data["data"] if isinstance(data["data"], dict) else data
            else:
                after_value = data
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            after_value = None

        return new_response, after_value
