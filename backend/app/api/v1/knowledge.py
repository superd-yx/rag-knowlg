"""
知识库管理 API
"""
import asyncio
import difflib
import hashlib
import io
import os
import uuid
from datetime import datetime, timezone

import aiofiles
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.database import get_db
from app.core.item_status_machine import transition_status
from app.core.logging import logger
from app.core.security import get_current_user, verify_file_access_token
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.knowledge import (
    DocumentAccessToken,
    DocumentChunk,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeItem,
    KnowledgeVersion,
    QAPair,
)
from app.models.pipeline import PipelineRun
from app.models.user import User
from app.schemas import (
    ApiResponse,
    DocumentAccessRequest,
    KnowledgeBaseCreate,
    KnowledgeBaseMemberCreate,
    KnowledgeBaseMemberUpdate,
    KnowledgeBaseResponse,
    KnowledgeBaseUpdate,
    KnowledgeItemCreate,
    KnowledgeItemResponse,
    KnowledgeItemUpdate,
    KnowledgeVersionResponse,
    QAPairBatchImport,
    QAPairCreate,
    QAPairResponse,
    QAPairUpdate,
    to_utc_iso,
)

router = APIRouter()


def _check_tenant_access(resource_tenant_id, current_user):
    """S-5: 租户归属校验，越权返回 404（不泄露存在性）。
    显式切换租户后，即使 super_admin 也只允许访问选中租户的资源。"""
    switched = current_user.get("switched_tenant_id")
    if switched:
        if str(resource_tenant_id) != str(switched):
            raise HTTPException(status_code=404, detail="资源不存在")
        return
    if current_user.get("role") == "super_admin":
        return
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None or str(resource_tenant_id) != str(user_tenant):
        raise HTTPException(status_code=404, detail="资源不存在")


def _user_tenant_filter(current_user):
    """S-5: 当前生效的租户 UUID。

    显式切换租户后，即使 super_admin 也按其过滤（返回选中租户，非 None）；
    未切换时：super_admin → None（全量），其他 → 自身租户（无租户则 None）。
    """
    switched = current_user.get("switched_tenant_id")
    if switched:
        return uuid.UUID(switched)
    if current_user.get("role") == "super_admin":
        return None
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None:
        return None
    return uuid.UUID(user_tenant)


def _normalize_utc_naive(v):
    """P0-02: 效期输入归一化为 UTC naive datetime（与库内 datetime.utcnow() 风格一致）

    兼容 ISO 字符串（含 Z/+08:00 后缀）与 datetime 对象；非法字符串抛 400。
    """
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            v = datetime.fromisoformat(s)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"无效的时间格式: {v}")
    if v.tzinfo is not None:
        v = v.astimezone(timezone.utc).replace(tzinfo=None)
    return v


# ==================== 模块 A：KB 权限校验辅助 ====================

# 全局角色可绕过 KB 成员校验
_GLOBAL_ADMIN_ROLES = {"super_admin", "admin"}


async def _check_kb_admin(db: AsyncSession, kb_id: uuid.UUID, current_user: dict) -> KnowledgeBase:
    """校验当前用户是该 KB 的管理员（kb_admin）或全局 admin/super_admin；不通过抛 403"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        return kb
    member_result = await db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.user_id == uuid.UUID(current_user["user_id"]),
        )
    )
    member = member_result.scalar_one_or_none()
    if not member or member.role != "kb_admin":
        raise HTTPException(status_code=403, detail="需要知识库管理员权限")
    return kb


async def _check_kb_member(
    db: AsyncSession, kb_id: uuid.UUID, current_user: dict
) -> KnowledgeBaseMember | None:
    """返回当前用户在该 KB 的成员关系；非成员返回 None（全局 admin 返回虚拟 admin）"""
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        # 虚拟 admin 关系，不落库
        return KnowledgeBaseMember(
            kb_id=kb_id,
            user_id=uuid.UUID(current_user["user_id"]),
            role="kb_admin",
        )
    member_result = await db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.user_id == uuid.UUID(current_user["user_id"]),
        )
    )
    return member_result.scalar_one_or_none()


async def _get_active_access_token(
    db: AsyncSession,
    item_id: uuid.UUID,
    user_id: uuid.UUID,
    access_type: str,
) -> DocumentAccessToken | None:
    """查询当前用户对该条目指定访问类型的有效令牌"""
    result = await db.execute(
        select(DocumentAccessToken).where(
            DocumentAccessToken.knowledge_id == item_id,
            DocumentAccessToken.user_id == user_id,
            DocumentAccessToken.access_type == access_type,
            DocumentAccessToken.status == "active",
            DocumentAccessToken.expires_at > datetime.utcnow(),
        ).order_by(DocumentAccessToken.expires_at.desc()).limit(1)
    )
    return result.scalar_one_or_none()


async def _check_document_access_permission(
    db: AsyncSession,
    item: KnowledgeItem,
    kb: KnowledgeBase,
    current_user: dict,
    access_type: str,
) -> None:
    """模块 A：根据密级 + KB 策略 + 成员权限校验；不通过抛 403（带 need_approval 标识）"""
    classification = item.classification or "internal"
    # public/internal：租户内可见，直接通过
    if classification in ("public", "internal"):
        return

    # 机密/绝密：先看 KB 策略是否允许直接访问
    if classification == "confidential":
        allowed = (
            kb.allow_confidential_preview if access_type == "preview"
            else kb.allow_confidential_download
        )
    else:  # secret
        allowed = (
            kb.allow_secret_preview if access_type == "preview"
            else kb.allow_secret_download
        )

    if allowed:
        # 策略允许直接访问，但仍需是 KB 成员或全局 admin
        member = await _check_kb_member(db, kb.id, current_user)
        if member is not None:
            return
        raise HTTPException(403, "非该知识库成员，无法访问机密/绝密文档")

    # 策略不允许直接访问：检查是否有有效临时令牌
    token = await _get_active_access_token(
        db, item.id, uuid.UUID(current_user["user_id"]), access_type
    )
    if token is not None:
        return  # 有临时令牌，允许访问

    # 都没有：返回 403 + 提示发起访问审批
    raise HTTPException(
        status_code=403,
        detail={
            "message": "该文档为机密/绝密，需发起访问审批",
            "need_approval": True,
            "knowledge_id": str(item.id),
            "classification": classification,
            "access_type": access_type,
        },
    )


# ==================== 知识库 CRUD ====================

@router.get("/bases", response_model=ApiResponse)
async def list_knowledge_bases(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识库列表"""
    creator = aliased(User)
    query = select(
        KnowledgeBase,
        creator.username.label("created_by_username"),
        creator.display_name.label("created_by_display"),
    ).outerjoin(creator, KnowledgeBase.created_by == creator.id)
    if status:
        query = query.where(KnowledgeBase.status == status)

    count_query = select(func.count()).select_from(KnowledgeBase)
    if status:
        count_query = count_query.where(KnowledgeBase.status == status)

    # S-5: 非超管只能查看本租户知识库
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_query = count_query.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        # 无租户的非超管返回空集
        query = query.where(False)
        count_query = count_query.where(False)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(KnowledgeBase.created_at.desc()))
    rows = result.all()

    items = []
    for row in rows:
        kb = row[0]
        created_by_name = f"{row.created_by_display} {row.created_by_username}" if row.created_by_display else (row.created_by_username or None)
        items.append({
            "id": str(kb.id),
            "name": kb.name,
            "description": kb.description,
            "category": kb.category,
            "chunk_strategy": kb.chunk_strategy,
            "status": kb.status,
            "doc_count": kb.doc_count,
            "chunk_count": kb.chunk_count,
            "default_classification": kb.default_classification or "internal",
            "allow_confidential_preview": kb.allow_confidential_preview,
            "allow_confidential_download": kb.allow_confidential_download,
            "allow_secret_preview": kb.allow_secret_preview,
            "allow_secret_download": kb.allow_secret_download,
            "created_by_name": created_by_name,
            "created_at": to_utc_iso(kb.created_at),
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/bases", response_model=ApiResponse)
async def create_knowledge_base(
    data: KnowledgeBaseCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建知识库"""
    # S-5: 必须有所属租户
    if not current_user.get("tenant_id"):
        raise HTTPException(status_code=403, detail="当前用户无所属租户，无法创建知识库")
    kb = KnowledgeBase(
        tenant_id=uuid.UUID(current_user["tenant_id"]),
        name=data.name,
        description=data.description,
        category=data.category,
        chunk_strategy=data.chunk_strategy,
        embedding_model=data.embedding_model,
        default_classification=data.default_classification or "internal",
        created_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(kb)
    await db.flush()
    # 模块 A：创建者自动成为该 KB 的 kb_admin
    creator_member = KnowledgeBaseMember(
        kb_id=kb.id,
        user_id=uuid.UUID(current_user["user_id"]),
        role="kb_admin",
        granted_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(creator_member)
    return ApiResponse(message="知识库创建成功", data={"id": str(kb.id)})


@router.get("/bases/{kb_id}", response_model=ApiResponse)
async def get_knowledge_base(
    kb_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识库详情"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)
    return ApiResponse(data=KnowledgeBaseResponse.model_validate(kb).model_dump(mode="json"))


@router.put("/bases/{kb_id}", response_model=ApiResponse)
async def update_knowledge_base(
    kb_id: uuid.UUID,
    data: KnowledgeBaseUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新知识库"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)

    update_data = data.model_dump(exclude_unset=True)
    # 模块 A：密级策略字段仅 kb_admin / super_admin / admin 可修改
    _POLICY_FIELDS = {
        "default_classification",
        "allow_confidential_preview",
        "allow_confidential_download",
        "allow_secret_preview",
        "allow_secret_download",
    }
    if update_data.keys() & _POLICY_FIELDS:
        # 需 KB 管理员权限
        await _check_kb_admin(db, kb_id, current_user)

    for key, value in update_data.items():
        setattr(kb, key, value)
    await db.flush()
    return ApiResponse(message="知识库更新成功")


@router.delete("/bases/{kb_id}", response_model=ApiResponse)
async def delete_knowledge_base(
    kb_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除知识库"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)
    await db.delete(kb)
    return ApiResponse(message="知识库已删除")


# ==================== 知识条目 CRUD ====================

@router.get("/items", response_model=ApiResponse)
async def list_knowledge_items(
    kb_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = None,
    classification: str | None = Query(None, description="密级筛选，多值用逗号分隔，如 confidential,secret"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识条目列表"""
    creator = aliased(User)
    updater = aliased(User)
    approver = aliased(User)

    query = select(
        KnowledgeItem,
        creator.username.label("created_by_username"),
        creator.display_name.label("created_by_display"),
        updater.username.label("updated_by_username"),
        updater.display_name.label("updated_by_display"),
        approver.username.label("approved_by_username"),
        approver.display_name.label("approved_by_display"),
        KnowledgeBase.name.label("kb_name"),
    ).outerjoin(creator, KnowledgeItem.created_by == creator.id
    ).outerjoin(updater, KnowledgeItem.updated_by == updater.id
    ).outerjoin(approver, KnowledgeItem.approved_by == approver.id
    ).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)

    count_base = select(func.count()).select_from(KnowledgeItem).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)
        count_base = count_base.where(KnowledgeItem.kb_id == kb_id)
    if status:
        query = query.where(KnowledgeItem.status == status)
        count_base = count_base.where(KnowledgeItem.status == status)
    # 模块 A：按密级筛选（多值）
    if classification:
        cls_list = [c.strip() for c in classification.split(",") if c.strip()]
        if cls_list:
            query = query.where(KnowledgeItem.classification.in_(cls_list))
            count_base = count_base.where(KnowledgeItem.classification.in_(cls_list))

    # S-5: 非超管仅查看本租户知识条目
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_base = count_base.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_base = count_base.where(False)

    total = (await db.execute(count_base)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(KnowledgeItem.created_at.desc()))
    rows = result.all()

    items = []
    for row in rows:
        item = row[0]
        created_by_name = f"{row.created_by_display} {row.created_by_username}" if row.created_by_display else (row.created_by_username or None)
        updated_by_name = f"{row.updated_by_display} {row.updated_by_username}" if row.updated_by_display else (row.updated_by_username or None)
        approved_by_name = f"{row.approved_by_display} {row.approved_by_username}" if row.approved_by_display else (row.approved_by_username or None)

        items.append({
            "id": str(item.id),
            "kb_id": str(item.kb_id),
            "kb_name": row.kb_name,
            "title": item.title,
            "content": item.content,
            "content_type": item.content_type,
            "file_type": item.file_type,
            "file_size": item.file_size,
            "tags": item.tags or [],
            "status": item.status,
            "version": item.version,
            "classification": item.classification or "internal",
            # P0-02: 生命周期字段随列表返回
            "effective_at": to_utc_iso(item.effective_at),
            "expire_at": to_utc_iso(item.expire_at),
            "created_by_name": created_by_name,
            "updated_by_name": updated_by_name,
            "approved_by_name": approved_by_name,
            "created_at": to_utc_iso(item.created_at),
            "updated_at": to_utc_iso(item.updated_at),
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/items", response_model=ApiResponse)
async def create_knowledge_item(
    data: KnowledgeItemCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建知识条目（手动录入）"""
    # S-5: 先校验目标知识库的租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == data.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 模块 A：KB 权限隔离 — 仅 KB 成员（kb_admin/kb_editor）可创建条目
    member = await _check_kb_member(db, data.kb_id, current_user)
    if member is None:
        raise HTTPException(status_code=403, detail="您不是该知识库的成员，无权操作")
    if member.role not in ("kb_admin", "kb_editor"):
        raise HTTPException(status_code=403, detail="需要知识库编辑者或管理员权限才能创建知识条目")

    item = KnowledgeItem(
        kb_id=data.kb_id,
        title=data.title,
        content=data.content,
        content_type=data.content_type or "manual",
        tags=data.tags,
        extra_meta=data.extra_meta,
        classification=data.classification or kb.default_classification or "internal",
        # P0-02: 创建时支持设置生效/失效时间（UTC）
        effective_at=_normalize_utc_naive(data.effective_at),
        expire_at=_normalize_utc_naive(data.expire_at),
        created_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(item)
    await db.flush()

    # 更新知识库文档计数
    kb.doc_count = (kb.doc_count or 0) + 1

    # [P3] 清除负缓存：新知识条目可能包含之前"未找到"的查询答案
    await invalidate_negative_cache_for_tenant(data.kb_id, db)

    # P1-13 治理中台：手工录入内容时异步走 run_pipeline → publish（版本/效期/密级/向量/图谱/审批联动）
    # （GOVERNANCE_ENABLE=false 时跳过，保持旧语义：手工条目不自动加工）
    from app.core.config import settings
    run_id = None
    if settings.GOVERNANCE_ENABLE and (data.content or "").strip():
        try:
            from app.services.governance import dispatch_pipeline_publish
            run_id = await dispatch_pipeline_publish(
                db, item.id, source_type="document",
                config={"rules_source": "db"},
                classification=item.classification,
                effective_at=item.effective_at,
                expire_at=item.expire_at,
                actor_id=str(current_user["user_id"]),
            )
        except Exception as e:
            logger.warning(f"触发手工条目加工失败（不阻塞创建）: {e}")

    return ApiResponse(
        message="知识条目创建成功",
        data={"id": str(item.id), "run_id": run_id},
    )


@router.get("/items/{item_id}", response_model=ApiResponse)
async def get_knowledge_item(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识条目详情"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    return ApiResponse(data=KnowledgeItemResponse.model_validate(item).model_dump(mode="json"))


@router.put("/items/{item_id}", response_model=ApiResponse)
async def update_knowledge_item(
    item_id: uuid.UUID,
    data: KnowledgeItemUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新知识条目"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 模块 A：KB 权限隔离 — 仅 KB 成员（kb_admin/kb_editor）可更新条目
    member = await _check_kb_member(db, item.kb_id, current_user)
    if member is None:
        raise HTTPException(status_code=403, detail="您不是该知识库的成员，无权操作")
    if member.role not in ("kb_admin", "kb_editor"):
        raise HTTPException(status_code=403, detail="需要知识库编辑者或管理员权限才能更新知识条目")

    # Task 13.3: 先把当前内容作为旧版本快照写入 KnowledgeVersion
    old_version = KnowledgeVersion(
        item_id=item.id,
        version=item.version,
        title=item.title,
        content=item.content,
        tags=list(item.tags) if item.tags else [],
        changed_by=uuid.UUID(current_user["user_id"]),
        change_reason=data.change_reason,
    )
    db.add(old_version)

    # 排除 change_reason，不写入 item 字段
    update_data = data.model_dump(exclude_unset=True, exclude={"change_reason"})
    # P0-02: 效期输入归一化为 UTC naive（显式 null 表示清除限制）
    if "effective_at" in update_data:
        update_data["effective_at"] = _normalize_utc_naive(update_data["effective_at"])
    if "expire_at" in update_data:
        update_data["expire_at"] = _normalize_utc_naive(update_data["expire_at"])
    for key, value in update_data.items():
        setattr(item, key, value)
    # 三写一致性：content 变化时清空内容哈希，触发下次向量化重算
    # （content_hash=None → embed 时 vector_hash != content_hash 必然执行）
    if "content" in update_data and update_data["content"] != old_version.content:
        item.content_hash = None
    item.version += 1
    item.updated_by = uuid.UUID(current_user["user_id"])
    await db.flush()
    return ApiResponse(message="知识条目更新成功", data={"id": str(item.id), "version": item.version})


@router.delete("/items/{item_id}", response_model=ApiResponse)
async def delete_knowledge_item(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除知识条目

    已审批通过的知识条目需走审批流程（knowledge_deletion 类型），
    其他状态可直接删除。
    """
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 模块 A：KB 权限隔离 — 仅 KB 管理员（kb_admin）可删除条目
    member = await _check_kb_member(db, item.kb_id, current_user)
    if member is None or member.role != "kb_admin":
        raise HTTPException(status_code=403, detail="需要知识库管理员权限才能删除")

    # 已审批通过的知识条目删除需走审批流程
    if item.status == "approved":
        # 检查是否已存在 pending 的 knowledge_deletion 审批请求
        existing_req = await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.knowledge_id == item_id,
                ApprovalRequest.request_type == "knowledge_deletion",
                ApprovalRequest.status == "pending",
            ).limit(1)
        )
        deletion_req = existing_req.scalar_one_or_none()
        if deletion_req is None:
            wf_result = await db.execute(
                select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1)
            )
            workflow = wf_result.scalar_one_or_none()
            deletion_req = ApprovalRequest(
                workflow_id=workflow.id if workflow else None,
                knowledge_id=item_id,
                submitter_id=uuid.UUID(current_user["user_id"]),
                status="pending",
                current_step=0,
                request_type="knowledge_deletion",
                auto_check_result={"passed": True, "issues": []},
            )
            db.add(deletion_req)
            await db.flush()

        item.status = "pending_deletion"
        return ApiResponse(
            message="该知识条目已审批通过，删除请求已提交审批",
            data={"approval_request_id": str(deletion_req.id), "needs_approval": True},
        )

    # 非已审批状态直接删除（需先清理关联数据，避免外键约束冲突）
    item_id_str = str(item.id)
    item_id_uuid = item.id

    # 1) 删除关联的 QA 对（QAPair 关联 document_chunks，必须先删）
    qa_result = await db.execute(
        select(QAPair.id).where(QAPair.knowledge_id == item_id_uuid)
    )
    qa_ids = [row[0] for row in qa_result.all()]
    if qa_ids:
        await db.execute(delete(QAPair).where(QAPair.knowledge_id == item_id_uuid))

    # 2) 删除关联的 DocumentChunk 并清理 Milvus/ES 向量
    chunk_result = await db.execute(
        select(DocumentChunk.id).where(DocumentChunk.knowledge_id == item_id_uuid)
    )
    chunk_ids = [str(row[0]) for row in chunk_result.all()]
    if chunk_ids:
        await db.execute(delete(DocumentChunk).where(DocumentChunk.knowledge_id == item_id_uuid))
        # 异步清理 Milvus/ES 向量（失败不阻塞）
        try:
            from app.rag.es_client import delete_chunks_from_es
            from app.rag.milvus_client import delete_chunks_from_milvus
            delete_chunks_from_milvus(chunk_ids)
            delete_chunks_from_es(chunk_ids)
        except Exception as e:
            logger.warning(f"清理 Milvus/ES 向量失败（不阻塞）: {e}")

    # 3) 取消关联的审批请求（需先清理子表记录避免外键冲突）
    req_result = await db.execute(
        select(ApprovalRequest.id).where(ApprovalRequest.knowledge_id == item_id_uuid)
    )
    req_ids = [row[0] for row in req_result.all()]
    if req_ids:
        # 3a) 清理 ApprovalRecord（FK -> approval_requests.id）
        from app.models.approval import ApprovalAssignee, ApprovalNotification, ApprovalRecord
        await db.execute(
            delete(ApprovalRecord).where(ApprovalRecord.request_id.in_(req_ids))
        )
        # 3b) 清理 ApprovalAssignee（FK -> approval_requests.id）
        await db.execute(
            delete(ApprovalAssignee).where(ApprovalAssignee.request_id.in_(req_ids))
        )
        # 3c) 清理 ApprovalNotification（FK -> approval_requests.id）
        await db.execute(
            delete(ApprovalNotification).where(ApprovalNotification.request_id.in_(req_ids))
        )
        # 3d) 删除 ApprovalRequest 自身
        await db.execute(delete(ApprovalRequest).where(ApprovalRequest.knowledge_id == item_id_uuid))

    # 4) 删除知识条目（KnowledgeVersion 有 cascade，SQLAlchemy 自动处理）
    await db.delete(item)

    # 5) 异步清理 Neo4j 知识图谱节点（失败不阻塞删除）
    try:
        from app.workers.graph_builder import delete_graph_task
        delete_graph_task.delay(item_id_str)
    except Exception as e:
        logger.warning(f"触发图谱节点删除失败（不阻塞）: {e}")
    return ApiResponse(message="知识条目已删除")


# ==================== 文件下载 (Part A) ====================

# Part A: file_type -> media_type 映射
_MEDIA_TYPE_BY_FILE_TYPE = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "txt": "text/plain",
    "csv": "text/csv",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "ppt": "application/vnd.ms-powerpoint",
}


