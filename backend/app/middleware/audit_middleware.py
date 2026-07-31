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
import re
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

    # ===== 快照注册表（注册表驱动通用 before/after 快照）=====
    # 每个条目：path_pattern 正则（?P<id> 捕获资源 UUID）、model 动态 import 路径、
    # exclude_fields 排除敏感/审计无关列。
    # 新增 PUT/PATCH 资源时在此注册即可获得 diff 快照能力，无需修改 if/elif。
    AUDIT_SNAPSHOT_REGISTRY = {
        "knowledge_item": {
            "path_pattern": r"^/api/v1/knowledge/items/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.knowledge.KnowledgeItem",
            "exclude_fields": {"created_at", "updated_at"},
        },
        "knowledge_base": {
            "path_pattern": r"^/api/v1/knowledge/bases/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.knowledge.KnowledgeBase",
            "exclude_fields": {"created_at"},
        },
        "qa_pair": {
            "path_pattern": r"^/api/v1/knowledge/qa-pairs/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.knowledge.QAPair",
            "exclude_fields": {"created_at"},
        },
        "kb_member": {
            "path_pattern": r"^/api/v1/knowledge/bases/[0-9a-f-]{36}/members/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.knowledge.KnowledgeBaseMember",
            "exclude_fields": {"granted_at"},
        },
        "admin_user": {
            "path_pattern": r"^/api/v1/admin/users/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.user.User",
            "exclude_fields": {"created_at", "updated_at", "hashed_password", "mfa_secret"},
        },
        "tenant": {
            "path_pattern": r"^/api/v1/admin/tenants/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.user.Tenant",
            "exclude_fields": {"created_at"},
        },
        "chat_session": {
            "path_pattern": r"^/api/v1/chat/sessions/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.chat.ChatSession",
            "exclude_fields": {"created_at", "updated_at"},
        },
        "skill": {
            "path_pattern": r"^/api/v1/skill/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.skill.Skill",
            "exclude_fields": {"created_at", "updated_at"},
        },
        "skill_template": {
            "path_pattern": r"^/api/v1/skill/templates/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.skill.SkillTemplate",
            "exclude_fields": {"created_at", "updated_at"},
        },
        "agent_template": {
            "path_pattern": r"^/api/v1/agent/templates/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.agent.AgentTemplate",
            "exclude_fields": {"created_at", "updated_at"},
        },
        "test_case": {
            "path_pattern": r"^/api/v1/ops/test-cases/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.ops.TestCase",
            "exclude_fields": {"created_at", "updated_at"},
        },
        "audit_rule": {
            "path_pattern": r"^/api/v1/ops/audit/rules/(?P<id>[0-9a-f-]{36})$",
            "model": "app.models.analytics.AuditRule",
            "exclude_fields": {"created_at", "updated_at"},
        },
    }

    # 敏感列默认排除清单（防密码/密钥进审计快照）
    SENSITIVE_SNAPSHOT_FIELDS = {
        "hashed_password", "mfa_secret", "password_hash", "secret_key", "api_key", "encryption_key",
    }

    def _parse_diff_resource(self, path: str) -> Tuple[Optional[str], Optional[uuid.UUID]]:
        """解析需要 diff 的资源类型和 ID

        遍历 AUDIT_SNAPSHOT_REGISTRY 正则匹配 URL 路径，返回 (kind, UUID)。
        未注册的资源返回 (None, None)（无 before/after 快照）。
        """
        for kind, cfg in self.AUDIT_SNAPSHOT_REGISTRY.items():
            match = re.match(cfg["path_pattern"], path)
            if match:
                try:
                    return (kind, uuid.UUID(match.group("id")))
                except (ValueError, IndexError):
                    return (kind, None)
        return (None, None)

    async def _read_before_snapshot(self, request: Request) -> Optional[dict]:
        """读取旧资源快照（注册表驱动，通用化）

        使用独立 session 查询，不影响主请求事务。
        资源不存在、路径未注册或查询失败时返回 None（不阻塞请求）。
        """
        resource_kind, resource_id = self._parse_diff_resource(request.url.path)
        if resource_kind is None or resource_id is None:
            return None

        cfg = self.AUDIT_SNAPSHOT_REGISTRY.get(resource_kind)
        if cfg is None:
            return None

        # 动态 import 模型（避免中间件顶部全量 import 造成循环依赖）
        try:
            import importlib
            module_name, _, class_name = cfg["model"].rpartition(".")
            model_cls = getattr(importlib.import_module(module_name), class_name)
        except Exception as e:
            logger.warning(f"审计快照模型导入失败: {cfg.get('model')}: {e}")
            return None

        exclude = set(cfg.get("exclude_fields") or ()) | self.SENSITIVE_SNAPSHOT_FIELDS
        try:
            from sqlalchemy import inspect as sa_inspect
            async with async_session_factory() as db:
                result = await db.execute(select(model_cls).where(model_cls.id == resource_id))
                obj = result.scalar_one_or_none()
                if obj is None:
                    return None
                snapshot = {}
                for col in sa_inspect(model_cls).mapper.column_attrs:
                    if col.key in exclude or col.key == "id":
                        continue
                    value = getattr(obj, col.key, None)
                    snapshot[col.key] = self._snapshot_value(value)
                return snapshot
        except Exception as e:
            logger.warning(f"读取 before_snapshot 失败: {resource_kind}: {e}")
            return None

    @staticmethod
    def _snapshot_value(value):
        """快照值序列化：datetime/UUID → str，list/dict → JSON，长文本截断防膨胀"""
        if value is None:
            return None
        if isinstance(value, (datetime,)):
            return value.isoformat()
        if isinstance(value, uuid.UUID):
            return str(value)
        if isinstance(value, (list, dict)):
            try:
                return json.dumps(value, ensure_ascii=False, default=str)
            except Exception:
                return str(value)
        if isinstance(value, str) and len(value) > 2000:
            return value[:2000] + "..."
        return value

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
