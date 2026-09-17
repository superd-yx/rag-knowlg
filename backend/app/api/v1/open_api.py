"""
Task 17 (P2-11) API 开放生态：标准 API + 开发者凭证管理

端点：
- /open/keys           开发者凭证管理（JWT 用户态）：创建/列表/吊销/用量
- /open/retrieve       混合检索（Bearer sk- api-key）
- /open/graph/explore  图谱实体探查（Bearer sk- api-key）
- /open/approvals      审批请求查询（Bearer sk- api-key）
- /open/usage          用量统计（JWT 用户态）

对外调用统一走 api-key 鉴权：租户隔离 + 每日配额 + 全量审计。
"""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.logging import logger
from app.core.security import PermissionChecker, get_current_user
from app.models.analytics import AuditLog
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.open_api import ApiKey
from app.models.user import User
from app.schemas import ApiResponse

router = APIRouter()
bearer_scheme = HTTPBearer(auto_error=False)

KEY_PREFIX = "sk-"
DEFAULT_QUOTA_PER_DAY = 1000


# ==================== api-key 鉴权依赖 ====================
async def authenticate_api_key(db: AsyncSession, raw_key: str) -> dict:
    """校验 api-key（供 FastAPI 依赖与 MCP 工具共用）

    - key 哈希比对（库中不存明文）
    - 校验 active 状态 / 过期时间 / 每日配额（超限 429）
    - 每次调用：配额计数 + 审计落库
    """
    if not (raw_key or "").startswith(KEY_PREFIX):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="缺少有效的 API Key（sk- 开头）")
    key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
    row = (
        await db.execute(select(ApiKey).where(ApiKey.key_hash == key_hash))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="API Key 无效")
    if row.status != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="API Key 已吊销")
    if row.expires_at is not None and row.expires_at < datetime.utcnow():
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="API Key 已过期")
    if row.used_today >= (row.quota_per_day or DEFAULT_QUOTA_PER_DAY):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail="今日免费额度已用尽")
    # 配额计数 + 审计
    row.used_today += 1
    row.last_used_at = datetime.utcnow()
    db.add(
        AuditLog(
            user_id=row.user_id,
            tenant_id=row.tenant_id,
            action="open_api.access",
            resource_type="api_key",
            resource_id=row.id,
            detail={"key_prefix": row.key_prefix, "channel": "api"},
        )
    )
    await db.commit()
    return {
        "user_id": row.user_id,
        "tenant_id": str(row.tenant_id) if row.tenant_id else None,
        "role": "api_user",
        "api_key_id": str(row.id),
    }


async def resolve_api_key(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """FastAPI 依赖：从 Bearer 头解析并校验 api-key"""
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="缺少有效的 API Key（sk- 开头）")
    return await authenticate_api_key(db, credentials.credentials)


def _mask(key: str) -> str:
    """sk- 开头显示前 8 位 + ***"""
    return key[:8] + "***" if key else ""


# ==================== 开发者凭证管理（JWT 用户态） ====================
@router.post("/keys", response_model=ApiResponse)
async def create_api_key(
    name: str = Query(..., min_length=1, max_length=100, description="凭证名称"),
    quota_per_day: int = Query(DEFAULT_QUOTA_PER_DAY, ge=100, le=1000000, description="每日请求配额"),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(PermissionChecker(["integration:manage"])),
):
    """创建 API Key：返回明文仅此一次（sk- 前缀），请立即保存

    权限收紧：ROLE_PERMISSIONS 中仅 super_admin / admin 具备 integration:manage
    （tenant_admin / editor / viewer 均无），因此凭证创建仅限全局管理员角色。
    """
    user_id = uuid.UUID(current_user["user_id"])
    tenant_id = uuid.UUID(current_user["tenant_id"]) if current_user.get("tenant_id") else None
    raw_key = KEY_PREFIX + secrets.token_hex(16)  # sk- + 32 hex
    row = ApiKey(
        user_id=user_id,
        tenant_id=tenant_id,
        name=name,
        key_prefix=_mask(raw_key),
        key_hash=hashlib.sha256(raw_key.encode()).hexdigest(),
        quota_per_day=quota_per_day,
    )
    db.add(row)
    db.add(
        AuditLog(
            user_id=user_id,
            tenant_id=tenant_id,
            action="open_api.key_create",
            resource_type="api_key",
            resource_id=row.id,
            detail={"name": name, "quota_per_day": quota_per_day},
        )
    )
    await db.commit()
    await db.refresh(row)
    return ApiResponse(
        data={
            "id": str(row.id),
            "name": row.name,
            "api_key": raw_key,  # 仅此一次
            "key_prefix": row.key_prefix,
            "quota_per_day": row.quota_per_day,
            "created_at": row.created_at.isoformat(),
        }
    )