async def _get_user_from_header_or_token(
    authorization: str | None = Header(None),
    token: str | None = Query(None),
    x_tenant: str | None = Header(None, alias="X-Tenant-Id"),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Part A Task 2.2: 文件下载鉴权双模式
    - 优先 Authorization: Bearer xxx header -> get_current_user
    - header 空时退而求其次用 ?token=xxx 短期文件访问 token -> 查 User 构造 current_user dict
    """
    # 1) 优先 Bearer header
    if authorization and authorization.lower().startswith("bearer "):
        bearer_token = authorization.split(" ", 1)[1].strip()
        # 显式透传 X-Tenant-Id，避免 get_current_user 的 Header 默认对象进入 uuid.UUID 引发 500
        return await get_current_user(bearer_token, x_tenant)

    # 2) 退而求其次：?token= 短期文件访问 token
    if token:
        user_id = verify_file_access_token(token)  # 失败抛 401 "文件访问 token 已过期"
        try:
            user_uuid = uuid.UUID(user_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=401, detail="文件访问 token 已过期")
        result = await db.execute(select(User).where(User.id == user_uuid))
        user = result.scalar_one_or_none()
        if not user or user.status != "active":
            raise HTTPException(status_code=401, detail="文件访问 token 已过期")
        return {
            "user_id": str(user.id),
            "tenant_id": str(user.tenant_id) if user.tenant_id else None,
            "role": user.role,
        }

    # 3) 都没有 -> 401
    raise HTTPException(status_code=401, detail="未提供认证信息")


@router.get("/items/{item_id}/file")
async def download_item_file(
    item_id: uuid.UUID,
    current_user: dict = Depends(_get_user_from_header_or_token),
    db: AsyncSession = Depends(get_db),
):
    """Part A Task 2: 下载知识条目原文件
    - 鉴权双模式：Bearer header 优先，否则 ?token= 短期文件访问 token
    - 租户校验复用 _get_item_with_tenant_check（不存在/跨租户统一 404 不泄露）
    - 模块 A：机密/绝密文档需通过 _check_document_access_permission 校验
    - 返回 FileResponse，media_type 按 file_type 推断
    """
    # 复用 _get_item_with_tenant_check 完成加载 + 租户校验
    item = await _get_item_with_tenant_check(item_id, current_user, db)

    # 审批人预览权限豁免：如果当前用户是该条目的审批人，跳过密级权限校验
    from app.models.approval import ApprovalRequest
    is_approver = await db.execute(
        select(func.count()).select_from(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == item_id,
            ApprovalRequest.status == "pending",
            or_(
                ApprovalRequest.current_assignee_id == uuid.UUID(current_user["user_id"]),
                ApprovalRequest.submitter_id == uuid.UUID(current_user["user_id"]),
            ),
        )
    )
    if (is_approver.scalar() or 0) > 0:
        # 审批人/提交人预览，跳过密级校验
        pass
    else:
        # 正常密级校验
        kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
        kb = kb_result.scalar_one_or_none()
        if kb:
            await _check_document_access_permission(db, item, kb, current_user, "download")

    # 文件路径为空：无原文件
    if not item.file_path:
        raise HTTPException(status_code=404, detail="该条目无原文件")

    # 文件磁盘丢失
    if not os.path.isfile(item.file_path):
        raise HTTPException(status_code=404, detail="文件不存在或已被删除")

    media_type = _MEDIA_TYPE_BY_FILE_TYPE.get((item.file_type or "").lower(), "application/octet-stream")
    return FileResponse(
        item.file_path,
        media_type=media_type,
        filename=item.title,
        content_disposition_type="inline",
    )


# ==================== 知识版本管理 (Task 13 / Task 14) ====================

async def _get_item_with_tenant_check(item_id: uuid.UUID, current_user: dict, db: AsyncSession) -> KnowledgeItem:
    """加载知识条目并完成租户校验，供版本相关接口复用"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    return item


@router.get("/items/{item_id}/versions", response_model=ApiResponse)
async def list_item_versions(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Task 13.4: 列出知识条目的版本历史（按 version 降序，当前版本在前）"""
    item = await _get_item_with_tenant_check(item_id, current_user, db)

    result = await db.execute(
        select(KnowledgeVersion, User.display_name, User.employee_no)
        .outerjoin(User, KnowledgeVersion.changed_by == User.id)
        .where(KnowledgeVersion.item_id == item_id)
        .order_by(KnowledgeVersion.version.desc())
    )
    rows = result.all()
    items = []
    for version, display_name, employee_no in rows:
        d = KnowledgeVersionResponse.model_validate(version).model_dump(mode="json")
        d["changed_by_name"] = display_name
        d["changed_by_employee_no"] = employee_no
        items.append(d)

    # 在列表最前面补充当前版本（未写入历史快照的当前内容），便于前端展示
    # Query current user info for the snapshot
    current_user_result = await db.execute(
        select(User.display_name, User.employee_no).where(User.id == uuid.UUID(current_user["user_id"]))
    )
    current_user_info = current_user_result.first()
    current_user_name = current_user_info[0] if current_user_info else None
    current_user_emp = current_user_info[1] if current_user_info else None
    current_snapshot = {
        "id": None,
        "item_id": str(item.id),
        "version": item.version,
        "title": item.title,
        "content": item.content,
        "tags": list(item.tags) if item.tags else [],
        "changed_by": str(item.updated_by) if item.updated_by else (str(item.created_by) if item.created_by else None),
        "changed_by_name": current_user_name,
        "changed_by_employee_no": current_user_emp,
        "change_reason": "当前版本",
        "created_at": to_utc_iso(item.updated_at) or to_utc_iso(item.created_at),
    }
    return ApiResponse(data={"items": [current_snapshot] + items, "current_version": item.version})


@router.post("/items/{item_id}/rollback", response_model=ApiResponse)
async def rollback_item_version(
    item_id: uuid.UUID,
    version: int = Query(..., ge=1, description="要回滚到的目标版本号"),
    change_reason: str | None = Query(None, max_length=500),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Task 13.5: 回滚到指定历史版本

    - 先把当前内容存为新的 KnowledgeVersion（version=当前 item.version）
    - 再将 item 的 title/content/tags 恢复为目标版本的内容
    - item.version += 1
    """
    item = await _get_item_with_tenant_check(item_id, current_user, db)

    target_result = await db.execute(
        select(KnowledgeVersion).where(
            KnowledgeVersion.item_id == item_id,
            KnowledgeVersion.version == version,
        )
    )
    target = target_result.scalar_one_or_none()
    if not target:
        raise HTTPException(status_code=404, detail=f"版本 {version} 不存在")

    # 1) 把当前内容存为新的历史快照
    current_snapshot = KnowledgeVersion(
        item_id=item.id,
        version=item.version,
        title=item.title,
        content=item.content,
        tags=list(item.tags) if item.tags else [],
        changed_by=uuid.UUID(current_user["user_id"]),
        change_reason=change_reason or f"回滚到版本 {version} 前的快照",
    )
    db.add(current_snapshot)

    # 2) 恢复目标版本内容到 item
    item.title = target.title
    item.content = target.content
    item.tags = list(target.tags) if target.tags else []
    item.version += 1
    item.updated_by = uuid.UUID(current_user["user_id"])

    await db.flush()
    return ApiResponse(
        message=f"已回滚到版本 {version}",
        data={"id": str(item.id), "version": item.version, "rolled_back_from": version},
    )


@router.post("/items/{item_id}/vision-analyze", response_model=ApiResponse)
async def vision_analyze_item(
    item_id: uuid.UUID,
    file: UploadFile = File(...),
    doc_type: str = Form("drawing", description="drawing|flowchart|generic"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """v12 B-2：图纸/流程图视觉理解。

    上传图纸/流程图图片，调用本地化 VLM（Qwen-VL，OpenAI 兼容端点）提取关键参数/流程节点，
    返回结构化 JSON；VLM 未启用/失败时按 RAG_VLM_FALLBACK 降级并给出提示。全链路写审计。
    """
    await _get_item_with_tenant_check(item_id, current_user, db)

    content_bytes = await file.read()
    if not content_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空")

    from app.core.config import settings
    from app.rag.vision import extract_document_vision

    if not settings.RAG_ENABLE_VLM:
        return ApiResponse(
            message="VLM 未启用（RAG_ENABLE_VLM=false），未进行视觉理解",
            data={"enabled": False, "fallback": settings.RAG_VLM_FALLBACK, "result": {}},
        )

    result = await extract_document_vision(content_bytes, doc_type=doc_type)

    from app.models.analytics import AuditLog

    db.add(
        AuditLog(
            user_id=uuid.UUID(current_user["user_id"]),
            tenant_id=uuid.UUID(current_user["tenant_id"]) if current_user.get("tenant_id") else None,
            action="knowledge.vision_analyze",
            resource_type="knowledge_item",
            resource_id=item_id,
            detail={"doc_type": doc_type, "bytes": len(content_bytes), "result_keys": list(result.keys())},
        )
    )
    await db.commit()
    return ApiResponse(
        message="视觉理解完成" if result else "视觉理解无结果（可能 VLM 输出为空）",
        data={"enabled": True, "fallback": settings.RAG_VLM_FALLBACK, "result": result},
    )


@router.get("/items/{item_id}/diff", response_model=ApiResponse)
async def diff_item_versions(
    item_id: uuid.UUID,
    from_version: str = Query(..., description="起始版本号，可为整数或 'current'"),
    to_version: str = Query(..., description="目标版本号，可为整数或 'current'"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Task 14.1: 计算两个版本之间的内容差异

    返回 { from_version, to_version, from_content, to_content, diff: [行数组], html_diff: str }
    """
    item = await _get_item_with_tenant_check(item_id, current_user, db)

    async def _resolve(version_str: str):
        if version_str == "current":
            return item.version, item.title, item.content
        try:
            v_int = int(version_str)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"非法版本号: {version_str}")
        if v_int == item.version:
            return item.version, item.title, item.content
        v_result = await db.execute(
            select(KnowledgeVersion).where(
                KnowledgeVersion.item_id == item_id,
                KnowledgeVersion.version == v_int,
            )
        )
        v = v_result.scalar_one_or_none()
        if not v:
            raise HTTPException(status_code=404, detail=f"版本 {v_int} 不存在")
        return v.version, v.title, v.content

    from_v, _, from_content = await _resolve(from_version)
    to_v, _, to_content = await _resolve(to_version)

    from_lines = (from_content or "").splitlines()
    to_lines = (to_content or "").splitlines()

    diff_lines = list(difflib.unified_diff(
        from_lines,
        to_lines,
        fromfile=f"v{from_v}",
        tofile=f"v{to_v}",
        lineterm="",
    ))
    try:
        html_diff = difflib.HtmlDiff().make_table(from_lines, to_lines, f"v{from_v}", f"v{to_v}")
    except Exception:
        html_diff = ""

    return ApiResponse(data={
        "from_version": from_v,
        "to_version": to_v,
        "from_content": from_content,
        "to_content": to_content,
        "diff": diff_lines,
        "html_diff": html_diff,
    })


# ==================== 文档上传 ====================

async def _dispatch_governance_or_legacy(
    db: AsyncSession,
    item_id: uuid.UUID,
    file_path: str,
    ext: str,
    classification: str | None = None,
    effective_at=None,
    expire_at=None,
    actor_id: str | None = None,
) -> dict:
    """上传/建库链路派发（P1-13 数据治理中台）

    - GOVERNANCE_ENABLE=true（默认）：run_pipeline → publish（版本/效期/密级/向量/图谱/审批联动）
    - GOVERNANCE_ENABLE=false：回退旧路径 parse_document_task → embed_chunks_task（可回滚）

    Returns: {"mode": "governance"|"legacy", "run_id": str|None, "task_id": str|None}
    """
    from app.core.config import settings
    if settings.GOVERNANCE_ENABLE:
        from app.services.governance import dispatch_pipeline_publish
        run_id = await dispatch_pipeline_publish(
            db, item_id, source_type="document",
            config={"rules_source": "db"},
            classification=classification,
            effective_at=effective_at,
            expire_at=expire_at,
            actor_id=actor_id,
        )
        return {"mode": "governance", "run_id": run_id, "task_id": run_id}
    # deprecated 旧路径（Task 9 Step2 起标注 deprecated，仅 GOVERNANCE_ENABLE=false 回滚使用）
    from app.workers.document_parser import parse_document_task
    task = parse_document_task.delay(str(item_id), file_path, ext)
    return {"mode": "legacy", "run_id": None, "task_id": task.id}


def _build_upload_path(kb_id: uuid.UUID, item_id: uuid.UUID, ext: str) -> str:
    """构造分片上传路径：data/uploads/{kb_id}/{yyyymm}/{item_id}.{ext}

    分片目的：避免单层目录 1000+ 文件导致 dirent 查找变慢。
    """
    yyyymm = datetime.utcnow().strftime("%Y%m")
    upload_dir = f"data/uploads/{kb_id}/{yyyymm}"
    os.makedirs(upload_dir, exist_ok=True)
    return f"{upload_dir}/{item_id}.{ext}"


@router.post("/bases/{kb_id}/upload", response_model=ApiResponse)
async def upload_document(
    kb_id: uuid.UUID,
    file: UploadFile = File(...),
    classification: str | None = Form(None, description="密级 public/internal/confidential/secret；为空时取 KB.default_classification"),
    effective_at: str | None = Form(None, description="P0-02 生效时间（ISO 8601，UTC），可选"),
    expire_at: str | None = Form(None, description="P0-02 失效时间（ISO 8601，UTC），可选"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """上传文档到知识库（异步处理）

    改为异步：保存文件 -> 创建 KnowledgeItem(status=pending) -> 触发 Celery 任务链
    parse_document_task -> embed_chunks_task，立即返回 task_id。
    """
    # 验证知识库存在
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)

    # 模块 A：KB 权限隔离 — 仅 KB 成员（kb_admin/kb_editor）可上传
    member = await _check_kb_member(db, kb_id, current_user)
    if member is None:
        raise HTTPException(status_code=403, detail="您不是该知识库的成员，无法上传文档")
    if member.role not in ("kb_admin", "kb_editor"):
        raise HTTPException(status_code=403, detail="需要知识库编辑者或管理员权限才能上传文档")

    # 模块 A：归一化 classification
    _classification = classification or kb.default_classification or "internal"
    if _classification not in ("public", "internal", "confidential", "secret"):
        raise HTTPException(status_code=400, detail="无效的密级取值")

    # 验证文件扩展名
    from app.core.config import settings
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in settings.ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {ext}")

    # 读取文件内容 + 大小校验（生效上限按 租户/全局/默认 三级回落）
    from app.services.system_config_service import get_upload_limit_bytes
    upload_limit = await get_upload_limit_bytes(kb.tenant_id)
    content_bytes = await file.read()
    if len(content_bytes) > upload_limit:
        raise HTTPException(status_code=400, detail=f"文件大小超过限制({upload_limit // (1024 * 1024)}MB)")

    # [P3] 文档去重：检查内容哈希是否已存在
    content_hash = hashlib.sha256(content_bytes).hexdigest()
    dup_result = await db.execute(
        select(KnowledgeItem).where(
            KnowledgeItem.kb_id == kb_id,
            KnowledgeItem.content_hash == content_hash,
            KnowledgeItem.status == "completed",
        )
    )
    dup_item = dup_result.scalar_one_or_none()
    if dup_item:
        return ApiResponse(
            message=f"文档内容已存在（标题: {dup_item.title}），已跳过重复上传",
            data={
                "knowledge_item_id": str(dup_item.id),
                "skipped": True,
                "existing_title": dup_item.title,
            }
        )

    # 检测同名条目：若存在则覆盖+创建新版本快照，否则创建新条目
    existing_result = await db.execute(
        select(KnowledgeItem).where(
            KnowledgeItem.kb_id == kb_id,
            KnowledgeItem.title == file.filename,
        )
    )
    existing_item = existing_result.scalar_one_or_none()

    # B3: 上传目录分片 data/uploads/{kb_id}/{yyyymm}/，避免单层平铺大目录
    # _build_upload_path 内部处理 os.makedirs

    if existing_item:
        # 同名覆盖：先把当前内容存为历史版本快照
        old_version = KnowledgeVersion(
            item_id=existing_item.id,
            version=existing_item.version,
            title=existing_item.title,
            content=existing_item.content,
            tags=list(existing_item.tags) if existing_item.tags else [],
            changed_by=uuid.UUID(current_user["user_id"]),
            change_reason=f"同名文件重新上传覆盖（v{existing_item.version} -> v{existing_item.version + 1}）",
        )
        db.add(old_version)

        # 覆盖文件落盘（沿用原 item_id 保持路径稳定）
        file_path = _build_upload_path(kb_id, existing_item.id, ext)
        async with aiofiles.open(file_path, "wb") as f:
            await f.write(content_bytes)

        # 更新条目字段
        existing_item.content = None  # 重置内容，等待异步解析
        existing_item.file_type = ext
        existing_item.file_path = file_path
        existing_item.file_size = len(content_bytes)
        existing_item.version += 1
        existing_item.status = transition_status(existing_item.status, "pending")
        existing_item.classification = _classification
        existing_item.updated_by = uuid.UUID(current_user["user_id"])
        existing_item.updated_at = datetime.utcnow()
        # P0-02: 同名覆盖（新版本）继承原效期；上传显式指定时以新值覆盖
        if effective_at is not None:
            existing_item.effective_at = _normalize_utc_naive(effective_at)
        if expire_at is not None:
            existing_item.expire_at = _normalize_utc_naive(expire_at)
        await db.flush()

        # 重置已有 pending 审批请求的 current_step；无则创建新的
        existing_req_result = await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.knowledge_id == existing_item.id,
                ApprovalRequest.status == "pending",
                ApprovalRequest.request_type == "knowledge_item",
            ).order_by(ApprovalRequest.created_at.desc()).limit(1)
        )
        existing_req = existing_req_result.scalar_one_or_none()
        # 模块 A：机密/绝密文档 stricter 审批：标记需要安全审查
        _security_flag = _classification in ("confidential", "secret")
        if existing_req:
            existing_req.current_step = 1
            existing_req.submitter_id = uuid.UUID(current_user["user_id"])
            existing_req.updated_at = datetime.utcnow()
            if _security_flag:
                _acr = dict(existing_req.auto_check_result or {})
                _acr["requires_security_review"] = True
                _acr["classification"] = _classification
                existing_req.auto_check_result = _acr
        else:
            wf_result = await db.execute(select(ApprovalWorkflow).limit(1))
            workflow = wf_result.scalar_one_or_none()
            if workflow:
                _auto_check = {"passed": True, "issues": []}
                if _security_flag:
                    _auto_check["requires_security_review"] = True
                    _auto_check["classification"] = _classification
                db.add(ApprovalRequest(
                    workflow_id=workflow.id,
                    knowledge_id=existing_item.id,
                    submitter_id=uuid.UUID(current_user["user_id"]),
                    status="pending",
                    current_step=1,
                    request_type="knowledge_item",
                    auto_check_result=_auto_check,
                ))

        await db.flush()
        item_id = existing_item.id
        # 不增加 kb.doc_count（条目未新增）

        # 触发异步加工链路（P1-13 治理中台：run_pipeline → publish；GOVERNANCE_ENABLE=false 回退旧路径）
        _dispatch = await _dispatch_governance_or_legacy(
            db, item_id, file_path, ext,
            classification=_classification,
            effective_at=effective_at,
            expire_at=expire_at,
            actor_id=str(current_user["user_id"]),
        )

        return ApiResponse(
            message=f"检测到同名文件，已覆盖并创建新版本 v{existing_item.version}，正在异步加工",
            data={
                "knowledge_item_id": str(item_id),
                "task_id": _dispatch.get("task_id"),
                "run_id": _dispatch.get("run_id"),
                "mode": _dispatch.get("mode"),
                "status": "pending",
                "is_overwrite": True,
                "new_version": existing_item.version,
            }
        )

    # 无同名条目：创建新条目
    item_id = uuid.uuid4()
    file_path = _build_upload_path(kb_id, item_id, ext)
    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content_bytes)

    # 创建知识条目（status='pending' 等待异步解析）
    # 标题去除文件后缀，仅保留文件名（避免展示层出现 "xxx.pdf"）
    _filename_no_ext = os.path.splitext(file.filename)[0] if file.filename else file.filename
    item = KnowledgeItem(
        id=item_id,
        kb_id=kb_id,
        title=_filename_no_ext,
        content=None,
        content_type="document",
        file_type=ext,
        file_path=file_path,
        file_size=len(content_bytes),
        classification=_classification,
        # P0-02: 上传时支持设置生效/失效时间（UTC）
        effective_at=_normalize_utc_naive(effective_at),
        expire_at=_normalize_utc_naive(expire_at),
        created_by=uuid.UUID(current_user["user_id"]),
        status="pending",
    )
    db.add(item)
    await db.flush()

    # 自动创建审批请求（保持与原同步逻辑一致）
    # 模块 A：机密/绝密文档 stricter 审批：标记 requires_security_review
    _security_flag = _classification in ("confidential", "secret")
    wf_result = await db.execute(select(ApprovalWorkflow).limit(1))
    workflow = wf_result.scalar_one_or_none()
    if workflow:
        _auto_check = {"passed": True, "issues": []}
        if _security_flag:
            _auto_check["requires_security_review"] = True
            _auto_check["classification"] = _classification
        approval_req = ApprovalRequest(
            workflow_id=workflow.id,
            knowledge_id=item.id,
            submitter_id=uuid.UUID(current_user["user_id"]),
            status="pending",
            current_step=1,
            request_type="knowledge_item",
            auto_check_result=_auto_check,
        )
        db.add(approval_req)

    # B2: 原子 UPDATE 避免 lost update（并发上传丢更新）
    await db.execute(
        update(KnowledgeBase)
        .where(KnowledgeBase.id == kb_id)
        .values(doc_count=func.coalesce(KnowledgeBase.doc_count, 0) + 1)
    )
    await db.flush()

    # 触发异步加工链路（P1-13 治理中台：run_pipeline → publish；GOVERNANCE_ENABLE=false 回退旧路径）
    _dispatch = await _dispatch_governance_or_legacy(
        db, item.id, file_path, ext,
        classification=_classification,
        effective_at=effective_at,
        expire_at=expire_at,
        actor_id=str(current_user["user_id"]),
    )

    # [P3] 清除负缓存：新上传的文档可能包含之前"未找到"的查询答案
    await invalidate_negative_cache_for_tenant(kb_id, db)

    return ApiResponse(
        message="文档已上传，正在异步加工",
        data={
            "knowledge_item_id": str(item.id),
            "task_id": _dispatch.get("task_id"),
            "run_id": _dispatch.get("run_id"),
            "mode": _dispatch.get("mode"),
            "status": "pending",
        }
    )


@router.post("/items/{item_id}/reupload", response_model=ApiResponse)
async def reupload_document(
    item_id: uuid.UUID,
    file: UploadFile = File(...),
    classification: str | None = Form(None, description="密级，为空时保持原有密级"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重新上传文档（用于审批被驳回后替换原文件）

    大厂对齐方案：
    - 保留原有知识条目 ID，创建新版本快照保存旧内容
    - 更新文件路径（复用 item_id，覆盖原文件）
    - 自动重置状态为 pending_review 并创建新审批请求
    - 复用同名覆盖逻辑：保存旧版本 → 覆盖文件 → 异步重新解析 → 创建审批
    """
    # 验证知识条目存在
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")

    # S-5: 租户归属校验
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 权限校验：需要知识库编辑者或管理员权限
    member = await _check_kb_member(db, item.kb_id, current_user)
    if member is None or member.role not in ("kb_admin", "kb_editor"):
        raise HTTPException(status_code=403, detail="需要知识库编辑者或管理员权限才能重新上传")

    # 验证文件扩展名
    from app.core.config import settings
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in settings.ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {ext}")

    # 读取文件内容 + 大小校验（生效上限按 租户/全局/默认 三级回落）
    from app.services.system_config_service import get_upload_limit_bytes
    upload_limit = await get_upload_limit_bytes(kb.tenant_id)
    content_bytes = await file.read()
    if len(content_bytes) > upload_limit:
        raise HTTPException(status_code=400, detail=f"文件大小超过限制({upload_limit // (1024 * 1024)}MB)")

    # 第一步：保存当前版本为历史版本快照
    old_version = KnowledgeVersion(
        item_id=item.id,
        version=item.version,
        title=item.title,
        content=item.content,
        tags=list(item.tags) if item.tags else [],
        changed_by=uuid.UUID(current_user["user_id"]),
        change_reason=f"审批驳回后重新上传文档（v{item.version} → v{item.version + 1}）",
    )
    db.add(old_version)

    # 第二步：覆盖文件落盘（沿用 item_id 保持路径稳定）
    file_path = _build_upload_path(item.kb_id, item.id, ext)
    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content_bytes)

    # 第三步：归一化 classification（保持原有密级或使用新指定）
    _classification = classification or item.classification or kb.default_classification or "internal"
    if _classification not in ("public", "internal", "confidential", "secret"):
        raise HTTPException(status_code=400, detail="无效的密级取值")

    # 第四步：计算内容哈希并更新知识条目字段
    content_hash = hashlib.sha256(content_bytes).hexdigest()
    item.content = None  # 重置内容，等待异步解析
    item.file_type = ext
    item.file_path = file_path
    item.file_size = len(content_bytes)
    item.content_hash = content_hash
    item.vector_hash = None  # 需要重新向量化
    item.version += 1
    item.status = "pending_review"  # 重新进入审批流程
    item.classification = _classification
    item.updated_by = uuid.UUID(current_user["user_id"])
    item.updated_at = datetime.utcnow()
    await db.flush()

    # 第五步：创建新的审批请求（大厂实践：每次重新提交都是新的审批工单，便于追溯）
    # 模块 A：机密/绝密文档 stricter 审批：标记 requires_security_review
    _security_flag = _classification in ("confidential", "secret")
    wf_result = await db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1))
    workflow = wf_result.scalar_one_or_none()
    if workflow:
        _auto_check = {"passed": True, "issues": []}
        if _security_flag:
            _auto_check["requires_security_review"] = True
            _auto_check["classification"] = _classification
        approval_req = ApprovalRequest(
            workflow_id=workflow.id,
            knowledge_id=item.id,
            submitter_id=uuid.UUID(current_user["user_id"]),
            status="pending",
            current_step=0,
            request_type="knowledge_item",
            auto_check_result=_auto_check,
        )
        db.add(approval_req)

    # 触发异步加工链路（P1-13 治理中台：run_pipeline → publish；GOVERNANCE_ENABLE=false 回退旧路径）
    _dispatch = await _dispatch_governance_or_legacy(
        db, item.id, file_path, ext,
        classification=_classification,
        actor_id=str(current_user["user_id"]),
    )

    # [P3] 清除负缓存：新上传的文档可能包含之前"未找到"的查询答案
    await invalidate_negative_cache_for_tenant(item.kb_id, db)

    return ApiResponse(
        message=f"文档已重新上传，创建新版本 v{item.version}，正在异步加工并重新进入审批流程",
        data={
            "knowledge_item_id": str(item.id),
            "new_version": item.version,
            "task_id": _dispatch.get("task_id"),
            "run_id": _dispatch.get("run_id"),
            "mode": _dispatch.get("mode"),
            "status": "pending_review",
        }
    )


@router.post("/bases/{kb_id}/upload-batch", response_model=ApiResponse)
async def upload_documents_batch(
    kb_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    classification: str | None = Form(None, description="密级 public/internal/confidential/secret；为空时取 KB.default_classification"),
    auto_approve: bool = Form(False, description="批量上传跳过自动建审批，用户可后续统一提交审批"),
    effective_at: str | None = Form(None, description="P0-02 生效时间（ISO 8601，UTC），可选，作用于本批次全部文件"),
    expire_at: str | None = Form(None, description="P0-02 失效时间（ISO 8601，UTC），可选，作用于本批次全部文件"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量上传文档到知识库（B1：优化 1000 文档场景）

    - 单请求最多 50 个文件，避免单请求过大
    - 单事务批量 INSERT KnowledgeItem，减少 DB 往返
    - 批量触发 parse_document_task.delay()
    - auto_approve=True 时跳过自动建 ApprovalRequest（默认跳过，减少 INSERT 开销）
    """
    from app.core.config import settings

    # 限制单次最多 50 个文件
    if len(files) > 50:
        raise HTTPException(status_code=400, detail="单次批量上传最多 50 个文件")
    if not files:
        raise HTTPException(status_code=400, detail="未提供文件")

    # 验证知识库存在
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # KB 权限校验
    member = await _check_kb_member(db, kb_id, current_user)
    if member is None:
        raise HTTPException(status_code=403, detail="您不是该知识库的成员，无法上传文档")
    if member.role not in ("kb_admin", "kb_editor"):
        raise HTTPException(status_code=403, detail="需要知识库编辑者或管理员权限才能上传文档")

    # 归一化 classification
    _classification = classification or kb.default_classification or "internal"
    if _classification not in ("public", "internal", "confidential", "secret"):
        raise HTTPException(status_code=400, detail="无效的密级取值")

    # 批量预查 ApprovalWorkflow（auto_approve=False 时才需要）
    workflow = None
    if not auto_approve:
        wf_result = await db.execute(select(ApprovalWorkflow).limit(1))
        workflow = wf_result.scalar_one_or_none()

    # 批量预查同名条目（按 title 列表 IN 查询）
    filenames = [f.filename for f in files if f.filename]
    existing_items_map = {}
    if filenames:
        existing_result = await db.execute(
            select(KnowledgeItem).where(
                KnowledgeItem.kb_id == kb_id,
                KnowledgeItem.title.in_(filenames),
            )
        )
        for it in existing_result.scalars():
            existing_items_map[it.title] = it

    results = []
    new_items_count = 0
    _security_flag = _classification in ("confidential", "secret")

    # 生效上传上限（租户/全局/默认 三级回落），循环内复用
    from app.services.system_config_service import get_upload_limit_bytes
    batch_upload_limit = await get_upload_limit_bytes(kb.tenant_id)

    # 批量上传分组：同一批次的所有 ApprovalRequest 共享同一 batch_group
    batch_group_id = uuid.uuid4() if not auto_approve else None

    for file in files:
        # 校验扩展名
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext not in settings.ALLOWED_EXTENSIONS:
            results.append({
                "filename": file.filename,
                "status": "error",
                "error": f"不支持的文件类型: {ext}",
            })
            continue

        # 读取文件 + 大小校验
        try:
            content_bytes = await file.read()
        except Exception as e:
            results.append({
                "filename": file.filename,
                "status": "error",
                "error": f"读取文件失败: {e}",
            })
            continue
        if len(content_bytes) > batch_upload_limit:
            results.append({
                "filename": file.filename,
                "status": "error",
                "error": f"文件大小超过限制({batch_upload_limit // (1024 * 1024)}MB)",
            })
            continue

        existing_item = existing_items_map.get(file.filename)

        if existing_item:
            # 同名覆盖：存历史版本快照
            old_version = KnowledgeVersion(
                item_id=existing_item.id,
                version=existing_item.version,
                title=existing_item.title,
                content=existing_item.content,
                tags=list(existing_item.tags) if existing_item.tags else [],
                changed_by=uuid.UUID(current_user["user_id"]),
                change_reason=f"批量上传覆盖（v{existing_item.version} -> v{existing_item.version + 1}）",
            )
            db.add(old_version)

            file_path = _build_upload_path(kb_id, existing_item.id, ext)
            async with aiofiles.open(file_path, "wb") as f:
                await f.write(content_bytes)

            existing_item.content = None
            existing_item.file_type = ext
            existing_item.file_path = file_path
            existing_item.file_size = len(content_bytes)
            existing_item.version += 1
            existing_item.status = transition_status(existing_item.status, "pending")
            existing_item.classification = _classification
            existing_item.updated_by = uuid.UUID(current_user["user_id"])
            existing_item.updated_at = datetime.utcnow()
            # P0-02: 同名覆盖（新版本）继承原效期；本批次显式指定时以新值覆盖
            if effective_at is not None:
                existing_item.effective_at = _normalize_utc_naive(effective_at)
            if expire_at is not None:
                existing_item.expire_at = _normalize_utc_naive(expire_at)

            # 覆盖已存在条目时同样进入审批流，并与本批次共享 batch_group
            if not auto_approve and workflow:
                _auto_check = {"passed": True, "issues": []}
                if _security_flag:
                    _auto_check["requires_security_review"] = True
                    _auto_check["classification"] = _classification
                db.add(ApprovalRequest(
                    workflow_id=workflow.id,
                    knowledge_id=existing_item.id,
                    submitter_id=uuid.UUID(current_user["user_id"]),
                    status="pending",
                    current_step=1,
                    request_type="knowledge_item",
                    auto_check_result=_auto_check,
                    batch_group=batch_group_id,
                ))

            item_id = existing_item.id
            results.append({
                "filename": file.filename,
                "knowledge_item_id": str(item_id),
                "status": "pending",
                "is_overwrite": True,
                "new_version": existing_item.version,
            })
        else:
            # 新建条目
            item_id = uuid.uuid4()
            file_path = _build_upload_path(kb_id, item_id, ext)
            async with aiofiles.open(file_path, "wb") as f:
                await f.write(content_bytes)

            _filename_no_ext = os.path.splitext(file.filename)[0] if file.filename else file.filename
            item = KnowledgeItem(
                id=item_id,
                kb_id=kb_id,
                title=_filename_no_ext,
                content=None,
                content_type="document",
                file_type=ext,
                file_path=file_path,
                file_size=len(content_bytes),
                classification=_classification,
                # P0-02: 批量上传同样支持设置生效/失效时间（UTC）
                effective_at=_normalize_utc_naive(effective_at),
                expire_at=_normalize_utc_naive(expire_at),
                created_by=uuid.UUID(current_user["user_id"]),
                status="pending",
            )
            db.add(item)
            # 立即 flush 使 KnowledgeItem 入库，确保后续 ApprovalRequest 的
            # knowledge_id 外键引用有效（无 relationship 时 SQLAlchemy 无法自动排序）
            await db.flush()
            new_items_count += 1

            # 自动建审批请求（仅 auto_approve=False 时）
            if not auto_approve and workflow:
                _auto_check = {"passed": True, "issues": []}
                if _security_flag:
                    _auto_check["requires_security_review"] = True
                    _auto_check["classification"] = _classification
                db.add(ApprovalRequest(
                    workflow_id=workflow.id,
                    knowledge_id=item.id,
                    submitter_id=uuid.UUID(current_user["user_id"]),
                    status="pending",
                    current_step=1,
                    request_type="knowledge_item",
                    auto_check_result=_auto_check,
                    batch_group=batch_group_id,
                ))

            results.append({
                "filename": file.filename,
                "knowledge_item_id": str(item_id),
                "status": "pending",
            })

        # 批量触发加工链路（P1-13 治理中台：run_pipeline → publish；GOVERNANCE_ENABLE=false 回退旧路径）
        try:
            _dispatch = await _dispatch_governance_or_legacy(
                db, item_id, file_path, ext,
                classification=_classification,
                effective_at=effective_at,
                expire_at=expire_at,
                actor_id=str(current_user["user_id"]),
            )
            # 回填最后一个 result 的 task_id / run_id
            results[-1]["task_id"] = _dispatch.get("task_id")
            results[-1]["run_id"] = _dispatch.get("run_id")
            results[-1]["mode"] = _dispatch.get("mode")
        except Exception as e:
            results[-1]["task_id"] = None
            results[-1]["run_id"] = None
            results[-1]["task_error"] = str(e)

    # 显式 flush：确保所有 KnowledgeItem 先写入数据库，避免 autoflush 触发时
    # ApprovalRequest 因 knowledge_id 外键未就绪而报错
    await db.flush()

    # B2: 原子 UPDATE doc_count（仅新增条目数）
    if new_items_count > 0:
        await db.execute(
            update(KnowledgeBase)
            .where(KnowledgeBase.id == kb_id)
            .values(doc_count=func.coalesce(KnowledgeBase.doc_count, 0) + new_items_count)
        )

    await db.commit()

    # [P3] 清除负缓存：批量上传的新文档可能包含之前"未找到"的查询答案
    await invalidate_negative_cache_for_tenant(kb_id, db)

    success_count = sum(1 for r in results if r.get("status") == "pending")
    error_count = len(results) - success_count

    return ApiResponse(
        message=f"批量上传完成：{success_count} 个成功，{error_count} 个失败",
        data={
            "items": results,
            "total": len(results),
            "success_count": success_count,
            "error_count": error_count,
            "new_items_count": new_items_count,
        }
    )


@router.get("/upload-status/{task_id}", response_model=ApiResponse)
async def get_upload_status(
    task_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询文档异步处理任务状态（PENDING/STARTED/SUCCESS/FAILURE）

    P1-13 治理中台：GOVERNANCE_ENABLE=true 时上传返回的 task_id 实为 PipelineRun.run_id，
    直接查库映射状态（success→SUCCESS / failed→FAILURE / 进行中→PENDING）。
    legacy 模式回退为 Celery AsyncResult 查询。
    """
    # 治理模式：按 run_id 查 PipelineRun
    try:
        from sqlalchemy import select

        from app.models.pipeline import PipelineRun

        run = (
            await db.execute(select(PipelineRun).where(PipelineRun.run_id == task_id))
        ).scalars().first()
        if run is not None:
            if run.status == "success":
                return ApiResponse(
                    data={"task_id": task_id, "status": "SUCCESS",
                          "result": {"run_id": task_id, "step": run.current_step},
                          "error": None}
                )
            if run.status == "failed":
                return ApiResponse(
                    data={"task_id": task_id, "status": "FAILURE",
                          "result": None, "error": run.error}
                )
            return ApiResponse(
                data={"task_id": task_id, "status": "PENDING",
                      "result": {"run_id": task_id, "step": run.current_step},
                      "error": None}
            )
    except Exception as e:
        logger.warning(f"[upload-status] PipelineRun 查询失败，回退 Celery: {e}")
    # legacy 模式：Celery 任务
    from celery.result import AsyncResult

    from app.workers.celery_app import celery_app
    result = AsyncResult(task_id, app=celery_app)
    return ApiResponse(
        data={
            "task_id": task_id,
            "status": result.status,
            "result": result.result if result.successful() else None,
            "error": str(result.result) if result.failed() else None,
        }
    )


# ==================== 问答对 ====================

@router.get("/qa-pairs", response_model=ApiResponse)
async def list_qa_pairs(
    knowledge_id: uuid.UUID | None = None,
    kb_id: uuid.UUID | None = None,
    status: str | None = Query(None, description="按状态筛选: pending_review/approved/rejected/pending_deletion"),
    qa_type: str | None = Query(None, description="按类型筛选: auto/manual/factual/reasoning/procedural"),
    min_quality_score: float | None = Query(None, ge=0, le=1, description="最低质量分（低置信工作台用）"),
    max_quality_score: float | None = Query(None, ge=0, le=1, description="最高质量分（低置信工作台用）"),
    sort: str | None = Query(None, description="排序: created_desc/quality_score_asc/quality_score_desc/ask_count_desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取问答对列表"""
    logger.info(
        f"[QA列表] 收到请求: knowledge_id={knowledge_id}, kb_id={kb_id}, "
        f"status={status}, qa_type={qa_type}, min_quality_score={min_quality_score}, "
        f"max_quality_score={max_quality_score}, sort={sort}, page={page}, page_size={page_size}, "
        f"user={current_user.get('user_id')}, role={current_user.get('role')}"
    )
    query = select(QAPair).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    count_base = select(func.count()).select_from(QAPair).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    if knowledge_id:
        query = query.where(QAPair.knowledge_id == knowledge_id)
        count_base = count_base.where(QAPair.knowledge_id == knowledge_id)
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)
        count_base = count_base.where(KnowledgeItem.kb_id == kb_id)
    if status:
        query = query.where(QAPair.status == status)
        count_base = count_base.where(QAPair.status == status)
    if qa_type:
        query = query.where(QAPair.qa_type == qa_type)
        count_base = count_base.where(QAPair.qa_type == qa_type)
    if min_quality_score is not None:
        query = query.where(QAPair.quality_score >= min_quality_score)
        count_base = count_base.where(QAPair.quality_score >= min_quality_score)
    if max_quality_score is not None:
        query = query.where(QAPair.quality_score <= max_quality_score)
        count_base = count_base.where(QAPair.quality_score <= max_quality_score)

    # S-5: 非超管仅查看本租户问答对
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_base = count_base.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_base = count_base.where(False)

    total = (await db.execute(count_base)).scalar()
    order = QAPair.created_at.desc()
    if sort == "quality_score_asc":
        order = QAPair.quality_score.asc()
    elif sort == "quality_score_desc":
        order = QAPair.quality_score.desc()
    elif sort == "ask_count_desc":
        order = QAPair.ask_count.desc()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(order))
    pairs = result.scalars().all()

    logger.info(
        f"[QA列表] 查询完成: total={total}, 返回条数={len(pairs)}, "
        f"page={page}, page_size={page_size}, sort={sort}, "
        f"状态分布={ {s: sum(1 for p in pairs if p.status == s) for s in set(p.status for p in pairs)} }"
    )

    return ApiResponse(data={
        "items": [QAPairResponse.model_validate(p).model_dump(mode="json") for p in pairs],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/items/{item_id}/qa-pairs/generate", response_model=ApiResponse)
async def generate_qa_pairs(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为知识条目生成问答对"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    if not item.content:
        raise HTTPException(status_code=400, detail="知识条目内容为空")

    # 防重复生成：检查该知识条目是否已有自动生成的问答对
    existing_count_result = await db.execute(
        select(func.count()).select_from(QAPair).where(
            QAPair.knowledge_id == item_id,
            QAPair.qa_type == 'auto',
        )
    )
    existing_count = existing_count_result.scalar()
    if existing_count > 0:
        raise HTTPException(
            status_code=409,
            detail=f"该知识条目已生成过 {existing_count} 个问答对，不可重复生成。如需重新生成，请先删除已有的自动生成问答对。"
        )

    # 获取切片
    chunks_result = await db.execute(
        select(DocumentChunk).where(DocumentChunk.knowledge_id == item_id).order_by(DocumentChunk.chunk_index)
    )
    chunks = chunks_result.scalars().all()

    # 使用QAGenerator生成高质量问答对
    from app.rag.qa_generator import qa_generator
    generated_count = 0
    generated_qas = []
    for chunk in chunks:
        metadata = {"title": item.title}
        pairs = await qa_generator.generate_qa_pairs(chunk.content, metadata)
        for pair in pairs:
            qa = QAPair(
                knowledge_id=item_id,
                question=pair["question"],
                answer=pair["answer"],
                qa_type='auto',
                quality_score=pair.get("quality_score", 0.7),
                source_chunk_id=chunk.id,
                status="pending_review",
            )
            db.add(qa)
            generated_qas.append(qa)
            generated_count += 1

    # Phase D: 智能生成的 QA 对也需提交审批流（与手动创建行为一致）
    if generated_count > 0:
        approval_req = await _get_or_create_qa_approval_request(item_id, current_user, db)
        for qa in generated_qas:
            qa.approval_request_id = approval_req.id
        await _update_qa_count(approval_req, db)

    await db.flush()
    return ApiResponse(message=f"已生成 {generated_count} 个问答对", data={"generated_count": generated_count})


@router.post("/qa-pairs", response_model=ApiResponse)
async def create_qa_pair(
    data: QAPairCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动创建问答对

    Phase D：自动创建/复用同知识条目下 pending 的 qa_pairs 类型审批请求，
    使新 QA 对立即出现在审批工作台。
    """
    # 验证知识条目存在
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == data.knowledge_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # Phase D: 获取或创建 qa_pairs 类型的 ApprovalRequest
    approval_req = await _get_or_create_qa_approval_request(
        data.knowledge_id, current_user, db
    )

    qa = QAPair(
        knowledge_id=data.knowledge_id,
        question=data.question,
        answer=data.answer,
        qa_type=data.qa_type or "manual",
        quality_score=0.8,
        status="pending_review",
        approval_request_id=approval_req.id,
    )
    db.add(qa)
    await db.flush()

    # 更新审批请求的 QA 数量
    await _update_qa_count(approval_req, db)

    return ApiResponse(
        message="问答对创建成功，已加入审批流",
        data={"id": str(qa.id), "approval_request_id": str(approval_req.id)},
    )


@router.post("/qa-pairs/batch", response_model=ApiResponse)
async def batch_import_qa_pairs(
    data: QAPairBatchImport,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量导入问答对

    Phase D：所有 QA 对合并到同一条 qa_pairs 类型审批请求。
    """
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == data.knowledge_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # Phase D: 获取或创建 qa_pairs 类型的 ApprovalRequest
    approval_req = await _get_or_create_qa_approval_request(
        data.knowledge_id, current_user, db
    )

    count = 0
    for pair in data.pairs:
        qa = QAPair(
            knowledge_id=data.knowledge_id,
            question=pair.question,
            answer=pair.answer,
            qa_type='manual',
            quality_score=0.8,
            status="pending_review",
            approval_request_id=approval_req.id,
        )
        db.add(qa)
        count += 1

    await db.flush()
    await _update_qa_count(approval_req, db)

    return ApiResponse(
        message=f"成功导入 {count} 个问答对，已合并到审批流",
        data={"imported_count": count, "approval_request_id": str(approval_req.id)},
    )


@router.get("/qa-pairs/import-template")
async def download_qa_import_template(
    current_user: dict = Depends(get_current_user),
):
    """下载问答对 Excel 导入模板"""
    logger.info(f"[QA模板下载] 用户={current_user.get('user_id')} 请求下载 Excel 导入模板")
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "问答对导入"

    # 表头
    headers = ["question", "answer", "qa_type"]
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1677FF", end_color="1677FF", fill_type="solid")
    header_align = Alignment(horizontal="center", vertical="center")
    for col_idx, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align

    # 示例数据
    examples = [
        ["设备的日常保养流程是什么？", "设备日常保养包括开机前检查、运行中监控和停机后清洁三个步骤...", "factual"],
        ["如何处理设备报警？", "首先查看报警代码，查阅故障手册，按规程进行排查和复位...", "procedural"],
    ]
    for row_idx, row_data in enumerate(examples, 2):
        for col_idx, value in enumerate(row_data, 1):
            ws.cell(row=row_idx, column=col_idx, value=value)

    # 列宽
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["B"].width = 60
    ws.column_dimensions["C"].width = 15

    # 说明 sheet
    ws2 = wb.create_sheet("填写说明")
    instructions = [
        ["字段", "说明", "是否必填"],
        ["question", "问题内容", "是"],
        ["answer", "答案内容", "是"],
        ["qa_type", "问答类型：factual(事实型)/reasoning(推理型)/procedural(流程型)/manual(手动)，留空默认 manual", "否"],
        ["", "", ""],
        ["注意事项", "", ""],
        ["1. 第一行为表头，请勿修改或删除", "", ""],
        ["2. 示例数据（第2-3行）可删除，请替换为实际数据", "", ""],
        ["3. 空行将被自动跳过", "", ""],
        ["4. question 和 answer 列不能为空", "", ""],
    ]
    for row_idx, row_data in enumerate(instructions, 1):
        for col_idx, value in enumerate(row_data, 1):
            ws2.cell(row=row_idx, column=col_idx, value=value)
    ws2.column_dimensions["A"].width = 80
    ws2.column_dimensions["B"].width = 40
    ws2.column_dimensions["C"].width = 12

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    file_bytes = buf.getvalue()

    logger.info(f"[QA模板下载] 生成成功: 文件大小={len(file_bytes)} bytes, 用户={current_user.get('user_id')}")

    return Response(
        content=file_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=qa_pairs_template.xlsx"},
    )


@router.post("/qa-pairs/batch-upload", response_model=ApiResponse)
async def batch_upload_qa_pairs(
    knowledge_id: str = Form(...),
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """通过 Excel 文件批量导入问答对

    支持的 Excel 格式：.xlsx
    表头：question, answer, qa_type（qa_type 可选，留空默认 manual）
    """
    # 校验文件扩展名
    filename = file.filename or ""
    logger.info(
        f"[QA Excel导入] 收到请求: filename='{filename}', knowledge_id={knowledge_id}, "
        f"user={current_user.get('user_id')}, role={current_user.get('role')}"
    )
    if not filename.lower().endswith(".xlsx"):
        logger.warning(f"[QA Excel导入] 文件格式错误: filename='{filename}', 仅支持 .xlsx")
        raise HTTPException(status_code=400, detail="仅支持 .xlsx 格式的 Excel 文件")

    # 校验文件大小（限制 10MB）
    content = await file.read()
    logger.info(f"[QA Excel导入] 文件读取完成: filename='{filename}', size={len(content)} bytes ({len(content)/1024:.1f} KB)")
    if len(content) > 10 * 1024 * 1024:
        logger.warning(f"[QA Excel导入] 文件超限: size={len(content)} bytes, 限制=10MB")
        raise HTTPException(status_code=400, detail="文件大小不能超过 10MB")

    # 校验知识条目存在 + 租户归属
    try:
        kid = uuid.UUID(knowledge_id)
    except (ValueError, AttributeError):
        logger.warning(f"[QA Excel导入] knowledge_id 格式错误: {knowledge_id}")
        raise HTTPException(status_code=400, detail="知识条目 ID 格式错误")

    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == kid))
    item = result.scalar_one_or_none()
    if not item:
        logger.warning(f"[QA Excel导入] 知识条目不存在: knowledge_id={kid}")
        raise HTTPException(status_code=404, detail="知识条目不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        logger.warning(f"[QA Excel导入] 知识库不存在: kb_id={item.kb_id}")
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    logger.info(f"[QA Excel导入] 知识条目校验通过: item_title='{item.title}', kb_name='{kb.name}', knowledge_id={kid}")

    # 解析 Excel
    from openpyxl import load_workbook

    def _parse_excel(content_bytes: bytes):
        wb = load_workbook(io.BytesIO(content_bytes), data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            logger.warning(f"[QA Excel导入] Excel 文件为空: filename='{filename}'")
            return [], "Excel 文件为空"

        # 第 1 行为表头，定位列索引
        header_row = [str(c or "").strip().lower() for c in rows[0]]
        logger.info(f"[QA Excel导入] 表头解析: header_row={header_row}, 总行数(含表头)={len(rows)}")
        col_map = {}
        for idx, h in enumerate(header_row):
            if h in ("question", "问题") and "question" not in col_map:
                col_map["question"] = idx
            elif h in ("answer", "答案") and "answer" not in col_map:
                col_map["answer"] = idx
            elif h in ("qa_type", "类型", "type") and "qa_type" not in col_map:
                col_map["qa_type"] = idx

        logger.info(f"[QA Excel导入] 列映射: col_map={col_map}")

        if "question" not in col_map or "answer" not in col_map:
            logger.warning(f"[QA Excel导入] 表头缺少必要列: col_map={col_map}, 需要question和answer")
            return [], "表头缺少 question 或 answer 列，请下载模板按格式填写"

        pairs = []
        skipped_empty = 0
        for row in rows[1:]:
            q_val = row[col_map["question"]] if col_map["question"] < len(row) else None
            a_val = row[col_map["answer"]] if col_map["answer"] < len(row) else None
            t_val = row[col_map["qa_type"]] if "qa_type" in col_map and col_map["qa_type"] < len(row) else None
            # 跳过空行
            if not q_val or not str(q_val).strip():
                skipped_empty += 1
                continue
            if not a_val or not str(a_val).strip():
                skipped_empty += 1
                continue
            qa_type = str(t_val).strip().lower() if t_val else "manual"
            if qa_type not in ("factual", "reasoning", "procedural", "manual", "auto"):
                qa_type = "manual"
            pairs.append({
                "question": str(q_val).strip(),
                "answer": str(a_val).strip(),
                "qa_type": qa_type,
            })
        logger.info(f"[QA Excel导入] 数据行解析完成: 有效={len(pairs)}, 跳过空行={skipped_empty}, 数据行总数={len(rows)-1}")
        return pairs, None

    pairs, parse_error = await asyncio.to_thread(_parse_excel, content)
    if parse_error:
        logger.warning(f"[QA Excel导入] 解析失败: error={parse_error}, filename='{filename}'")
        raise HTTPException(status_code=400, detail=parse_error)
    if not pairs:
        logger.warning(f"[QA Excel导入] 未解析到有效问答对: filename='{filename}'")
        raise HTTPException(status_code=400, detail="未解析到有效的问答对，请检查文件内容")

    # 打印前3条和后1条作为示例
    sample_log = " | ".join([f"[{p['qa_type']}] Q:{p['question'][:30]}..." for p in pairs[:3]])
    logger.info(f"[QA Excel导入] 解析到 {len(pairs)} 条问答对, 前3条示例: {sample_log}")
    if len(pairs) > 3:
        last = pairs[-1]
        logger.info(f"[QA Excel导入] 最后1条: [{last['qa_type']}] Q:{last['question'][:30]}...")

    # 限制单次导入数量
    if len(pairs) > 5000:
        logger.warning(f"[QA Excel导入] 超过单次上限: count={len(pairs)}, 限制=5000")
        raise HTTPException(status_code=400, detail="单次导入不能超过 5000 条问答对")

    # Phase D: 获取或创建 qa_pairs 类型的 ApprovalRequest
    approval_req = await _get_or_create_qa_approval_request(kid, current_user, db)
    logger.info(f"[QA Excel导入] 审批请求准备: approval_request_id={approval_req.id}, knowledge_id={kid}")

    count = 0
    for pair in pairs:
        qa = QAPair(
            knowledge_id=kid,
            question=pair["question"],
            answer=pair["answer"],
            qa_type=pair["qa_type"],
            quality_score=0.8,
            status="pending_review",
            approval_request_id=approval_req.id,
        )
        db.add(qa)
        count += 1

    await db.flush()
    await _update_qa_count(approval_req, db)

    logger.info(
        f"[QA Excel导入] 导入完成: filename='{filename}', knowledge_id={kid}, "
        f"imported_count={count}, approval_request_id={approval_req.id}, "
        f"user={current_user.get('user_id')}"
    )

    return ApiResponse(
        message=f"成功导入 {count} 个问答对，已合并到审批流",
        data={"imported_count": count, "approval_request_id": str(approval_req.id)},
    )


async def _get_or_create_qa_approval_request(
    knowledge_id: uuid.UUID,
    current_user: dict,
    db: AsyncSession,
) -> ApprovalRequest:
    """获取或创建 qa_pairs 类型的 ApprovalRequest

    同一知识条目下若已有 pending 的 qa_pairs 审批请求则复用，否则创建新的。
    """
    existing = await db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == knowledge_id,
            ApprovalRequest.request_type == "qa_pairs",
            ApprovalRequest.status == "pending",
            ApprovalRequest.submitter_id == uuid.UUID(current_user["user_id"]),  # 按发起人分流：同一知识条目不同用户的 QA 对分别走独立审批流
        ).limit(1)
    )
    approval_req = existing.scalar_one_or_none()
    if approval_req is not None:
        # Bump updated_at to signal frontend that new QA pairs were added
        approval_req.updated_at = datetime.utcnow()
        await db.flush()
        return approval_req

    # 创建新的 qa_pairs 类型审批请求
    wf_result = await db.execute(
        select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1)
    )
    workflow = wf_result.scalar_one_or_none()
    approval_req = ApprovalRequest(
        workflow_id=workflow.id if workflow else None,
        knowledge_id=knowledge_id,
        submitter_id=uuid.UUID(current_user["user_id"]),
        status="pending",
        current_step=0,
        request_type="qa_pairs",
        auto_check_result={"passed": True, "issues": [], "qa_count": 0},
    )
    db.add(approval_req)
    await db.flush()
    return approval_req


async def _update_qa_count(approval_req: ApprovalRequest, db: AsyncSession) -> None:
    """更新审批请求 auto_check_result 中的 qa_count 字段"""
    count_result = await db.execute(
        select(func.count()).select_from(QAPair).where(
            QAPair.approval_request_id == approval_req.id
        )
    )
    qa_count = count_result.scalar() or 0
    existing = approval_req.auto_check_result or {}
    approval_req.auto_check_result = {**existing, "qa_count": qa_count}


async def _get_or_create_qa_deletion_request(
    knowledge_id: uuid.UUID,
    current_user: dict,
    db: AsyncSession,
) -> ApprovalRequest:
    """获取或创建 qa_deletion 类型的 ApprovalRequest

    同一知识条目下若已有当前用户发起的 pending 的 qa_deletion 审批请求则复用，否则创建新的。
    用于已审批 QA 对的批量删除审批（仅删除 QA 对，不删除关联知识条目）。
    """
    existing = await db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == knowledge_id,
            ApprovalRequest.request_type == "qa_deletion",
            ApprovalRequest.status == "pending",
            ApprovalRequest.submitter_id == uuid.UUID(current_user["user_id"]),
        ).limit(1)
    )
    approval_req = existing.scalar_one_or_none()
    if approval_req is not None:
        # Bump updated_at to signal frontend that new QA pairs were added
        approval_req.updated_at = datetime.utcnow()
        await db.flush()
        return approval_req

    wf_result = await db.execute(
        select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1)
    )
    workflow = wf_result.scalar_one_or_none()
    approval_req = ApprovalRequest(
        workflow_id=workflow.id if workflow else None,
        knowledge_id=knowledge_id,
        submitter_id=uuid.UUID(current_user["user_id"]),
        status="pending",
        current_step=0,
        request_type="qa_deletion",
        auto_check_result={"passed": True, "issues": [], "qa_count": 0},
    )
    db.add(approval_req)
    await db.flush()
    return approval_req


async def _update_qa_deletion_count(approval_req: ApprovalRequest, db: AsyncSession) -> None:
    """更新 qa_deletion 审批请求 auto_check_result 中的 qa_count 字段"""
    count_result = await db.execute(
        select(func.count()).select_from(QAPair).where(
            QAPair.approval_request_id == approval_req.id,
            QAPair.status == "pending_deletion",
        )
    )
    qa_count = count_result.scalar() or 0
    existing = approval_req.auto_check_result or {}
    approval_req.auto_check_result = {**existing, "qa_count": qa_count}


@router.put("/qa-pairs/{qa_id}", response_model=ApiResponse)
async def update_qa_pair(
    qa_id: uuid.UUID,
    data: QAPairUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新问答对"""
    result = await db.execute(select(QAPair).where(QAPair.id == qa_id))
    qa = result.scalar_one_or_none()
    if not qa:
        raise HTTPException(status_code=404, detail="问答对不存在")
    # S-5: 通过所属知识条目→知识库校验租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == qa.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="问答对不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="问答对不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    if data.question is not None:
        qa.question = data.question
    if data.answer is not None:
        qa.answer = data.answer
    if data.qa_type is not None:
        qa.qa_type = data.qa_type
    if data.status is not None:
        qa.status = data.status

    await db.commit()

    # P1-06 知识加工确认工作台：工作台"确认"操作把 QA 对置为 approved，
    # 此处触发该 QA 对向量化（复用审批通过链路 embed_qa_pairs_task，幂等）
    if qa.status == "approved":
        _trigger_qa_vectorization_on_approve(qa)
    return ApiResponse(message="问答对更新成功")


def _trigger_qa_vectorization_on_approve(qa: QAPair) -> None:
    """QA 对置为 approved 后触发向量化（失败不阻塞接口）"""
    try:
        from app.workers.embedding_task import embed_qa_pairs_task
        embed_qa_pairs_task.delay(str(qa.knowledge_id), [str(qa.id)])
        logger.info(f"QA 对确认通过，已触发向量化: qa_id={qa.id}")
    except Exception as e:
        logger.warning(f"触发 QA 对向量化失败（不阻塞）: {e}")


@router.delete("/qa-pairs/{qa_id}", response_model=ApiResponse)
async def delete_qa_pair(
    qa_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除问答对"""
    result = await db.execute(select(QAPair).where(QAPair.id == qa_id))
    qa = result.scalar_one_or_none()
    if not qa:
        raise HTTPException(status_code=404, detail="问答对不存在")
    # S-5: 通过所属知识条目→知识库校验租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == qa.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="问答对不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="问答对不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 已审批通过的 QA 对删除需走审批流程（仅删除 QA 对本身，不删除关联知识条目）
    if qa.status == "approved":
        # 同一知识条目下若已有 pending 的 qa_deletion 审批请求则复用，否则创建新的
        deletion_req = await _get_or_create_qa_deletion_request(qa.knowledge_id, current_user, db)
        # 回填 approval_request_id，便于撤回/拒绝时通过该字段查询并恢复状态
        qa.approval_request_id = deletion_req.id
        qa.status = "pending_deletion"
        await _update_qa_deletion_count(deletion_req, db)
        return ApiResponse(
            message="该问答对已审批通过，删除请求已提交审批（仅删除问答对，不影响知识条目）",
            data={"approval_request_id": str(deletion_req.id), "needs_approval": True},
        )

    await db.delete(qa)
    await db.commit()
    return ApiResponse(message="问答对删除成功")


@router.post("/qa-pairs/batch-delete", response_model=ApiResponse)
async def batch_delete_qa_pairs(
    data: dict,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量删除问答对"""
    ids = data.get("ids", [])
    if not ids:
        raise HTTPException(status_code=400, detail="请提供要删除的问答对ID列表")
    # S-5: 通过知识条目→知识库过滤本租户的问答对
    query = select(QAPair).where(QAPair.id.in_([uuid.UUID(i) for i in ids])).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        # 非超管无租户：禁止删除任何记录
        return ApiResponse(message="成功删除 0 个问答对", data={"deleted_count": 0})
    result = await db.execute(query)
    pairs = result.scalars().all()
    deleted_count = 0
    pending_deletion_count = 0
    # 已审批通过的 QA 对删除需走审批流程；非已审批的直接删除
    # 仅删除 QA 对本身，不删除关联的知识条目
    approved_pairs = [p for p in pairs if p.status == "approved"]
    non_approved_pairs = [p for p in pairs if p.status != "approved"]
    # 按知识条目分组：同一知识条目下的多个 QA 对合并为一条 qa_deletion 审批请求
    approval_req_map: dict = {}
    for qa in approved_pairs:
        if qa.knowledge_id not in approval_req_map:
            approval_req_map[qa.knowledge_id] = await _get_or_create_qa_deletion_request(
                qa.knowledge_id, current_user, db
            )
        deletion_req = approval_req_map[qa.knowledge_id]
        # 回填 approval_request_id，便于撤回/拒绝时通过该字段查询并恢复状态
        qa.approval_request_id = deletion_req.id
        qa.status = "pending_deletion"
        pending_deletion_count += 1
    # 更新各审批请求关联的 QA 对数量
    for deletion_req in approval_req_map.values():
        await _update_qa_deletion_count(deletion_req, db)
    for qa in non_approved_pairs:
        await db.delete(qa)
        deleted_count += 1
    await db.flush()
    await db.commit()
    return ApiResponse(
        message=f"成功删除 {deleted_count} 个问答对，{pending_deletion_count} 个已提交删除审批（仅删除问答对，不影响知识条目）",
        data={"deleted_count": deleted_count, "pending_deletion_count": pending_deletion_count},
    )


@router.get("/qa-pairs/search", response_model=ApiResponse)
async def search_qa_pairs(
    keyword: str = Query(..., min_length=1),
    status: str | None = Query(None, description="按状态筛选: pending_review/approved/rejected/pending_deletion"),
    qa_type: str | None = Query(None, description="按类型筛选: auto/manual/factual/reasoning/procedural"),
    min_quality_score: float | None = Query(None, ge=0, le=1, description="最低质量分（低置信工作台用）"),
    max_quality_score: float | None = Query(None, ge=0, le=1, description="最高质量分（低置信工作台用）"),
    sort: str | None = Query(None, description="排序: created_desc/quality_score_asc/quality_score_desc/ask_count_desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """搜索问答对"""
    logger.info(
        f"[QA搜索] 收到请求: keyword='{keyword}', status={status}, qa_type={qa_type}, "
        f"min_quality_score={min_quality_score}, max_quality_score={max_quality_score}, "
        f"sort={sort}, page={page}, page_size={page_size}, user={current_user.get('user_id')}"
    )
    query = select(QAPair).where(
        (QAPair.question.ilike(f"%{keyword}%")) | (QAPair.answer.ilike(f"%{keyword}%"))
    ).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    count_base = select(func.count()).select_from(QAPair).where(
        (QAPair.question.ilike(f"%{keyword}%")) | (QAPair.answer.ilike(f"%{keyword}%"))
    ).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    if status:
        query = query.where(QAPair.status == status)
        count_base = count_base.where(QAPair.status == status)
    if qa_type:
        query = query.where(QAPair.qa_type == qa_type)
        count_base = count_base.where(QAPair.qa_type == qa_type)
    if min_quality_score is not None:
        query = query.where(QAPair.quality_score >= min_quality_score)
        count_base = count_base.where(QAPair.quality_score >= min_quality_score)
    if max_quality_score is not None:
        query = query.where(QAPair.quality_score <= max_quality_score)
        count_base = count_base.where(QAPair.quality_score <= max_quality_score)

    # S-5: 非超管仅搜索本租户问答对
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_base = count_base.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_base = count_base.where(False)

    total = (await db.execute(count_base)).scalar()
    order = QAPair.ask_count.desc()
    if sort == "quality_score_asc":
        order = QAPair.quality_score.asc()
    elif sort == "quality_score_desc":
        order = QAPair.quality_score.desc()
    elif sort == "created_desc":
        order = QAPair.created_at.desc()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(order))
    pairs = result.scalars().all()

    logger.info(
        f"[QA搜索] 查询完成: keyword='{keyword}', total={total}, 返回条数={len(pairs)}, sort={sort}, "
        f"状态分布={ {s: sum(1 for p in pairs if p.status == s) for s in set(p.status for p in pairs)} }"
    )

    return ApiResponse(data={
        "items": [QAPairResponse.model_validate(p).model_dump(mode="json") for p in pairs],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


# ==================== 知识加工流水线（P1-06） ====================

@router.get("/pipeline-runs", response_model=ApiResponse)
async def list_pipeline_runs(
    status: str | None = Query(None, description="按状态筛选: pending/running/success/failed"),
    source_id: uuid.UUID | None = Query(None, description="按源知识条目过滤"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """流水线运行记录（前端「QA 加工确认」页展示加工进度）"""
    logger.info(
        f"[PipelineRuns] 收到请求: status={status}, source_id={source_id}, "
        f"page={page}, page_size={page_size}, user={current_user.get('user_id')}"
    )
    query = select(PipelineRun).join(
        KnowledgeItem, PipelineRun.source_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    count_base = select(func.count()).select_from(PipelineRun).join(
        KnowledgeItem, PipelineRun.source_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    if status:
        query = query.where(PipelineRun.status == status)
        count_base = count_base.where(PipelineRun.status == status)
    if source_id:
        query = query.where(PipelineRun.source_id == source_id)
        count_base = count_base.where(PipelineRun.source_id == source_id)

    # S-5: 非超管仅查看本租户流水线记录
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_base = count_base.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_base = count_base.where(False)

    total = (await db.execute(count_base)).scalar()
    result = await db.execute(
        query.order_by(PipelineRun.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    runs = result.scalars().all()
    return ApiResponse(data={
        "items": [
            {
                "id": str(r.id),
                "run_id": r.run_id,
                "source_id": str(r.source_id),
                "source_type": r.source_type,
                "status": r.status,
                "current_step": r.current_step,
                "error": r.error,
                "total_steps": r.total_steps,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in runs
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.post("/search", response_model=ApiResponse)
async def search_knowledge(
    keyword: str = Query(..., min_length=1),
    kb_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识搜索（关键词 / ID）

    支持按标题、内容模糊匹配，也支持直接输入条目 ID（UUID）精确查找。
    返回结果附带 kb_name 字段，供前端展示所属知识库名称。
    """
    # 构建搜索条件：title/content 模糊匹配 + ID 精确匹配（仅当 keyword 为 UUID 格式时）
    conditions = [
        KnowledgeItem.title.ilike(f"%{keyword}%"),
        KnowledgeItem.content.ilike(f"%{keyword}%"),
    ]
    try:
        keyword_uuid = uuid.UUID(keyword.strip())
        conditions.append(KnowledgeItem.id == keyword_uuid)
    except ValueError:
        pass  # 非 UUID 格式，跳过 ID 精确匹配

    query = select(
        KnowledgeItem,
        KnowledgeBase.name.label("kb_name"),
    ).where(or_(*conditions)).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    ).where(
        # 过滤掉 content 为 NULL 或空字符串的条目（未解析/解析失败），
        # 避免用户在对话中引用后无法处理（技能路径下静默跳过会导致输出数量不符）
        KnowledgeItem.content.isnot(None),
        KnowledgeItem.content != '',
        # 仅允许搜索已审批入库的知识条目，未审核的不显示在搜索列表里
        KnowledgeItem.status == 'approved',
    )
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)

    # S-5: 非超管仅搜索本租户知识条目
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(KnowledgeItem.updated_at.desc()))
    rows = result.all()

    items = []
    for row in rows:
        item = row[0]
        kb_name = row.kb_name
        item_dict = KnowledgeItemResponse.model_validate(item).model_dump(mode="json")
        item_dict["kb_name"] = kb_name
        items.append(item_dict)

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    })


# ==================== 模块 A：知识库成员管理 ====================

@router.get("/bases/{kb_id}/members", response_model=ApiResponse)
async def list_kb_members(
    kb_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出 KB 成员（kb_admin / super_admin / admin 可查看）"""
    await _check_kb_admin(db, kb_id, current_user)
    result = await db.execute(
        select(
            KnowledgeBaseMember,
            User.username.label("username"),
            User.display_name.label("display_name"),
        ).outerjoin(User, KnowledgeBaseMember.user_id == User.id).where(
            KnowledgeBaseMember.kb_id == kb_id
        ).order_by(KnowledgeBaseMember.granted_at.desc())
    )
    rows = result.all()
    items = []
    for row in rows:
        m = row[0]
        items.append({
            "id": str(m.id),
            "kb_id": str(m.kb_id),
            "user_id": str(m.user_id),
            "role": m.role,
            "granted_at": to_utc_iso(m.granted_at),
            "granted_by": str(m.granted_by) if m.granted_by else None,
            "username": row.username,
            "display_name": row.display_name,
        })
    return ApiResponse(data={"items": items, "total": len(items)})


@router.post("/bases/{kb_id}/members", response_model=ApiResponse)
async def add_kb_member(
    kb_id: uuid.UUID,
    data: KnowledgeBaseMemberCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """添加 KB 成员（kb_admin / super_admin / admin）"""
    await _check_kb_admin(db, kb_id, current_user)
    # 校验 user 存在
    user_result = await db.execute(select(User).where(User.id == data.user_id))
    if not user_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="用户不存在")
    # 检查是否已存在
    existing_result = await db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.user_id == data.user_id,
        )
    )
    if existing_result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="该用户已是知识库成员")
    member = KnowledgeBaseMember(
        kb_id=kb_id,
        user_id=data.user_id,
        role=data.role,
        granted_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(member)
    await db.flush()
    return ApiResponse(message="成员添加成功", data={"id": str(member.id)})


@router.put("/bases/{kb_id}/members/{user_id}", response_model=ApiResponse)
async def update_kb_member(
    kb_id: uuid.UUID,
    user_id: uuid.UUID,
    data: KnowledgeBaseMemberUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新成员角色（kb_admin / super_admin / admin）"""
    await _check_kb_admin(db, kb_id, current_user)
    result = await db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    member.role = data.role
    await db.flush()
    return ApiResponse(message="成员角色更新成功")


@router.delete("/bases/{kb_id}/members/{user_id}", response_model=ApiResponse)
async def delete_kb_member(
    kb_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """移除 KB 成员（kb_admin / super_admin / admin）"""
    await _check_kb_admin(db, kb_id, current_user)
    # 防止自删：若 KB 创建者是该 user，禁止移除
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = kb_result.scalar_one_or_none()
    if kb and kb.created_by == user_id:
        raise HTTPException(status_code=400, detail="不能移除知识库创建者")
    result = await db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    await db.delete(member)
    await db.flush()
    return ApiResponse(message="成员已移除")


@router.get("/bases/{kb_id}/my-permission", response_model=ApiResponse)
async def get_my_kb_permission(
    kb_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询当前用户在该 KB 的角色（任意 KB 成员可查）"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    # 全局 admin/super_admin 直接返回 kb_admin
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        return ApiResponse(data={"role": "kb_admin", "is_member": True})
    member = await _check_kb_member(db, kb_id, current_user)
    if member is None:
        return ApiResponse(data={"role": None, "is_member": False})
    return ApiResponse(data={"role": member.role, "is_member": True})


# ==================== 模块 A：文档访问审批 ====================

@router.post("/items/{item_id}/request-access", response_model=ApiResponse)
async def request_document_access(
    item_id: uuid.UUID,
    data: DocumentAccessRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """发起文档访问审批
    - body: {access_type: 'preview'|'download'}
    - 若已有有效令牌：直接返回 token 信息
    - 若已有 pending 审批：返回已有 request_id
    - 否则创建 ApprovalRequest(request_type='document_access')
    """
    item = await _get_item_with_tenant_check(item_id, current_user, db)
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")

    classification = item.classification or "internal"
    if classification in ("public", "internal"):
        raise HTTPException(status_code=400, detail="该文档为公开/内部，无需访问审批")

    user_uuid = uuid.UUID(current_user["user_id"])

    # 1) 已有有效令牌
    existing_token = await _get_active_access_token(db, item.id, user_uuid, data.access_type)
    if existing_token:
        return ApiResponse(
            message="已有有效访问令牌",
            data={
                "has_token": True,
                "expires_at": to_utc_iso(existing_token.expires_at),
                "access_type": existing_token.access_type,
            },
        )

    # 2) 已有 pending 审批
    existing_req_result = await db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == item.id,
            ApprovalRequest.submitter_id == user_uuid,
            ApprovalRequest.request_type == "document_access",
            ApprovalRequest.status == "pending",
        ).limit(1)
    )
    existing_req = existing_req_result.scalar_one_or_none()
    if existing_req:
        return ApiResponse(
            message="已有待审批的访问申请",
            data={"has_token": False, "request_id": str(existing_req.id), "status": "pending"},
        )

    # 3) 创建新的 document_access 审批
    wf_result = await db.execute(
        select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1)
    )
    workflow = wf_result.scalar_one_or_none()
    if not workflow:
        raise HTTPException(status_code=500, detail="未配置审批工作流")

    # 当前处理人 = KB 的第一个 kb_admin
    admin_member_result = await db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb.id,
            KnowledgeBaseMember.role == "kb_admin",
        ).order_by(KnowledgeBaseMember.granted_at.asc()).limit(1)
    )
    admin_member = admin_member_result.scalar_one_or_none()

    approval_req = ApprovalRequest(
        workflow_id=workflow.id,
        knowledge_id=item.id,
        submitter_id=user_uuid,
        status="pending",
        current_step=1,
        request_type="document_access",
        current_assignee_id=admin_member.user_id if admin_member else None,
        auto_check_result={
            "access_type": data.access_type,
            "classification": classification,
            "item_title": item.title,
        },
    )
    db.add(approval_req)
    await db.flush()
    return ApiResponse(
        message="访问审批已发起",
        data={"has_token": False, "request_id": str(approval_req.id), "status": "pending"},
    )