@router.get("/keys", response_model=ApiResponse)
async def list_api_keys(
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(PermissionChecker(["chat:use"])),
):
    """列出当前用户全部 API Key（仅前缀，不回显明文）"""
    user_id = uuid.UUID(current_user["user_id"])
    rows = (
        await db.execute(
            select(ApiKey)
            .where(ApiKey.user_id == user_id)
            .order_by(ApiKey.created_at.desc())
        )
    ).scalars().all()
    return ApiResponse(
        data={
            "items": [
                {
                    "id": str(r.id),
                    "name": r.name,
                    "key_prefix": r.key_prefix,
                    "status": r.status,
                    "quota_per_day": r.quota_per_day,
                    "used_today": r.used_today,
                    "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
                    "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]
        }
    )


@router.delete("/keys/{key_id}", response_model=ApiResponse)
async def revoke_api_key(
    key_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(PermissionChecker(["integration:manage"])),
):
    """吊销 API Key（幂等）

    权限收紧：与凭证创建一致，仅 super_admin / admin（integration:manage）可吊销。
    """
    user_id = uuid.UUID(current_user["user_id"])
    row = (
        await db.execute(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="API Key 不存在")
    row.status = "revoked"
    db.add(
        AuditLog(
            user_id=user_id,
            tenant_id=row.tenant_id,
            action="open_api.key_revoke",
            resource_type="api_key",
            resource_id=row.id,
            detail={"name": row.name},
        )
    )
    await db.commit()
    return ApiResponse(data={"id": str(row.id), "status": "revoked"})


@router.get("/usage", response_model=ApiResponse)
async def open_api_usage(
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(PermissionChecker(["chat:use"])),
):
    """当前用户 API Key 用量汇总（免费额度看板）"""
    user_id = uuid.UUID(current_user["user_id"])
    rows = (
        await db.execute(select(ApiKey).where(ApiKey.user_id == user_id))
    ).scalars().all()
    total_quota = sum(r.quota_per_day for r in rows if r.status == "active")
    total_used = sum(r.used_today for r in rows if r.status == "active")
    return ApiResponse(
        data={
            "total_quota": total_quota,
            "total_used": total_used,
            "remaining": max(0, total_quota - total_used),
            "key_count": len([r for r in rows if r.status == "active"]),
        }
    )


# ==================== 开放能力（Bearer sk- api-key） ====================
@router.get("/retrieve", response_model=ApiResponse)
async def open_retrieve(
    query: str = Query(..., min_length=1, max_length=500, description="检索问题/关键词"),
    top_k: int = Query(5, ge=1, le=20, description="返回条数上限"),
    db: AsyncSession = Depends(get_db),
    api_key_ctx: dict = Depends(resolve_api_key),
):
    """混合检索（向量+关键词+图谱融合），按调用者租户/密级/知识库成员资格过滤"""
    from app.api.v1.chat import _build_user_context
    from app.rag.retriever import HybridRetriever

    user_context = await _build_user_context(
        db, api_key_ctx, uuid.UUID(api_key_ctx["tenant_id"]) if api_key_ctx.get("tenant_id") else None
    )
    retriever = HybridRetriever()
    try:
        results = await retriever.retrieve(query, top_k=top_k, user_context=user_context)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[open_api.retrieve] 检索失败: {e}")
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"检索失败: {e}") from e
    payload = [
        {
            "title": r.get("title"),
            "content": (r.get("content") or "")[:500],
            "source": r.get("source"),
            "score": round(float(r.get("score") or 0), 4),
            "item_id": str(r["item_id"]) if r.get("item_id") else None,
            "kb_id": str(r["kb_id"]) if r.get("kb_id") else None,
            "start_line": r.get("start_line"),
            "end_line": r.get("end_line"),
        }
        for r in results
    ]
    return ApiResponse(
        data={
            "query": query,
            "total": len(payload),
            "results": payload,
            "trace": retriever.last_trace,
        }
    )


@router.get("/graph/explore", response_model=dict)
async def open_graph_explore(
    entity: str = Query(..., min_length=1, max_length=200, description="实体名"),
    depth: int = Query(1, ge=1, le=3, description="跳数"),
    api_key_ctx: dict = Depends(resolve_api_key),
):
    """知识图谱实体邻域探查（与 /knowledge/graph/explore 同源数据）"""
    from app.rag.graph_client import graph_client

    try:
        cypher = """
        MATCH (e:Entity {name: $entity})
        OPTIONAL MATCH (e)-[r]-(n)
        WHERE (n:Entity OR n:KnowledgeItem)
        RETURN n.id AS nid, n.name AS nname, n.title AS ntitle,
               labels(n) AS nlabels, type(r) AS rtype, r.kb_id AS rkb
        LIMIT 100
        """
        if not graph_client._ensure_driver():
            return {"success": True, "data": {"available": False, "entity": entity, "error": "知识图谱未启用/不可用"}}
        records = []
        async with graph_client._driver.session() as session:
            result = await session.run(cypher, {"entity": entity})
            async for rec in result:
                records.append(
                    {
                        "id": str(rec.get("nid") or rec.get("nname") or ""),
                        "name": rec.get("nname") or rec.get("ntitle") or str(rec.get("nid") or ""),
                        "labels": list(rec.get("nlabels") or []),
                        "relation_type": rec.get("rtype"),
                        "kb_id": rec.get("rkb"),
                    }
                )
        mentions = await graph_client.search_by_entities([entity], top_k=10)
        return {
            "success": True,
            "data": {
                "available": True,
                "entity": entity,
                "depth": depth,
                "neighbors": records,
                "mentions": mentions,
            },
        }
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[open_api.graph] 图谱探查失败 entity={entity}: {e}")
        return {"success": True, "data": {"available": False, "entity": entity, "error": str(e)}}


@router.get("/approvals", response_model=ApiResponse)
async def open_approvals(
    status_filter: str = Query("pending", alias="status", pattern="^(pending|approved|rejected|all)$", description="审批状态"),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    api_key_ctx: dict = Depends(resolve_api_key),
):
    """审批请求查询（调用者租户范围内）"""
    tenant_id = api_key_ctx.get("tenant_id")
    stmt = (
        select(ApprovalRequest)
        .join(ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id, isouter=True)
        .order_by(ApprovalRequest.created_at.desc())
    )
    if status_filter != "all":
        stmt = stmt.where(ApprovalRequest.status == status_filter)
    if tenant_id:
        stmt = stmt.where(ApprovalWorkflow.tenant_id == uuid.UUID(tenant_id))
    rows = (
        await db.execute(stmt.offset((page - 1) * page_size).limit(page_size))
    ).scalars().all()
    return ApiResponse(
        data={
            "items": [
                {
                    "id": str(r.id),
                    "knowledge_id": str(r.knowledge_id),
                    "status": r.status,
                    "request_type": r.request_type,
                    "submitter_id": str(r.submitter_id),
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
            "page": page,
            "page_size": page_size,
            "total": len(rows),
        }
    )