@router.get("/items/{item_id}/access-status", response_model=ApiResponse)
async def get_document_access_status(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询当前用户对该条目的访问状态（含令牌/审批进度）"""
    item = await _get_item_with_tenant_check(item_id, current_user, db)
    classification = item.classification or "internal"
    if classification in ("public", "internal"):
        return ApiResponse(data={
            "classification": classification,
            "preview": {"allowed": True},
            "download": {"allowed": True},
        })
    user_uuid = uuid.UUID(current_user["user_id"])

    async def _status_for(at: str) -> dict:
        token = await _get_active_access_token(db, item.id, user_uuid, at)
        if token:
            return {"allowed": True, "has_token": True, "expires_at": to_utc_iso(token.expires_at)}
        req_result = await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.knowledge_id == item.id,
                ApprovalRequest.submitter_id == user_uuid,
                ApprovalRequest.request_type == "document_access",
                ApprovalRequest.auto_check_result["access_type"].astext == at,
            ).order_by(ApprovalRequest.created_at.desc()).limit(1)
        )
        req = req_result.scalar_one_or_none()
        if req:
            return {
                "allowed": False,
                "has_token": False,
                "request_id": str(req.id),
                "request_status": req.status,
            }
        return {"allowed": False, "has_token": False, "need_approval": True}

    return ApiResponse(data={
        "classification": classification,
        "preview": await _status_for("preview"),
        "download": await _status_for("download"),
    })


# ==================== 辅助函数 ====================

async def parse_document_content(content_bytes: bytes, ext: str, filename: str) -> str:
    """解析文档内容为文本（增强版：表格提取 + 结构保留）"""
    import io
    try:
        if ext == "pdf":
            import fitz
            doc = fitz.open(stream=content_bytes, filetype="pdf")
            texts = []
            for page in doc:
                # 纯文本提取
                page_text = page.get_text("text")
                texts.append(page_text)
                # 表格提取（fitz 内置 table detection）
                try:
                    tables = page.find_tables()
                    for tbl in tables:
                        texts.append("\n[表格]")
                        for row in tbl.extract():
                            texts.append(" | ".join([str(c) if c else "" for c in row]))
                        texts.append("[/表格]\n")
                except Exception:
                    pass  # 表格提取失败不影响文本提取
                # 扫描件 OCR 检测（页面无文字时标记，Task 15 多模态：OCR 可用时补全）
                if not page_text.strip():
                    texts.append("[扫描件页面，需 OCR 识别]")
            doc.close()
            text = "\n".join(texts)
            # Task 15 (P2-09): 疑似扫描件时尝试 OCR 补全（PaddleOCR 懒加载，不可用则保留占位）
            if len(text.strip()) < 40:
                from app.rag.ocr import maybe_ocr_pdf

                ocr_text = maybe_ocr_pdf(content_bytes, text)
                if ocr_text:
                    text = text + "\n\n[OCR 识别结果]\n" + ocr_text
            return text
        elif ext in ("docx", "doc"):
            from docx import Document
            from docx.table import Table as DocxTable
            doc = Document(io.BytesIO(content_bytes))
            texts = []
            for element in doc.element.body:
                if element.tag.endswith('p'):
                    # 段落
                    from docx.text.paragraph import Paragraph
                    para = Paragraph(element, doc)
                    if para.text.strip():
                        texts.append(para.text.strip())
                elif element.tag.endswith('tbl'):
                    # 表格
                    table = DocxTable(element, doc)
                    texts.append("\n[表格]")
                    for row in table.rows:
                        texts.append(" | ".join(cell.text.strip() for cell in row.cells))
                    texts.append("[/表格]\n")
            return "\n".join(texts)
        elif ext in ("xlsx", "xls"):
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(content_bytes), data_only=True)
            texts = []
            for sheet in wb.worksheets:
                texts.append(f"\n## Sheet: {sheet.title}")
                # 合并单元格信息
                if sheet.merged_cells.ranges:
                    texts.append(f"[合并单元格区域: {len(sheet.merged_cells.ranges)} 处]")
                for row in sheet.iter_rows(values_only=True):
                    texts.append(" | ".join([str(c) if c is not None else "" for c in row]))
            return "\n".join(texts)
        elif ext in ("pptx", "ppt"):
            from pptx import Presentation
            prs = Presentation(io.BytesIO(content_bytes))
            texts = []
            for slide_idx, slide in enumerate(prs.slides, 1):
                texts.append(f"\n## Slide {slide_idx}")
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        for para in shape.text_frame.paragraphs:
                            para_text = para.text.strip()
                            if para_text:
                                texts.append(para_text)
                    if shape.has_table:
                        table = shape.table
                        texts.append("\n[表格]")
                        for row in table.rows:
                            texts.append(" | ".join(cell.text.strip() for cell in row.cells))
                        texts.append("[/表格]\n")
            return "\n".join(texts)
        elif ext in ("txt", "csv", "json", "md"):
            return content_bytes.decode("utf-8", errors="ignore")
        else:
            return f"[二进制文件: {filename}]"
    except Exception as e:
        return f"[解析失败: {filename}, 错误: {str(e)}]"


def chunk_document(text: str, strategy: str = "default") -> list:
    """文档切片（结构感知 + 语义边界对齐）

    在 markdown 标题层级（## ###）分节基础上，在 chunk_size 附近搜索最近的句子边界切断，
    每个 chunk 预置章节标题作为上下文，避免表格和标题与内容分离。
    """
    import re as _re
    _SENTENCE_BOUNDARY = _re.compile(r'[。；！？\n]|(?=##\s)')

    CHUNK_STRATEGIES = {
        "sop": {"chunk_size": 800, "chunk_overlap": 150},
        "technical_spec": {"chunk_size": 1000, "chunk_overlap": 200},
        "regulation": {"chunk_size": 600, "chunk_overlap": 100},
        "default": {"chunk_size": 800, "chunk_overlap": 150},
    }
    config = CHUNK_STRATEGIES.get(strategy, CHUNK_STRATEGIES["default"])
    chunk_size = config["chunk_size"]
    overlap = config["chunk_overlap"]

    # 预处理：为表格标记添加保护，避免表格中间被切断
    _TABLE_START = _re.compile(r'\[表格\]')
    _TABLE_END = _re.compile(r'\[/表格\]')
    table_ranges = []
    for m_start in _TABLE_START.finditer(text):
        m_end = _TABLE_END.search(text, m_start.end())
        if m_end:
            table_ranges.append((m_start.start(), m_end.end()))

    def _inside_table(pos: int) -> bool:
        return any(s <= pos < e for s, e in table_ranges)

    # 按 markdown 标题（## ###）分节，保留节标题
    sections = _re.split(r'(\n(?=#{1,3}\s))', text)
    # 合并回完整节（标题 + 内容）
    merged_sections = []
    current_section = ""
    for part in sections:
        if _re.match(r'\n#{1,3}\s', part):
            if current_section:
                merged_sections.append(current_section)
            current_section = part.lstrip('\n')
        else:
            current_section += part
    if current_section:
        merged_sections.append(current_section)

    all_chunks = []
    for section in merged_sections:
        section = section.strip()
        if not section:
            continue
        # 提取章节标题
        title_match = _re.match(r'^(#{1,3}\s+.+)', section)
        section_title = title_match.group(1) if title_match else ""

        if len(section) <= chunk_size + 100:
            # 小节不拆分，整体作为一个 chunk
            all_chunks.append(section)
        else:
            # 长节按字符数切片，在语义边界处切断
            start = 0
            while start < len(section):
                end = min(start + chunk_size, len(section))
                if end < len(section):
                    # 语义边界对齐：在 [end-100, end+100] 范围内找最近的句子边界
                    search_start = max(start + 1, end - 100)
                    search_end = min(len(section), end + 100)
                    boundary_matches = list(_SENTENCE_BOUNDARY.finditer(section, search_start, search_end))
                    if boundary_matches:
                        best = min(boundary_matches, key=lambda m: abs(m.end() - end))
                        end = best.end()
                    # 避免在表格内部切断
                    if _inside_table(end):
                        # 向前或向后调整到表格边界
                        for ts, te in table_ranges:
                            if ts <= end < te:
                                if end - ts < te - end:
                                    end = ts  # 向前调整到表格开头
                                else:
                                    end = te  # 向后调整到表格结尾
                                break
                chunk = section[start:end]
                # 预置章节标题作为上下文
                if section_title and not chunk.startswith(section_title):
                    chunk = f"{section_title}\n{chunk}"
                all_chunks.append(chunk)
                if end >= len(section):
                    break
                start = max(start + 1, end - overlap)

    return all_chunks


def extract_chunk_meta(chunk_text: str, chunk_index: int, text: str) -> dict:
    """[P2] 提取 chunk 元数据：source_type、section_path、table_headers

    用于增强检索时的 chunk 上下文信息，支持表格类查询精准匹配。
    """
    import re as _re
    meta = {"chunk_index": chunk_index}

    # 1. 检测 source_type
    if _re.search(r'\[表格\]', chunk_text):
        meta["source_type"] = "table"
        # 提取表头（表格第一行非空内容）
        table_match = _re.search(r'\[表格\]\s*\n(.*?)(?:\n|\[/表格\])', chunk_text)
        if table_match:
            meta["table_headers"] = [h.strip() for h in table_match.group(1).split("|") if h.strip()]
    elif _re.match(r'^#{1,3}\s', chunk_text.strip()):
        meta["source_type"] = "heading"
    else:
        meta["source_type"] = "text"

    # 2. 提取 section_path（章节路径）
    headings = _re.findall(r'^#{1,3}\s+(.+)$', chunk_text, _re.MULTILINE)
    if headings:
        meta["section_path"] = " > ".join(headings[:3])  # 最多 3 级

    return meta


async def invalidate_negative_cache_for_tenant(kb_id: uuid.UUID, db: AsyncSession) -> None:
    """[P3] 知识库文档变更时，主动清除该租户的负缓存

    当知识库有新的文档上传或知识条目创建时，之前缓存的"未找到"结果
    可能已过时，需要清除对应的负缓存键，确保新文档即时可见。
    """
    try:
        # 获取知识库的 tenant_id
        result = await db.execute(
            select(KnowledgeBase.tenant_id).where(KnowledgeBase.id == kb_id)
        )
        row = result.first()
        if not row:
            return
        tenant_id = row[0]

        from app.core.security import get_redis
        redis = await get_redis()

        # 清除该租户的所有负缓存键
        pattern = f"chat:neg:{tenant_id}:*"
        keys = await redis.keys(pattern)
        if keys:
            deleted = await redis.delete(*keys)
            logger.info(f"[P3] 清除负缓存: tenant={tenant_id}, deleted={deleted} keys")
    except Exception as e:
        logger.warning(f"[P3] 清除负缓存失败: {e}")
