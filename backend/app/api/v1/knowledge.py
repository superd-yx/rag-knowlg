"""
知识库管理 API
"""
import asyncio
import difflib
import hashlib
import io
import os
import uuid
from datetime import datetime, timedelta, timezone

import aiofiles
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.classification import cls_gt, cls_level
from app.core.database import get_db
from app.core.item_status_machine import transition_status
from app.core.logging import logger
from app.core.security import get_current_user, verify_file_access_token
from app.models.approval import ApprovalAssignee, ApprovalRequest, ApprovalWorkflow
from app.models.department import Department
from app.models.knowledge import (
    DocumentAccessToken,
    DocumentChunk,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeGroup,
    KnowledgeGroupBase,
    KnowledgeGroupMember,
    KnowledgeItem,
    KnowledgeVersion,
    QAPair,
)
from app.models.pipeline import PipelineRun
from app.models.user import User
from app.schemas import (
    ApiResponse,
    DocumentAccessRequest,
    ItemReviewRequest,
    KnowledgeBaseCreate,
    KnowledgeBaseMemberCreate,
    KnowledgeBaseMemberUpdate,
    KnowledgeBaseResponse,
    KnowledgeBaseUpdate,
    KnowledgeGroupCreate,
    KnowledgeGroupResponse,
    KnowledgeGroupUpdate,
    KnowledgeItemCreate,
    KnowledgeItemResponse,
    KnowledgeItemUpdate,
    KnowledgeVersionResponse,
    QAPairBatchImport,
    QAPairCreate,
    QAPairResponse,
    QAPairUpdate,
    RenewRequest,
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


def _write_delete_audit(
    db: AsyncSession,
    *,
    user_id,
    tenant_id,
    action: str,
    resource_type: str,
    resource_id,
    detail: dict | None = None,
) -> None:
    """删除/处置类操作审计（复用 AuditLog；写入失败静默，不阻塞业务）"""
    try:
        from app.models.analytics import AuditLog
        db.add(AuditLog(
            user_id=uuid.UUID(user_id),
            tenant_id=tenant_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            detail=detail or {},
        ))
    except Exception as e:
        logger.warning(f"[audit] {action} 审计写入失败（不阻塞）: {e}")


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


async def _consume_download_token(db: AsyncSession, token_id: uuid.UUID) -> int:
    """M4: 原子消费 download 令牌——单次使用防扩散

    使用单条 UPDATE（WHERE id=:id AND status='active'）而非 ORM 读改写，
    避免并发双击/多端同时下载时重复消费。返回受影响行数：
    - 1：本次成功消费（active → used）
    - 0：令牌已被并发消费 / 不存在 → 调用方应 403 提示重新申请
    """
    result = await db.execute(
        update(DocumentAccessToken)
        .where(
            DocumentAccessToken.id == token_id,
            DocumentAccessToken.status == "active",
        )
        .values(status="used", used_at=datetime.utcnow())
    )
    return result.rowcount or 0


async def _resolve_document_approvers(
    db: AsyncSession,
    kb: KnowledgeBase,
    submitter_id: uuid.UUID,
    exclude_user_ids: set[uuid.UUID] | None = None,
) -> list[User]:
    """M2: 按 KB 审批策略解析文档访问审批人列表（排除申请人）

    审批人来源路由（kb.approver_source）：
    - kb_admins（默认）：该 KB 全部 kb_admin 成员（按授权时间升序，稳定取第一个为主审批人）
    - global_approvers：全局 approver 角色用户
    - custom_group：approver_group_id 指向的责任岗组（knowledge_group_members）内用户；
      未配置组 id 时回退 kb_admins。

    M8: edit 权限申请时调用方传入 exclude_user_ids（该条目 owner_group 成员），
    保证「Owner ≠ 审批人」——维护责任人不能审批对自有条目的编辑授权申请。
    """
    source = kb.approver_source or "kb_admins"
    if source == "custom_group":
        if kb.approver_group_id:
            result = await db.execute(
                select(User)
                .join(KnowledgeGroupMember, KnowledgeGroupMember.user_id == User.id)
                .where(
                    KnowledgeGroupMember.group_id == kb.approver_group_id,
                    User.status == "active",
                )
            )
            users = list(result.scalars().all())
        else:
            # 配置了 custom_group 但未指定组 → 回退 kb_admins（兼容历史配置）
            result = await db.execute(
                select(User)
                .join(KnowledgeBaseMember, KnowledgeBaseMember.user_id == User.id)
                .where(
                    KnowledgeBaseMember.kb_id == kb.id,
                    KnowledgeBaseMember.role == "kb_admin",
                    User.status == "active",
                )
                .order_by(KnowledgeBaseMember.granted_at.asc())
            )
            users = list(result.scalars().all())
    elif source == "global_approvers":
        result = await db.execute(
            select(User).where(User.role == "approver", User.status == "active")
        )
        users = list(result.scalars().all())
    else:
        # kb_admins（默认）
        result = await db.execute(
            select(User)
            .join(KnowledgeBaseMember, KnowledgeBaseMember.user_id == User.id)
            .where(
                KnowledgeBaseMember.kb_id == kb.id,
                KnowledgeBaseMember.role == "kb_admin",
                User.status == "active",
            )
            .order_by(KnowledgeBaseMember.granted_at.asc())
        )
        users = list(result.scalars().all())
    excluded = set(exclude_user_ids or set())
    return [u for u in users if u.id != submitter_id and u.id not in excluded]


async def _check_document_access_permission(
    db: AsyncSession,
    item: KnowledgeItem,
    kb: KnowledgeBase,
    current_user: dict,
    access_type: str,
    request: Request | None = None,
) -> DocumentAccessToken | None:
    """模块 A：根据密级 + KB 策略 + 成员权限校验；不通过抛 403（带 need_approval 标识）

    - 返回命中的临时令牌（DocumentAccessToken），非令牌放行路径返回 None；
      M4: download 场景由调用方（download_item_file）对返回令牌做原子单次消费。
    - M7: 每次校验（放行与 403 拦截）均落 document_access_attempt 审计；
      403 拦截使用独立 session 提交，保证不被请求事务回滚。
    """
    classification = item.classification or "internal"
    _ip = request.client.host if request and request.client else None

    async def _attempt_log(allowed: bool, reason: str | None = None):
        from app.services.audit_classification import (
            audit_classification_event,
            build_document_access_detail,
        )
        await audit_classification_event(
            action="document_access_attempt",
            user_id=current_user.get("user_id"),
            tenant_id=kb.tenant_id,
            resource_type="knowledge_item",
            resource_id=item.id,
            detail=build_document_access_detail(
                classification=classification,
                kb_id=kb.id,
                item_id=item.id,
                access_type=access_type,
                allowed=allowed,
                reason=reason,
            ),
            ip_address=_ip,
        )

    # public/internal：租户内可见，直接通过
    if classification in ("public", "internal"):
        await _attempt_log(allowed=True)
        return None

    # M8: 复核到期冻结——REVIEW_OVERDUE_ACTION=freeze 时，密级条目被标记 needs_review 按无权限处理
    # （到期标记由 celery 任务 m8_owner_review_sweep 扫描 next_review_at 写入 extra_meta）
    from app.core.config import settings as _settings
    if _settings.REVIEW_OVERDUE_ACTION == "freeze" and (item.extra_meta or {}).get("needs_review"):
        await _attempt_log(allowed=False, reason="overdue_review")
        raise HTTPException(
            status_code=403,
            detail={
                "message": "该文档复核已超期被冻结，请联系维护责任人完成复核",
                "need_approval": False,
                "overdue_review": True,
                "knowledge_id": str(item.id),
                "classification": classification,
                "access_type": access_type,
            },
        )

    # M4: 绝密防扩散——默认禁止 secret 条目下载（即使 KB 策略 allow_secret_download 已开启）
    if access_type == "download" and classification == "secret" and not _settings.SECRET_ALLOW_DOWNLOAD:
        await _attempt_log(allowed=False, reason="secret_download_blocked")
        raise HTTPException(status_code=403, detail="绝密文件仅允许预览")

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
            await _attempt_log(allowed=True)
            return None
        # M7: 拦截（策略放行但无成员资格）——403 必落审计
        await _attempt_log(allowed=False, reason="no_membership")
        raise HTTPException(403, "非该知识库成员，无法访问机密/绝密文档")

    # 策略不允许直接访问：检查是否有有效临时令牌
    token = await _get_active_access_token(
        db, item.id, uuid.UUID(current_user["user_id"]), access_type
    )
    if token is not None:
        # M7: 命中 document_access 令牌 → 记录 token_used（放行）
        from app.services.audit_classification import (
            audit_classification_event,
            build_token_detail,
        )
        await audit_classification_event(
            action="token_used",
            user_id=current_user.get("user_id"),
            tenant_id=kb.tenant_id,
            resource_type="document_access_token",
            resource_id=token.id,
            detail=build_token_detail(
                token_behavior="document_access",
                classification=classification,
                kb_id=kb.id,
                item_id=item.id,
                access_type=access_type,
            ),
            ip_address=_ip,
        )
        await _attempt_log(allowed=True)
        return token  # 有临时令牌，允许访问（M4: download 令牌由调用方原子消费）

    # M4: 已有 used 令牌（单次消费后）再次访问 download → 提示重新申请
    if access_type == "download":
        used_result = await db.execute(
            select(DocumentAccessToken.id).where(
                DocumentAccessToken.knowledge_id == item.id,
                DocumentAccessToken.user_id == uuid.UUID(current_user["user_id"]),
                DocumentAccessToken.access_type == "download",
                DocumentAccessToken.status == "used",
            ).limit(1)
        )
        if used_result.scalar_one_or_none() is not None:
            await _attempt_log(allowed=False, reason="token_used")
            raise HTTPException(
                status_code=403,
                detail={
                    "message": "下载令牌已使用，如需再次下载请重新申请",
                    "need_approval": True,
                    "knowledge_id": str(item.id),
                    "classification": classification,
                    "access_type": access_type,
                },
            )

    # 都没有：返回 403 + 提示发起访问审批（M7: 403 必落审计）
    await _attempt_log(allowed=False, reason="need_approval")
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


# ==================== M1：密级上限校验辅助 ====================

def _assert_classification_within_limit(kb: KnowledgeBase, classification: str) -> None:
    """M1: 条目密级不得超过所属 KB 的密级上限，违反抛 400（提示先升级上限）"""
    if cls_gt(classification, kb.max_classification or "internal"):
        raise HTTPException(
            status_code=400,
            detail="条目密级超过知识库密级上限，请先升级知识库密级上限",
        )


# ==================== M8：维护责任人辅助 ====================

def _assert_owner_group_required(classification: str, owner_group_id) -> None:
    """M8: 密级条目（confidential/secret）必须配置维护责任人组，否则 400 拒绝入库。

    责任人来源可配置（settings.OWNER_SOURCE，预留 department 复用）；
    本任务落地 knowledge_groups，department 来源后续接入。
    """
    from app.core.config import settings as _s
    if _s.OWNER_SOURCE != "knowledge_groups":
        return  # 未启用责任岗表来源（预留切换），不强制
    if classification in ("confidential", "secret") and owner_group_id is None:
        raise HTTPException(
            status_code=400,
            detail="机密/绝密条目必须指定维护责任人组（owner_group_id）",
        )


# ==================== M9：AI 辅助定级审计 ====================

async def _audit_classification_suggested(
    *,
    current_user: dict,
    tenant_id,
    resource_id,
    suggestion: dict,
) -> None:
    """M9: classification_suggested 审计（AI 辅助定级落审计）

    detail 含 suggested/confidence/reasons/confirmed（高置信度自动采用 confirmed=True）。
    失败静默，不阻断业务。
    """
    from app.services.audit_classification import audit_classification_event
    await audit_classification_event(
        action="classification_suggested",
        user_id=current_user["user_id"],
        tenant_id=tenant_id,
        resource_type="knowledge_item",
        resource_id=resource_id,
        detail={
            "suggested": suggestion["classification"],
            "confidence": suggestion["confidence"],
            "reasons": suggestion["reasons"],
            "confirmed": True,
            "source": "auto_classify",
        },
    )


async def _is_owner_group_member(
    db: AsyncSession, owner_group_id, user_id: uuid.UUID
) -> bool:
    """M8: 用户是否为该条目维护责任人组成员（含父组：向上递归一层）"""
    if owner_group_id is None:
        return False
    result = await db.execute(
        select(KnowledgeGroupMember.id).where(
            KnowledgeGroupMember.group_id == owner_group_id,
            KnowledgeGroupMember.user_id == user_id,
        ).limit(1)
    )
    if result.scalar_one_or_none() is not None:
        return True
    # 父组（parent_group_id）成员同样视为责任人
    grp_result = await db.execute(
        select(KnowledgeGroup.parent_group_id).where(KnowledgeGroup.id == owner_group_id)
    )
    parent_id = grp_result.scalar_one_or_none()
    if parent_id is None:
        return False
    result = await db.execute(
        select(KnowledgeGroupMember.id).where(
            KnowledgeGroupMember.group_id == parent_id,
            KnowledgeGroupMember.user_id == user_id,
        ).limit(1)
    )
    return result.scalar_one_or_none() is not None


def _effective_review_interval_days(
    item_review_days, kb_review_days
) -> int:
    """M8: 复核周期解析——条目配置 > 库配置 > 全局 REVIEW_INTERVAL_DAYS"""
    from app.core.config import settings as _s
    if item_review_days:
        return int(item_review_days)
    if kb_review_days:
        return int(kb_review_days)
    return int(getattr(_s, "REVIEW_INTERVAL_DAYS", 90))


async def _max_item_classification(db: AsyncSession, kb_id: uuid.UUID) -> str | None:
    """查询 KB 内密级最高的条目的密级（无条目返回 None）。

    用于 KB 下调 default_classification / max_classification 前的前置校验。
    """
    _cls_order = case(
        {"public": 0, "internal": 1, "confidential": 2, "secret": 3},
        value=KnowledgeItem.classification,
        else_=1,
    )
    result = await db.execute(
        select(KnowledgeItem.classification)
        .where(KnowledgeItem.kb_id == kb_id)
        .order_by(_cls_order.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _get_or_create_classification_downgrade_request(
    item_id: uuid.UUID,
    current_user: dict,
    db: AsyncSession,
    old_cls: str,
    target_cls: str,
) -> ApprovalRequest:
    """获取或创建密级降级审批请求（M1）

    复用同知识条目下当前用户发起的 pending 的 knowledge_item 审批请求，
    在其 auto_check_result 中标记 classification_downgrade；无则新建。
    审批通过分支（approval.py approve_request）据此更新条目密级并触发重新向量化。
    """
    existing = await db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == item_id,
            ApprovalRequest.request_type == "knowledge_item",
            ApprovalRequest.status == "pending",
            ApprovalRequest.submitter_id == uuid.UUID(current_user["user_id"]),
        ).limit(1)
    )
    approval_req = existing.scalar_one_or_none()
    if approval_req is not None:
        _acr = dict(approval_req.auto_check_result or {})
        _acr.update({
            "classification_downgrade": True,
            "classification_from": old_cls,
            "target_classification": target_cls,
        })
        approval_req.auto_check_result = _acr
        approval_req.updated_at = datetime.utcnow()
        await db.flush()
        return approval_req

    wf_result = await db.execute(
        select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1)
    )
    workflow = wf_result.scalar_one_or_none()
    approval_req = ApprovalRequest(
        workflow_id=workflow.id if workflow else None,
        knowledge_id=item_id,
        submitter_id=uuid.UUID(current_user["user_id"]),
        status="pending",
        current_step=0,
        request_type="knowledge_item",
        auto_check_result={
            "passed": True,
            "issues": [],
            "classification_downgrade": True,
            "classification_from": old_cls,
            "target_classification": target_cls,
        },
    )
    db.add(approval_req)
    await db.flush()
    return approval_req


# ==================== 知识库 CRUD ====================

async def _resolve_department_id(db: AsyncSession, value) -> uuid.UUID | None:
    """解析并校验知识库所属部门 id。

    - 传 None / 空串 → 返回 None（表示未分配部门）
    - 非空值必须是存在的部门，否则 400「部门不存在」
    """
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        dept_id = uuid.UUID(str(value))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="部门不存在")
    exists = (await db.execute(select(Department.id).where(Department.id == dept_id))).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=400, detail="部门不存在")
    return dept_id


@router.get("/departments", response_model=ApiResponse)
async def list_knowledge_departments(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """治理整改 Task 6：轻量部门列表（知识管理员下拉用，免 user:manage 高权限）

    返回当前用户可用的部门（id/name/sort_order），供知识库「所属部门」下拉与筛选。
    部门组织为全局共享（department 表无租户归属，见 admin.list_departments），
    此处不依赖 `user:manage`/`tenant:user:manage` 权限，仅需登录即可。
    返回格式与前端已兼容：{ items: [{id, name, sort_order}] }（另含 parent_id/leader_id 便于回退展示）。
    """
    rows = (await db.execute(
        select(Department).order_by(Department.sort_order, Department.name)
    )).scalars().all()
    items = [
        {
            "id": str(d.id),
            "name": d.name,
            "sort_order": d.sort_order,
            "parent_id": str(d.parent_id) if d.parent_id else None,
            "leader_id": str(d.leader_id) if d.leader_id else None,
        }
        for d in rows
    ]
    return ApiResponse(data={"items": items, "tenant_scoped": False})


@router.get("/bases", response_model=ApiResponse)
async def list_knowledge_bases(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = None,
    department_id: str | None = Query(None, description="按所属部门筛选；传 unassigned 表示未分配部门"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识库列表"""
    creator = aliased(User)
    query = select(
        KnowledgeBase,
        creator.username.label("created_by_username"),
        creator.display_name.label("created_by_display"),
        Department.name.label("department_name"),
    ).outerjoin(creator, KnowledgeBase.created_by == creator.id).outerjoin(
        Department, KnowledgeBase.department_id == Department.id
    )
    if status:
        query = query.where(KnowledgeBase.status == status)

    count_query = select(func.count()).select_from(KnowledgeBase)
    if status:
        count_query = count_query.where(KnowledgeBase.status == status)

    # 部门筛选：unassigned → 未分配部门；其余按部门 id 精确匹配
    if department_id == "unassigned":
        query = query.where(KnowledgeBase.department_id.is_(None))
        count_query = count_query.where(KnowledgeBase.department_id.is_(None))
    elif department_id:
        try:
            dept_id = uuid.UUID(department_id)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="部门 ID 无效")
        query = query.where(KnowledgeBase.department_id == dept_id)
        count_query = count_query.where(KnowledgeBase.department_id == dept_id)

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
            "department_id": str(kb.department_id) if kb.department_id else None,
            "department_name": row.department_name,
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
    # 所属部门校验（可选）
    department_id = await _resolve_department_id(db, data.department_id)
    kb = KnowledgeBase(
        tenant_id=uuid.UUID(current_user["tenant_id"]),
        name=data.name,
        description=data.description,
        category=data.category,
        chunk_strategy=data.chunk_strategy,
        embedding_model=data.embedding_model,
        default_classification=data.default_classification or "internal",
        # M1: 密级上限，未显式指定时取默认密级
        max_classification=data.max_classification or data.default_classification or "internal",
        department_id=department_id,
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
    result = await db.execute(
        select(KnowledgeBase, Department.name.label("department_name"))
        .outerjoin(Department, KnowledgeBase.department_id == Department.id)
        .where(KnowledgeBase.id == kb_id)
    )
    row = result.first()
    if not row:
        raise HTTPException(status_code=404, detail="知识库不存在")
    kb = row[0]
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)
    payload = KnowledgeBaseResponse.model_validate(kb).model_dump(mode="json")
    # 部门名来自 join 结果，非模型字段，需显式回填
    payload["department_name"] = row.department_name
    return ApiResponse(data=payload)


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
    # 模块 A：所有更新均需 KB 管理员权限（权限收紧：不再仅限策略字段，普通成员/editor 一律 403）
    await _check_kb_admin(db, kb_id, current_user)

    update_data = data.model_dump(exclude_unset=True)
    # 所属部门：显式传 null 表示清空，传非空值须校验部门存在
    if "department_id" in update_data:
        update_data["department_id"] = await _resolve_department_id(db, update_data["department_id"])
    # 密级策略字段与审批策略字段：管理员校验已上移为全量更新前置，此处仅保留缓存失效/审计
    _POLICY_FIELDS = {
        "default_classification",
        "max_classification",
        "allow_confidential_preview",
        "allow_confidential_download",
        "allow_secret_preview",
        "allow_secret_download",
        "approver_source",
        "approver_group_id",
        "secret_required_approvals",
        # M8: 库级复核周期覆盖（仅管理员可改）
        "review_interval_days",
    }

    # M2: 审批策略取值校验
    if "approver_source" in update_data and update_data["approver_source"] not in (
        "kb_admins", "global_approvers", "custom_group",
    ):
        raise HTTPException(status_code=400, detail="无效的审批人来源")
    if "secret_required_approvals" in update_data:
        _req = update_data["secret_required_approvals"]
        if _req is not None and (_req < 1 or _req > 5):
            raise HTTPException(status_code=400, detail="绝密复核人数须在 1-5 之间")

    # M1: 下调 default_classification / max_classification 前，须确认库内不存在更高密级条目
    for _field in ("default_classification", "max_classification"):
        if _field in update_data and update_data[_field] is not None:
            _new_cls = update_data[_field]
            if _new_cls not in ("public", "internal", "confidential", "secret"):
                raise HTTPException(status_code=400, detail="无效的密级取值")
            _old_cls = getattr(kb, _field) or "internal"
            if cls_level(_new_cls) < cls_level(_old_cls):
                _max_item_cls = await _max_item_classification(db, kb_id)
                if _max_item_cls and cls_level(_max_item_cls) > cls_level(_new_cls):
                    raise HTTPException(
                        status_code=400,
                        detail=f"知识库内存在密级为 {_max_item_cls} 的条目，无法下调密级上限，请先处理更高密级条目",
                    )

    for key, value in update_data.items():
        setattr(kb, key, value)
    # M6: KB 密级策略/上限变更后，批量失效该 KB 全部成员的访问缓存
    if update_data.keys() & _POLICY_FIELDS:
        from app.services.permission_cache import invalidate_kb_members_access
        await invalidate_kb_members_access(db, kb_id)
    # M2: 审批策略（双人复核）配置变更落审计（失败静默，不阻断业务）
    _m2_fields = {"approver_source", "approver_group_id", "secret_required_approvals"}
    if update_data.keys() & _m2_fields:
        try:
            from app.services.audit_classification import audit_classification_event
            await audit_classification_event(
                action="approval_policy_change",
                user_id=current_user.get("user_id"),
                tenant_id=kb.tenant_id,
                resource_type="knowledge_base",
                resource_id=kb.id,
                detail={
                    "kb_id": str(kb.id),
                    "changed": {
                        k: (str(update_data[k]) if update_data[k] is not None else None)
                        for k in sorted(update_data.keys() & _m2_fields)
                    },
                },
                session=db,
            )
        except Exception:
            pass  # 审计失败静默
    await db.flush()
    return ApiResponse(message="知识库更新成功")


@router.delete("/bases/{kb_id}", response_model=ApiResponse)
async def delete_knowledge_base(
    kb_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除知识库（权限收紧 + 高密级删除审批）

    - 权限：仅 KB 管理员（kb_admin）或全局 admin/super_admin 可删除（原为租户可见即可删）。
    - 高密级 KB（max_classification 为 confidential/secret，或开启 allow_secret_preview/download）
      删除需走 kb_deletion 审批流：创建 ApprovalRequest 并将 KB 置为 pending_deletion，
      审批通过后由 approval 模块物理删除。
    - 非高密级 KB 直接物理删除（含条目/QA/切片/向量/审批/成员等关联数据）。
    """
    kb = await _check_kb_admin(db, kb_id, current_user)

    # 高密级 KB：创建 kb_deletion 审批请求（参照 knowledge_deletion 创建模式）
    high_classification = (
        (kb.max_classification or "internal") in ("confidential", "secret")
        or bool(kb.allow_secret_preview)
        or bool(kb.allow_secret_download)
    )
    if high_classification:
        # 检查是否已存在 pending 的 kb_deletion 审批请求
        existing_req = await db.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.kb_id == kb_id,
                ApprovalRequest.request_type == "kb_deletion",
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
                kb_id=kb_id,
                knowledge_id=None,  # 知识库级删除，无具体条目关联
                submitter_id=uuid.UUID(current_user["user_id"]),
                status="pending",
                current_step=0,
                request_type="kb_deletion",
                auto_check_result={"passed": True, "issues": [], "kb_id": str(kb_id), "kb_name": kb.name},
            )
            db.add(deletion_req)
            await db.flush()

        kb.status = "pending_deletion"
        _write_delete_audit(
            db,
            user_id=current_user.get("user_id"),
            tenant_id=kb.tenant_id,
            action="knowledge_base.deletion_requested",
            resource_type="knowledge_base",
            resource_id=kb.id,
            detail={"kb_id": str(kb.id), "kb_name": kb.name, "approval_request_id": str(deletion_req.id)},
        )
        await db.flush()
        return ApiResponse(
            message="该知识库密级较高，删除请求已提交审批",
            data={"approval_request_id": str(deletion_req.id), "needs_approval": True},
        )

    # 非高密级：直接物理删除（清理条目/QA/切片/向量/审批/成员等关联数据）
    await _physically_delete_knowledge_base(db, kb_id)
    _write_delete_audit(
        db,
        user_id=current_user.get("user_id"),
        tenant_id=kb.tenant_id,
        action="knowledge_base.deleted",
        resource_type="knowledge_base",
        resource_id=kb_id,
        detail={"kb_id": str(kb_id), "kb_name": kb.name},
    )
    await db.flush()
    return ApiResponse(message="知识库已删除")


async def _physically_delete_item(db: AsyncSession, item: KnowledgeItem) -> None:
    """物理删除单个知识条目及其全部关联数据（QA/切片/向量/审批请求/图谱节点）

    供 delete_knowledge_item 直接删除与知识库物理删除（_physically_delete_knowledge_base）复用。
    关联清理顺序：先删 QA 对（关联 document_chunks）→ 切片并异步清理 Milvus/ES 向量 →
    审批请求及其子表（ApprovalRecord/ApprovalAssignee/ApprovalNotification）→ 条目本身。
    """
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
            from app.core.config import settings as _del_settings
            from app.rag.es_client import delete_chunks_from_es
            from app.rag.milvus_client import delete_chunks_from_milvus
            # M3: 按条目密级路由删除（secret + 物理隔离开启 → secret collection/index）
            if _del_settings.SECRET_PHYSICAL_ISOLATION and (item.classification or "") == "secret":
                delete_chunks_from_milvus(chunk_ids, collection=_del_settings.MILVUS_COLLECTION_SECRET)
                delete_chunks_from_es(chunk_ids, index=_del_settings.ES_INDEX_SECRET)
            else:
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


async def _physically_delete_knowledge_base(db: AsyncSession, kb_id: uuid.UUID) -> None:
    """物理删除知识库及其全部关联数据（条目/QA/切片/向量/审批请求/成员/组绑定）

    供 delete_knowledge_base 直接删除与 kb_deletion 审批通过分支（approval.py）调用。
    先逐条目清理（_physically_delete_item），再清理 KB 级审批请求（kb_deletion）及其子表，
    最后删除成员/组绑定与知识库本身。
    """
    # 1) 逐条目物理删除（含各自 QA/切片/向量/审批请求清理）
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.kb_id == kb_id))
    for item in item_result.scalars().all():
        await _physically_delete_item(db, item)

    # 2) 删除 KB 级审批请求（kb_deletion）及其子表记录（FK -> approval_requests.id）
    kb_req_result = await db.execute(
        select(ApprovalRequest.id).where(ApprovalRequest.kb_id == kb_id)
    )
    kb_req_ids = [row[0] for row in kb_req_result.all()]
    if kb_req_ids:
        from app.models.approval import ApprovalAssignee, ApprovalNotification, ApprovalRecord
        await db.execute(delete(ApprovalRecord).where(ApprovalRecord.request_id.in_(kb_req_ids)))
        await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id.in_(kb_req_ids)))
        await db.execute(delete(ApprovalNotification).where(ApprovalNotification.request_id.in_(kb_req_ids)))
        await db.execute(delete(ApprovalRequest).where(ApprovalRequest.kb_id == kb_id))

    # 3) 成员/部门-责任岗组绑定（DB 层 ondelete=CASCADE 兜底，显式删除兼容 SQLite 测试环境）
    await db.execute(delete(KnowledgeBaseMember).where(KnowledgeBaseMember.kb_id == kb_id))
    await db.execute(delete(KnowledgeGroupBase).where(KnowledgeGroupBase.kb_id == kb_id))

    # 4) 删除知识库本体
    kb = (await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))).scalar_one_or_none()
    if kb is not None:
        await db.delete(kb)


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
        # 权限隔离强化：随查询带出 KB 密级直访策略，用于列表 content 按用户权限脱敏
        KnowledgeBase.allow_confidential_preview.label("kb_allow_confidential_preview"),
        KnowledgeBase.allow_secret_preview.label("kb_allow_secret_preview"),
    ).outerjoin(creator, KnowledgeItem.created_by == creator.id
    ).outerjoin(updater, KnowledgeItem.updated_by == updater.id
    ).outerjoin(approver, KnowledgeItem.approved_by == approver.id
    ).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)

    count_base = select(func.count()).select_from(KnowledgeItem).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    # Task7: 前台列表隐藏软删条目
    query = query.where(KnowledgeItem.deleted_at.is_(None))
    count_base = count_base.where(KnowledgeItem.deleted_at.is_(None))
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

        # 权限隔离强化：confidential/secret 条目全文 content 仅对具备权限的用户返回；
        # 无权限用户 content 置空 + permission_denied=True（admin/super_admin 全量可见）
        item_classification = item.classification or "internal"
        item_content = item.content
        content_denied = False
        if current_user.get("role") not in _GLOBAL_ADMIN_ROLES and item_classification in ("confidential", "secret"):
            member = await _check_kb_member(db, item.kb_id, current_user)
            policy_allows = (
                row.kb_allow_confidential_preview if item_classification == "confidential"
                else row.kb_allow_secret_preview
            )
            if member is None or (member.role != "kb_admin" and not policy_allows):
                item_content = ""
                content_denied = True

        items.append({
            "id": str(item.id),
            "kb_id": str(item.kb_id),
            "kb_name": row.kb_name,
            "title": item.title,
            "content": item_content,
            "permission_denied": content_denied,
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
            # M8: 责任岗与复核状态（needs_review 供前端复核状态列展示）
            "owner_group_id": str(item.owner_group_id) if item.owner_group_id else None,
            "review_interval_days": item.review_interval_days,
            "next_review_at": to_utc_iso(item.next_review_at),
            "needs_review": bool((item.extra_meta or {}).get("needs_review")),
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

    # M1: 条目密级不得超过 KB 密级上限
    from app.core.config import settings as _m9_settings
    _item_cls = data.classification or kb.default_classification or "internal"
    # M9: 未显式指定密级 + AUTO_CLASSIFY_ENABLED → AI 辅助定级
    # （高置信度自动采用并落审计 classification_suggested；低置信度强制人工确认密级）
    _classify_suggestion = None
    if not data.classification and _m9_settings.AUTO_CLASSIFY_ENABLED:
        from app.services.classifier import classify_with_enhancement
        _classify_suggestion = await classify_with_enhancement(data.content or "", title=data.title)
        if _classify_suggestion["low_confidence"]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"建议密级置信度低（{_classify_suggestion['confidence']:.0%}），"
                    "请人工确认密级后重试"
                ),
            )
        _item_cls = _classify_suggestion["classification"]
    if _item_cls not in ("public", "internal", "confidential", "secret"):
        raise HTTPException(status_code=400, detail="无效的密级取值")
    _assert_classification_within_limit(kb, _item_cls)
    # M8: 密级条目必须指定维护责任人组（owner_group_id）
    _assert_owner_group_required(_item_cls, data.owner_group_id)
    # M8: owner_group_id 存在性校验
    if data.owner_group_id is not None:
        _grp = await db.execute(
            select(KnowledgeGroup.id).where(KnowledgeGroup.id == data.owner_group_id)
        )
        if _grp.scalar_one_or_none() is None:
            raise HTTPException(status_code=400, detail="维护责任人组不存在")

    # M8: 复核周期解析——条目配置 > 库配置 > 全局 REVIEW_INTERVAL_DAYS
    _review_days = _effective_review_interval_days(data.review_interval_days, kb.review_interval_days)
    _next_review_at = None
    if _item_cls in ("confidential", "secret"):
        _next_review_at = datetime.utcnow() + timedelta(days=_review_days)

    item = KnowledgeItem(
        kb_id=data.kb_id,
        title=data.title,
        content=data.content,
        content_type=data.content_type or "manual",
        tags=data.tags,
        extra_meta=data.extra_meta,
        classification=_item_cls,
        # P0-02: 创建时支持设置生效/失效时间（UTC）
        effective_at=_normalize_utc_naive(data.effective_at),
        expire_at=_normalize_utc_naive(data.expire_at),
        # M8: 维护责任人组 + 复核周期
        owner_group_id=data.owner_group_id,
        review_interval_days=data.review_interval_days,
        next_review_at=_next_review_at,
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

    # M9: AI 辅助定级落审计（action=classification_suggested，detail 含建议/置信度/原因/确认标记）
    if _classify_suggestion is not None:
        await _audit_classification_suggested(
            current_user=current_user,
            tenant_id=kb.tenant_id,
            resource_id=item.id,
            suggestion=_classify_suggestion,
        )

    _resp_data: dict = {"id": str(item.id), "run_id": run_id}
    if _classify_suggestion is not None:
        # 建议密级透出给前端展示（含置信度/原因）
        _resp_data["classification_suggestion"] = _classify_suggestion
    return ApiResponse(
        message="知识条目创建成功",
        data=_resp_data,
    )


@router.get("/items/{item_id}", response_model=ApiResponse)
async def get_knowledge_item(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识条目详情"""
    result = await db.execute(
        select(KnowledgeItem).where(
            KnowledgeItem.id == item_id,
            # Task7: 前台详情隐藏软删条目
            KnowledgeItem.deleted_at.is_(None),
        )
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    item_dict = KnowledgeItemResponse.model_validate(item).model_dump(mode="json")
    # M8: 复核状态从 extra_meta 读取（model_validate 无法自动提取 JSON 内标记）
    item_dict["needs_review"] = bool((item.extra_meta or {}).get("needs_review"))
    return ApiResponse(data=item_dict)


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
    # M8: 维护责任人组成员默认具备该条目编辑权（OWNER_EDIT_BY_DEFAULT=True），
    #     成员资格与 KB 成员关系解耦（责任人无需是 KB 成员）
    from app.core.config import settings as _m8_settings
    _owner_ok = False
    if _m8_settings.OWNER_EDIT_BY_DEFAULT:
        _owner_ok = await _is_owner_group_member(
            db, item.owner_group_id, uuid.UUID(current_user["user_id"])
        )
    member = await _check_kb_member(db, item.kb_id, current_user)
    if (member is None or member.role not in ("kb_admin", "kb_editor")) and not _owner_ok:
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

    # M1: 密级变更校验——提升不得超过 KB 密级上限（AUTO_ESCALATE_KB 可自动升级）；
    #     降级须走审批流（不直接修改条目密级，审批通过后生效）
    _old_cls = item.classification or "internal"
    if "classification" in update_data and update_data["classification"] is not None:
        _new_cls = update_data["classification"]
        if _new_cls not in ("public", "internal", "confidential", "secret"):
            raise HTTPException(status_code=400, detail="无效的密级取值")
        if _new_cls != _old_cls:
            if cls_gt(_new_cls, _old_cls):
                # M8: 升级到机密/绝密必须已有维护责任人组（新值优先，回退现有）
                _assert_owner_group_required(
                    _new_cls, data.owner_group_id if "owner_group_id" in update_data else item.owner_group_id
                )
                # 密级提升：不得超过 KB 密级上限
                if cls_gt(_new_cls, kb.max_classification or "internal"):
                    from app.core.config import settings
                    if settings.AUTO_ESCALATE_KB:
                        # 自动升级 KB 密级上限并落审计
                        _old_max = kb.max_classification or "internal"
                        kb.max_classification = _new_cls
                        try:
                            from app.core.data_security import data_security
                            await data_security.audit_log_async(
                                operator_id=current_user.get("user_id"),
                                action="kb.max_classification.auto_escalate",
                                resource_type="knowledge_base",
                                resource_id=str(kb.id),
                                detail={
                                    "from": _old_max,
                                    "to": _new_cls,
                                    "item_id": str(item.id),
                                    "trigger": "item_classification_escalate",
                                },
                                session=db,
                            )
                        except Exception as e:  # noqa: BLE001
                            logger.warning(f"自动升级 KB 密级上限审计失败: {e}")
                    else:
                        raise HTTPException(
                            status_code=400,
                            detail="条目密级超过知识库密级上限，请先升级知识库密级上限",
                        )
            else:
                # 密级降级：走审批流（复用/新建审批请求，标记 classification_downgrade）
                approval_req = await _get_or_create_classification_downgrade_request(
                    item.id, current_user, db, _old_cls, _new_cls
                )
                update_data.pop("classification")
                await db.flush()
                return ApiResponse(
                    message="密级降级需走审批流程，已提交审批，审批通过后生效",
                    data={
                        "id": str(item.id),
                        "approval_request_id": str(approval_req.id),
                        "classification_downgrade": True,
                    },
                )

    # M8: owner_group_id 更新校验（存在性）；复核周期变更时同步刷新 next_review_at
    if "owner_group_id" in update_data:
        if update_data["owner_group_id"] is not None:
            _grp = await db.execute(
                select(KnowledgeGroup.id).where(KnowledgeGroup.id == update_data["owner_group_id"])
            )
            if _grp.scalar_one_or_none() is None:
                raise HTTPException(status_code=400, detail="维护责任人组不存在")
        # 责任岗变更需 KB 管理员权限（避免成员自行改挂责任岗）
        if update_data["owner_group_id"] != item.owner_group_id and (
            member is None or member.role != "kb_admin"
        ):
            raise HTTPException(status_code=403, detail="修改维护责任人组需要知识库管理员权限")
    _cls_after = update_data.get("classification") if "classification" in update_data and update_data["classification"] else _old_cls
    if (
        "review_interval_days" in update_data
        and update_data["review_interval_days"] is not None
        and _cls_after in ("confidential", "secret")
    ):
        item.next_review_at = datetime.utcnow() + timedelta(
            days=_effective_review_interval_days(update_data["review_interval_days"], kb.review_interval_days)
        )
    elif (
        "owner_group_id" in update_data
        and update_data["owner_group_id"] != item.owner_group_id
        and _cls_after in ("confidential", "secret")
    ):
        # 更换责任人后重新计时复核周期
        item.next_review_at = datetime.utcnow() + timedelta(
            days=_effective_review_interval_days(item.review_interval_days, kb.review_interval_days)
        )

    for key, value in update_data.items():
        setattr(item, key, value)
    # M7: 密级变更生效路径埋点（M1 校验已过，此处为生效后；仅实际变化时记录）
    if (
        "classification" in update_data
        and update_data["classification"] is not None
        and update_data["classification"] != _old_cls
    ):
        from app.services.audit_classification import audit_classification_event
        await audit_classification_event(
            action="classification_change",
            user_id=current_user.get("user_id"),
            tenant_id=kb.tenant_id,
            resource_type="knowledge_item",
            resource_id=item.id,
            detail={
                "old_classification": _old_cls,
                "new_classification": update_data["classification"],
                "kb_id": str(item.kb_id),
                "item_id": str(item.id),
                "via": "direct_update",
                "approved": False,
            },
        )
    # M6: 条目密级变更生效后，失效该 KB 全部成员访问缓存，并吊销该条目旧 active 访问令牌
    if "classification" in update_data and update_data["classification"] is not None:
        from app.services.permission_cache import (
            invalidate_kb_members_access,
            revoke_item_access_tokens,
        )
        await invalidate_kb_members_access(db, item.kb_id)
        await revoke_item_access_tokens(db, item.id)
    # 三写一致性：content 变化时清空内容哈希，触发下次向量化重算
    # （content_hash=None → embed 时 vector_hash != content_hash 必然执行）
    _content_changed = "content" in update_data and update_data["content"] != old_version.content
    if _content_changed:
        item.content_hash = None
        # M8: 内容变更 → 触发重向量化（异步，哈希比对幂等）+ 失效该 KB 成员访问缓存 + 审计 item_edit
        try:
            from app.workers.embedding_task import embed_chunks_task
            embed_chunks_task.delay(str(item.id))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"M8: 触发重向量化失败（不阻塞编辑）: {e}")
        from app.services.permission_cache import invalidate_kb_members_access
        await invalidate_kb_members_access(db, item.kb_id)
        from app.services.audit_classification import audit_classification_event
        await audit_classification_event(
            action="item_edit",
            user_id=current_user.get("user_id"),
            tenant_id=kb.tenant_id,
            resource_type="knowledge_item",
            resource_id=item.id,
            detail={
                "kb_id": str(item.kb_id),
                "item_id": str(item.id),
                "version": item.version + 1,
                "content_changed": True,
                "via": "direct_update",
            },
            session=db,
        )
    # M8: 密级变更生效后提示重新定级（返回提示字段；并刷新复核时间，标记解除）
    _cls_changed = (
        "classification" in update_data
        and update_data["classification"] is not None
        and update_data["classification"] != _old_cls
    )
    _reclassify_hint = None
    if _cls_changed:
        _meta = dict(item.extra_meta or {})
        _meta.pop("needs_review", None)
        item.extra_meta = _meta
        _reclassify_hint = "密级已变更，请维护责任人复核条目密级并完成复核"
    item.version += 1
    item.updated_by = uuid.UUID(current_user["user_id"])
    await db.flush()
    return ApiResponse(
        message="知识条目更新成功",
        data={
            "id": str(item.id),
            "version": item.version,
            # M8: 密级变更提示字段（前端可据此引导重新定级）
            "reclassification_hint": _reclassify_hint,
            "needs_review": bool((item.extra_meta or {}).get("needs_review")),
        },
    )


@router.put("/items/{item_id}/renew", response_model=ApiResponse)
async def renew_knowledge_item(
    item_id: uuid.UUID,
    body: RenewRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """治理整改 Task 11：知识条目续期（双线共用语义之文档线）

    - 校验 new_expire_at > now，否则 400；
    - 受 doc_lifecycle 规则 max_valid_days / max_review_interval_days 上限约束（无规则不强制）；
    - 机密/绝密（confidential/secret）条目续期须已有通过的审批（先审批再续期）；
    - 已归档/下线（lifecycle_stage=retired）不可直接续期，提示先取消下线/撤档；
    - 写回 effective_at/expire_at + next_review_at，清 lifecycle_expired/lifecycle_skip_reason，
      置 vector_hash=None（中断向量态，触发生效补索引），并写审计 lifecycle_renew（含 before/after/reason）。
    """
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    if not body.reason or not body.reason.strip():
        raise HTTPException(status_code=400, detail="续期原因必填")
    new_expire_at = _normalize_utc_naive(body.new_expire_at)
    now = datetime.utcnow()
    if new_expire_at <= now:
        raise HTTPException(status_code=400, detail="新的失效时间必须晚于当前时间")

    # 归档/下线态不可直接续期
    if (item.lifecycle_stage or "admission").strip().lower() in ("retired", "archived"):
        raise HTTPException(status_code=400, detail="已归档/下线条目不可直接续期，请先取消下线/撤档")

    # 机密/绝密：须先有已通过审批
    cls = item.classification or "internal"
    if cls in ("confidential", "secret"):
        approved_count = (await db.execute(
            select(func.count()).select_from(ApprovalRequest).where(
                ApprovalRequest.knowledge_id == item.id,
                ApprovalRequest.status == "approved",
            )
        )).scalar()
        if not approved_count:
            raise HTTPException(
                status_code=400,
                detail="机密/绝密条目续期需先完成审批，请先发起并完成审批后再续期",
            )

    # effective_at 回填（缺省沿用当前）
    new_effective = _normalize_utc_naive(body.effective_at) if body.effective_at is not None else (
        item.effective_at
    )
    if new_effective is not None and new_effective >= new_expire_at:
        raise HTTPException(status_code=400, detail="生效时间必须早于新的失效时间")

    # doc_lifecycle 规则上限约束（无规则不强制）
    from app.services.document_lifecycle import load_doc_lifecycle_rules
    rules = load_doc_lifecycle_rules(db, kb.tenant_id)
    # 模拟校验对象
    from types import SimpleNamespace
    sim = SimpleNamespace(
        id=item.id, title=item.title, content_type=item.content_type, tags=item.tags,
        effective_at=new_effective, expire_at=new_expire_at,
        review_interval_days=body.review_interval_days, lifecycle_stage=item.lifecycle_stage,
    )
    from app.services.document_lifecycle import check_lifecycle_rule_violations
    violations = check_lifecycle_rule_violations([sim], rules)
    if violations:
        raise HTTPException(status_code=400, detail=violations[0]["reason"])

    before_val = {
        "effective_at": item.effective_at.isoformat() if item.effective_at else None,
        "expire_at": item.expire_at.isoformat() if item.expire_at else None,
        "next_review_at": item.next_review_at.isoformat() if item.next_review_at else None,
        "lifecycle_stage": item.lifecycle_stage,
    }

    item.effective_at = new_effective
    item.expire_at = new_expire_at
    # 重置复核周期：提供则刷新 next_review_at；否则清空（续期后重新排期）
    if body.review_interval_days:
        if body.review_interval_days > (kb.review_interval_days or body.review_interval_days):
            pass  # 域名允许自定义（KB 级为缺省值，不作为硬性上限）
        item.review_interval_days = body.review_interval_days
        item.next_review_at = now + timedelta(days=max(1, body.review_interval_days))
    else:
        item.next_review_at = None
    # 清过期/跳过标记 + 中断向量态（vector_hash=None → 生效补索引重新向量化）
    meta = dict(item.extra_meta or {})
    meta.pop("lifecycle_expired", None)
    meta.pop("lifecycle_expired_at", None)
    meta.pop("lifecycle_skip_reason", None)
    item.extra_meta = meta
    item.vector_hash = None
    # 生命周期阶段：过期的恢复到发布态；其余保持不变（仅当过期时流转）
    current_stage = (item.lifecycle_stage or "admission").strip().lower()
    if current_stage in ("expired", "archived"):
        from app.services.document_lifecycle import transition_stage, STAGE_PUBLISHED
        try:
            transition_stage(item, STAGE_PUBLISHED, actor_id=current_user.get("user_id"), db=db)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[renew] 续期后阶段流转失败（保留原阶段）item={item.id}: {e}")
    item.updated_by = uuid.UUID(current_user["user_id"])

    # 审计 lifecycle_renew（含 before/after/reason）
    from app.models.analytics import AuditLog
    db.add(AuditLog(
        user_id=uuid.UUID(current_user["user_id"]),
        tenant_id=kb.tenant_id,
        action="lifecycle_renew",
        resource_type="knowledge_item",
        resource_id=item.id,
        detail={
            "reason": body.reason,
            "kb_id": str(item.kb_id),
            "renewed_at": now.isoformat(),
        },
        before_value={**before_val, "lifecycle_stage": item.lifecycle_stage},
        after_value={
            "effective_at": new_effective.isoformat() if new_effective else None,
            "expire_at": new_expire_at.isoformat(),
            "next_review_at": item.next_review_at.isoformat() if item.next_review_at else None,
            "lifecycle_stage": item.lifecycle_stage,
        },
    ))
    await db.commit()
    return ApiResponse(
        message="续期成功",
        data={
            "id": str(item.id),
            "effective_at": new_effective.isoformat() if new_effective else None,
            "expire_at": new_expire_at.isoformat(),
            "lifecycle_stage": item.lifecycle_stage,
        },
    )


@router.delete("/items/{item_id}", response_model=ApiResponse)
async def delete_knowledge_item(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除知识条目

    已审批/已发布/索引态/激活态条目，或 confidential/secret 密级条目需走审批流程
    （knowledge_deletion 类型），其余状态可直接删除。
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

    # 已审批/已发布/索引态/激活态，或高密级条目删除需走审批流程
    if item.status in ("approved", "indexed", "published", "active") or (
        item.classification or ""
    ).lower() in ("confidential", "secret"):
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
        _write_delete_audit(
            db,
            user_id=current_user.get("user_id"),
            tenant_id=kb.tenant_id,
            action="knowledge_item.deletion_requested",
            resource_type="knowledge_item",
            resource_id=item.id,
            detail={"kb_id": str(item.kb_id), "title": item.title, "approval_request_id": str(deletion_req.id)},
        )
        return ApiResponse(
            message="该知识条目已审批通过或密级较高，删除请求已提交审批",
            data={"approval_request_id": str(deletion_req.id), "needs_approval": True},
        )

    # 其他状态直接删除（复用物理删除：先清理关联 QA/切片/向量/审批请求，避免外键冲突）
    await _physically_delete_item(db, item)
    _write_delete_audit(
        db,
        user_id=current_user.get("user_id"),
        tenant_id=kb.tenant_id,
        action="knowledge_item.deleted",
        resource_type="knowledge_item",
        resource_id=item.id,
        detail={"kb_id": str(item.kb_id), "title": item.title},
    )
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


async def _is_approval_flow_participant(
    db: AsyncSession, item_id: uuid.UUID, current_user: dict
) -> bool:
    """审批流预览豁免判定：该用户是该条目的审批提交人 或 当前步骤审批处理人/审批人池

    - submitter：该条目任一审批请求的提交人（任意状态——自己上传的文档，审批电子流内可预览）
    - 审批处理人：pending/partially_approved 请求的 current_assignee_id 或 approval_assignees 中
    （与 approval.py _check_approval_preview_permission 的 ②③ 分支语义一致，供文件端点复用）
    """
    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(func.count()).select_from(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == item_id,
            or_(
                ApprovalRequest.submitter_id == user_id,
                and_(
                    ApprovalRequest.status.in_(["pending", "partially_approved"]),
                    or_(
                        ApprovalRequest.current_assignee_id == user_id,
                        select(ApprovalAssignee.id).where(
                            ApprovalAssignee.request_id == ApprovalRequest.id,
                            ApprovalAssignee.user_id == user_id,
                        ).exists(),
                    ),
                ),
            ),
        )
    )
    return (result.scalar() or 0) > 0


@router.get("/items/{item_id}/file")
async def download_item_file(
    item_id: uuid.UUID,
    current_user: dict = Depends(_get_user_from_header_or_token),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
    token: str | None = Query(None),
):
    """Part A Task 2: 下载知识条目原文件
    - 鉴权双模式：Bearer header 优先，否则 ?token= 短期文件访问 token
    - 租户校验复用 _get_item_with_tenant_check（不存在/跨租户统一 404 不泄露）
    - 模块 A：机密/绝密文档需通过 _check_document_access_permission 校验
    - M4：命中 download 令牌后原子单次消费（防扩散）；secret 默认禁止下载
    - 返回 FileResponse，media_type 按 file_type 推断
    """
    # 复用 _get_item_with_tenant_check 完成加载 + 租户校验
    item = await _get_item_with_tenant_check(item_id, current_user, db)

    # 权限隔离强化：?token= 短期文件访问令牌须绑定目标条目（防"拿一个 token 下载任意文件"）。
    # token 携带 item_id 且不匹配 → 401；未携带 item_id 的旧/通用 token 仅签名校验，
    # 下方仍会执行条目级密级/KB 成员权限校验（含 submitter/审批人例外），不构成越权通道。
    if token:
        verify_file_access_token(token, expected_item_id=str(item_id))

    # M4: 绝密防扩散——secret 条目下载一律拒绝（审批人豁免路径同样拦截，仅允许预览）
    from app.core.config import settings as _settings
    if (item.classification or "internal") == "secret" and not _settings.SECRET_ALLOW_DOWNLOAD:
        raise HTTPException(status_code=403, detail="绝密文件仅允许预览")

    # M7: 通过 ?token= 短期文件访问令牌鉴权成功 → 记录 token_used（file_access）
    if token:
        from app.services.audit_classification import (
            audit_classification_event,
            build_token_detail,
        )
        await audit_classification_event(
            action="token_used",
            user_id=current_user.get("user_id"),
            tenant_id=current_user.get("tenant_id"),
            resource_type="knowledge_item",
            resource_id=item.id,
            detail=build_token_detail(
                token_behavior="file_access",
                classification=item.classification or "internal",
                kb_id=item.kb_id,
                item_id=item.id,
                access_type="file",
            ),
            ip_address=request.client.host if request and request.client else None,
        )

    # 审批流预览权限豁免：提交人/审批处理人（pending/partially_approved）预览该条目文件时跳过密级校验；
    # 其余用户必须通过 _check_document_access_permission（密级 + KB 成员 + 直访策略或有效临时令牌）
    is_flow_participant = await _is_approval_flow_participant(db, item_id, current_user)
    hit_token = None
    if is_flow_participant:
        # 审批人/提交人预览，跳过密级校验
        pass
    else:
        # 正常密级校验；命中临时令牌时返回令牌（M4: 由下方原子消费）
        kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
        kb = kb_result.scalar_one_or_none()
        if kb:
            hit_token = await _check_document_access_permission(db, item, kb, current_user, "download", request)

    # M4: 命中有效 download 令牌 → 原子单次消费（active → used）
    # 受影响行数为 0 说明已被并发消费（重复点击/多端同时下载），拒绝本次访问
    if hit_token is not None:
        consumed = await _consume_download_token(db, hit_token.id)
        if consumed == 0:
            raise HTTPException(status_code=403, detail="下载令牌已被使用，请重新申请")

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

    Returns: {"mode": "governance"|"legacy", "run_id": str|None, "task_id": str|None,
              "error": str|None}
    """
    from app.core.config import settings
    if settings.GOVERNANCE_ENABLE:
        from app.services.governance import dispatch_pipeline_publish
        dispatch = await dispatch_pipeline_publish(
            db, item_id, source_type="document",
            config={"rules_source": "db"},
            classification=classification,
            effective_at=effective_at,
            expire_at=expire_at,
            actor_id=actor_id,
        )
        run_id = dispatch.get("run_id")
        error = dispatch.get("error")
        result = {"mode": "governance", "run_id": run_id, "task_id": run_id}
        # 投递彻底失败：透出 error；并确保来源条目 extra_meta 带 dispatch_error 标记
        # （governance.dispatch_pipeline_publish 已写则此处幂等补充，未写时兜底同步）。
        if error:
            try:
                item = await db.get(KnowledgeItem, item_id)
                if item is not None:
                    from app.services.governance import _write_dispatch_error_meta
                    _write_dispatch_error_meta(item, error)
                    await db.merge(item)
                    try:
                        await db.commit()
                    except Exception:  # noqa: BLE001
                        pass
            except Exception as e:  # noqa: BLE001
                logger.warning("[governance] 透出 dispatch_error 标记失败 item_id={} : {}", item_id, e)
            result["error"] = error
        return result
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
    owner_group_id: str | None = Form(None, description="M8 维护责任人组 id（机密/绝密必填）"),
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
    from app.core.config import settings as _m9_settings
    _classification = classification or kb.default_classification or "internal"
    # M9: 未显式指定密级 + AUTO_CLASSIFY_ENABLED → AI 辅助定级（基于文件名/标题；
    #     高置信度自动采用并落审计 classification_suggested；低置信度强制人工确认密级）
    _classify_suggestion = None
    if not classification and _m9_settings.AUTO_CLASSIFY_ENABLED:
        from app.services.classifier import classify_with_enhancement
        _title_for_cls = os.path.splitext(file.filename)[0] if file.filename else ""
        _classify_suggestion = await classify_with_enhancement("", title=_title_for_cls)
        if _classify_suggestion["low_confidence"]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"建议密级置信度低（{_classify_suggestion['confidence']:.0%}），"
                    "请人工确认密级后重新上传"
                ),
            )
        _classification = _classify_suggestion["classification"]
    if _classification not in ("public", "internal", "confidential", "secret"):
        raise HTTPException(status_code=400, detail="无效的密级取值")
    # M1: 条目密级不得超过 KB 密级上限
    _assert_classification_within_limit(kb, _classification)
    # M8: 密级条目必须指定维护责任人组
    _owner_group_uuid = None
    if owner_group_id:
        try:
            _owner_group_uuid = uuid.UUID(owner_group_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="owner_group_id 格式无效")
    if _owner_group_uuid is not None:
        _grp = await db.execute(select(KnowledgeGroup.id).where(KnowledgeGroup.id == _owner_group_uuid))
        if _grp.scalar_one_or_none() is None:
            raise HTTPException(status_code=400, detail="维护责任人组不存在")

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

    # Task 9: 内容安全前置扫描——文本类文件可解码时扫描，命中敏感项即拒绝（二进制跳过）
    try:
        from app.services.content_scanner import scan_content

        _text_preview = None
        try:
            _text_preview = content_bytes.decode("utf-8")
        except (UnicodeDecodeError, AttributeError):
            _text_preview = None
        if _text_preview:
            _scan = scan_content(_text_preview)
            if _scan["rejected"]:
                logger.warning(
                    f"[knowledge.upload] 命中内容安全规则，拒绝上传: title='{file.filename}', hits={_scan['hits']}"
                )
                raise HTTPException(
                    status_code=400,
                    detail=f"内容命中安全扫描项，已拒绝上传：{'、'.join(_scan['hits'])}",
                )
    except HTTPException:
        raise
    except Exception as _e:  # noqa: BLE001 扫描异常不回抛，放行（仅记 warning）
        logger.warning(f"[knowledge.upload] 内容扫描异常，放行: {_e}")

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
        # M8: 覆盖上传——密级条目必须已有/新指定维护责任人组；传了新组则更新
        _eff_owner = _owner_group_uuid or existing_item.owner_group_id
        if _classification in ("confidential", "secret") and _eff_owner is None:
            raise HTTPException(status_code=400, detail="机密/绝密条目必须指定维护责任人组（owner_group_id）")
        if _owner_group_uuid is not None:
            existing_item.owner_group_id = _owner_group_uuid
        if _classification in ("confidential", "secret"):
            existing_item.next_review_at = datetime.utcnow() + timedelta(
                days=_effective_review_interval_days(existing_item.review_interval_days, kb.review_interval_days)
            )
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
        # 治理整改：指派初始化目标（修复「待审批不可见」——current_assignee_id 未回填）
        _init_target = None
        if existing_req:
            existing_req.current_step = 1
            existing_req.submitter_id = uuid.UUID(current_user["user_id"])
            existing_req.updated_at = datetime.utcnow()
            if _security_flag:
                _acr = dict(existing_req.auto_check_result or {})
                _acr["requires_security_review"] = True
                _acr["classification"] = _classification
                existing_req.auto_check_result = _acr
            _init_target = existing_req
        else:
            wf_result = await db.execute(select(ApprovalWorkflow).limit(1))
            workflow = wf_result.scalar_one_or_none()
            if workflow:
                _auto_check = {"passed": True, "issues": []}
                if _security_flag:
                    _auto_check["requires_security_review"] = True
                    _auto_check["classification"] = _classification
                _req = ApprovalRequest(
                    workflow_id=workflow.id,
                    knowledge_id=existing_item.id,
                    submitter_id=uuid.UUID(current_user["user_id"]),
                    status="pending",
                    current_step=1,
                    request_type="knowledge_item",
                    auto_check_result=_auto_check,
                )
                db.add(_req)
                _init_target = _req

        await db.flush()
        # 治理整改：创建/重置审批后回填 current_assignee_id + approval_assignees
        if _init_target is not None:
            from app.api.v1.approval import init_request_assignees
            await init_request_assignees(db, _init_target, kb.tenant_id)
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

        # M9: AI 辅助定级落审计（覆盖上传，confirmed=True 自动采用）
        if _classify_suggestion is not None:
            await _audit_classification_suggested(
                current_user=current_user,
                tenant_id=kb.tenant_id,
                resource_id=item_id,
                suggestion=_classify_suggestion,
            )

        _resp_data: dict = {
            "knowledge_item_id": str(item_id),
            "task_id": _dispatch.get("task_id"),
            "run_id": _dispatch.get("run_id"),
            "mode": _dispatch.get("mode"),
            "status": "pending",
            "is_overwrite": True,
            "new_version": existing_item.version,
        }
        if _classify_suggestion is not None:
            _resp_data["classification_suggestion"] = _classify_suggestion
        return ApiResponse(
            message=f"检测到同名文件，已覆盖并创建新版本 v{existing_item.version}，正在异步加工",
            data=_resp_data,
        )

    # 无同名条目：创建新条目
    item_id = uuid.uuid4()
    file_path = _build_upload_path(kb_id, item_id, ext)
    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content_bytes)

    # M8: 密级条目必须指定维护责任人组（新建）
    _assert_owner_group_required(_classification, _owner_group_uuid)
    _next_review_at = None
    if _classification in ("confidential", "secret"):
        _next_review_at = datetime.utcnow() + timedelta(
            days=_effective_review_interval_days(None, kb.review_interval_days)
        )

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
        # M8: 维护责任人组 + 首次复核时间
        owner_group_id=_owner_group_uuid,
        next_review_at=_next_review_at,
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
    approval_req = None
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

    # 治理整改：建审批后回填 current_assignee_id + approval_assignees（修复「待审批不可见」）
    if approval_req is not None:
        from app.api.v1.approval import init_request_assignees
        await init_request_assignees(db, approval_req, kb.tenant_id)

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

    # M9: AI 辅助定级落审计（新建上传，confirmed=True 自动采用）
    if _classify_suggestion is not None:
        await _audit_classification_suggested(
            current_user=current_user,
            tenant_id=kb.tenant_id,
            resource_id=item.id,
            suggestion=_classify_suggestion,
        )

    _resp_data: dict = {
        "knowledge_item_id": str(item.id),
        "task_id": _dispatch.get("task_id"),
        "run_id": _dispatch.get("run_id"),
        "mode": _dispatch.get("mode"),
        "status": "pending",
    }
    if _classify_suggestion is not None:
        _resp_data["classification_suggestion"] = _classify_suggestion
    return ApiResponse(
        message="文档已上传，正在异步加工",
        data=_resp_data,
    )


@router.post("/items/{item_id}/reupload", response_model=ApiResponse)
async def reupload_document(
    item_id: uuid.UUID,
    file: UploadFile = File(...),
    classification: str | None = Form(None, description="密级，为空时保持原有密级"),
    owner_group_id: str | None = Form(None, description="M8 维护责任人组 id（机密/绝密必填，为空时沿用原有责任岗）"),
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
    # M1: 条目密级不得超过 KB 密级上限
    _assert_classification_within_limit(kb, _classification)
    # M8: 密级条目必须已有/新指定维护责任人组（重新上传允许沿用原责任岗）
    _owner_group_uuid = None
    if owner_group_id:
        try:
            _owner_group_uuid = uuid.UUID(owner_group_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="owner_group_id 格式无效")
    if _owner_group_uuid is not None:
        _grp = await db.execute(select(KnowledgeGroup.id).where(KnowledgeGroup.id == _owner_group_uuid))
        if _grp.scalar_one_or_none() is None:
            raise HTTPException(status_code=400, detail="维护责任人组不存在")
    if _classification in ("confidential", "secret") and (_owner_group_uuid or item.owner_group_id) is None:
        raise HTTPException(status_code=400, detail="机密/绝密条目必须指定维护责任人组（owner_group_id）")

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
    if _owner_group_uuid is not None:
        item.owner_group_id = _owner_group_uuid
    if _classification in ("confidential", "secret"):
        item.next_review_at = datetime.utcnow() + timedelta(
            days=_effective_review_interval_days(item.review_interval_days, kb.review_interval_days)
        )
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


@router.post("/items/{item_id}/reprocess", response_model=ApiResponse)
async def reprocess_knowledge_item(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重新解析（重试）知识条目：按原文件重新派发解析/向量化链路

    - 用于解析/向量化失败（failed）或需重新加工的场景，不修改 item.status：
      重试成功后由治理流水线/向量化 worker 自动推进状态（parsed → indexed → approved）
    - 权限：该 KB 的 kb_admin / kb_editor（全局 admin 经 _check_kb_member 返回虚拟 kb_admin）
    """
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")

    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 权限校验：需要知识库编辑者或管理员权限
    member = await _check_kb_member(db, item.kb_id, current_user)
    if member is None or member.role not in ("kb_admin", "kb_editor"):
        raise HTTPException(status_code=403, detail="需要知识库编辑者或管理员权限才能重新解析")

    # 无原文件路径则无法重新解析
    if not item.file_path:
        raise HTTPException(status_code=400, detail="该条目无原文件路径，无法重新解析")

    ext = item.file_type or (item.file_path.rsplit(".", 1)[-1].lower() if "." in item.file_path else "")
    # 重新派发加工链路（治理模式 run_pipeline → publish；GOVERNANCE_ENABLE=false 回退旧路径）
    dispatch = await _dispatch_governance_or_legacy(
        db, item.id, item.file_path, ext,
        classification=item.classification,
        actor_id=str(current_user["user_id"]),
    )

    return ApiResponse(
        message="已重新派发解析链路，处理完成后状态将自动更新",
        data={
            "item_id": str(item.id),
            "mode": dispatch.get("mode"),
            "run_id": dispatch.get("run_id"),
            "task_id": dispatch.get("task_id"),
        },
    )


@router.post("/bases/{kb_id}/upload-batch", response_model=ApiResponse)
async def upload_documents_batch(
    kb_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    classification: str | None = Form(None, description="密级 public/internal/confidential/secret；为空时取 KB.default_classification"),
    owner_group_id: str | None = Form(None, description="M8 维护责任人组 id（机密/绝密必填，作用于本批次全部文件）"),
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
    # M1: 条目密级不得超过 KB 密级上限
    _assert_classification_within_limit(kb, _classification)
    # M8: 密级条目必须指定维护责任人组（本批次全部文件共用）
    _owner_group_uuid = None
    if owner_group_id:
        try:
            _owner_group_uuid = uuid.UUID(owner_group_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="owner_group_id 格式无效")
    if _owner_group_uuid is not None:
        _grp = await db.execute(select(KnowledgeGroup.id).where(KnowledgeGroup.id == _owner_group_uuid))
        if _grp.scalar_one_or_none() is None:
            raise HTTPException(status_code=400, detail="维护责任人组不存在")
    _assert_owner_group_required(_classification, _owner_group_uuid)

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

        # Task 9: 内容安全前置扫描——文本类文件可解码时扫描，命中敏感项即拒绝（二进制跳过）
        try:
            from app.services.content_scanner import scan_content

            _text_preview = None
            try:
                _text_preview = content_bytes.decode("utf-8")
            except (UnicodeDecodeError, AttributeError):
                _text_preview = None
            if _text_preview:
                _scan = scan_content(_text_preview)
                if _scan["rejected"]:
                    logger.warning(
                        f"[knowledge.upload_batch] 命中内容安全规则，拒绝上传: title='{file.filename}', hits={_scan['hits']}"
                    )
                    results.append({
                        "filename": file.filename,
                        "status": "error",
                        "error": f"内容命中安全扫描项，已拒绝上传：{'、'.join(_scan['hits'])}",
                    })
                    continue
        except Exception as _e:  # noqa: BLE001 扫描异常不回抛，放行（仅记 warning）
            logger.warning(f"[knowledge.upload_batch] 内容扫描异常，放行: {_e}")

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
            # M8: 覆盖上传——密级条目必须已有/新指定维护责任人组
            if _classification in ("confidential", "secret") and (_owner_group_uuid or existing_item.owner_group_id) is None:
                results.append({
                    "filename": file.filename,
                    "status": "error",
                    "error": "机密/绝密条目必须指定维护责任人组（owner_group_id）",
                })
                continue
            if _owner_group_uuid is not None:
                existing_item.owner_group_id = _owner_group_uuid
            if _classification in ("confidential", "secret"):
                existing_item.next_review_at = datetime.utcnow() + timedelta(
                    days=_effective_review_interval_days(existing_item.review_interval_days, kb.review_interval_days)
                )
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
            _next_review_at = None
            if _classification in ("confidential", "secret"):
                _next_review_at = datetime.utcnow() + timedelta(
                    days=_effective_review_interval_days(None, kb.review_interval_days)
                )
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
                # M8: 维护责任人组 + 首次复核时间
                owner_group_id=_owner_group_uuid,
                next_review_at=_next_review_at,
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

# ==================== 权限隔离强化：QA 对权限辅助 ====================

async def _can_view_item_content(
    db: AsyncSession,
    kb_id: uuid.UUID,
    classification: str,
    current_user: dict,
    kb_allow_confidential_preview: bool | None = None,
    kb_allow_secret_preview: bool | None = None,
) -> bool:
    """条目全文 / QA 对内容可见性（与列表 content 脱敏语义一致）

    - 全局 admin / super_admin 全量可见
    - public / internal 同租户可见（调用方已做租户过滤）
    - confidential / secret：kb_admin 直访；其他成员需 KB 密级直访策略（allow_*_preview）
    - 可传入已 JOIN 出的策略值避免重复查 KB
    """
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        return True
    if classification in ("public", "internal"):
        return True
    member = await _check_kb_member(db, kb_id, current_user)
    if member is None:
        return False
    if member.role == "kb_admin":
        return True
    if kb_allow_confidential_preview is None or kb_allow_secret_preview is None:
        kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
        kb = kb_result.scalar_one_or_none()
        if kb is None:
            return False
        kb_allow_confidential_preview = kb.allow_confidential_preview
        kb_allow_secret_preview = kb.allow_secret_preview
    if classification == "confidential":
        return bool(kb_allow_confidential_preview)
    return bool(kb_allow_secret_preview)


async def _can_modify_qa_pair(
    db: AsyncSession, qa: QAPair, item: KnowledgeItem, current_user: dict
) -> bool:
    """QA 对编辑/删除权限（权限隔离强化）

    - 全局 admin / super_admin 放行
    - KB 成员 kb_editor / kb_admin 放行
    - submitter 对 pending 审批流中的自有 QA（pending_review 状态）放行
    """
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        return True
    member = await _check_kb_member(db, item.kb_id, current_user)
    if member is not None and member.role in ("kb_admin", "kb_editor"):
        return True
    # submitter 对 pending 状态自有 QA：审批流未结束前可自行修正/撤回
    if qa.status == "pending_review" and qa.approval_request_id is not None:
        return await _is_pending_submitter_qa(db, qa, current_user)
    return False


async def _is_pending_submitter_qa(db: AsyncSession, qa: QAPair, current_user: dict) -> bool:
    """submitter 对 pending 审批流中自有 QA 的撤回判断（供编辑/删除权限与审批路由共用）"""
    if qa.status != "pending_review" or qa.approval_request_id is None:
        return False
    req_result = await db.execute(
        select(ApprovalRequest.id).where(
            ApprovalRequest.id == qa.approval_request_id,
            ApprovalRequest.status == "pending",
            ApprovalRequest.submitter_id == uuid.UUID(current_user["user_id"]),
        ).limit(1)
    )
    return req_result.scalar_one_or_none() is not None


async def _can_delete_qa_pair(
    db: AsyncSession, qa: QAPair, item: KnowledgeItem, current_user: dict
) -> bool:
    """QA 对删除权限（权限收紧）

    - 全局 admin / super_admin 放行
    - KB 成员 kb_admin 放行（kb_editor 不再具备删除权）
    - submitter 对 pending 审批流自有 QA 的撤回放行（复用 _can_modify_qa_pair 中该分支）
    """
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        return True
    member = await _check_kb_member(db, item.kb_id, current_user)
    if member is not None and member.role == "kb_admin":
        return True
    return await _is_pending_submitter_qa(db, qa, current_user)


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
    query = select(
        QAPair,
        KnowledgeItem.kb_id.label("item_kb_id"),
        KnowledgeItem.title.label("item_title"),
        KnowledgeItem.classification.label("item_classification"),
        KnowledgeBase.allow_confidential_preview.label("kb_allow_confidential_preview"),
        KnowledgeBase.allow_secret_preview.label("kb_allow_secret_preview"),
    ).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    count_base = select(func.count()).select_from(QAPair).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    # Task7: 前台 QA 列表隐藏软删 QA 对及其所属软删条目
    query = query.where(QAPair.deleted_at.is_(None), KnowledgeItem.deleted_at.is_(None))
    count_base = count_base.where(QAPair.deleted_at.is_(None), KnowledgeItem.deleted_at.is_(None))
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
    rows = result.all()

    # 权限隔离强化：confidential/secret 条目的 QA 对内容仅对具备权限的用户可见，
    # 无权限用户 question/answer 置空 + permission_denied=True（admin/super_admin 全量可见）
    items = []
    for qa, item_kb_id, item_title, item_cls, kb_allow_conf, kb_allow_sec in rows:
        d = QAPairResponse.model_validate(qa).model_dump(mode="json")
        d["knowledge_title"] = item_title
        d["kb_id"] = str(item_kb_id)
        d["source_run_id"] = qa.source_run_id
        # 治理整改：透出负反馈/复核标签（数据存于 QAPair.extra_meta，供 QA 治理详情展示）
        _em = qa.extra_meta or {}
        d["review_tag"] = _em.get("review_tag")
        d["negative_count"] = _em.get("negative_count") or 0
        d["negative_feedback_suggestions"] = _em.get("negative_feedback_suggestions") or []
        d["initial_attribution"] = _em.get("initial_attribution") or None
        if not await _can_view_item_content(
            db,
            item_kb_id,
            item_cls or "internal",
            current_user,
            kb_allow_confidential_preview=kb_allow_conf,
            kb_allow_secret_preview=kb_allow_sec,
        ):
            d["question"] = ""
            d["answer"] = ""
            d["permission_denied"] = True
        items.append(d)

    logger.info(
        f"[QA列表] 查询完成: total={total}, 返回条数={len(rows)}, "
        f"page={page}, page_size={page_size}, "
        f"状态分布={ {s: sum(1 for r in rows if r[0].status == s) for s in set(r[0].status for r in rows)} }"
    )

    return ApiResponse(data={
        "items": items,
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
    # M1: 条目密级不得超过 KB 密级上限（QA 对密级继承自条目）
    _assert_classification_within_limit(kb, item.classification or "internal")

    if not item.content:
        raise HTTPException(status_code=400, detail="知识条目内容为空")

    # 审批门禁：仅已审批（approved）知识条目可生成问答对
    if item.status != "approved":
        raise HTTPException(status_code=400, detail="仅已审批（approved）知识条目可生成问答对")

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
    # M1: 条目密级不得超过 KB 密级上限（QA 对密级继承自条目）
    _assert_classification_within_limit(kb, item.classification or "internal")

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
    # M1: 条目密级不得超过 KB 密级上限（QA 对密级继承自条目）
    _assert_classification_within_limit(kb, item.classification or "internal")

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
    # M1: 条目密级不得超过 KB 密级上限（QA 对密级继承自条目）
    _assert_classification_within_limit(kb, item.classification or "internal")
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

    # Task 9: 内容安全前置扫描——命中敏感/乱码/超短项即整体拒绝导入
    try:
        from app.services.content_scanner import scan_content

        rejected_hits: list[str] = []
        for _p in pairs:
            _res = scan_content(f"{_p['question']}\n{_p['answer']}")
            if _res["rejected"]:
                rejected_hits.extend(_res["hits"])
        if rejected_hits:
            _unique = list(dict.fromkeys(rejected_hits))
            logger.warning(
                f"[QA Excel导入] 命中内容安全规则，已拒绝导入: hits={_unique}, filename='{filename}'"
            )
            raise HTTPException(
                status_code=400,
                detail=f"导入内容命中安全扫描项，已拒绝导入：{'、'.join(_unique)}",
            )
    except HTTPException:
        raise
    except Exception as _e:  # noqa: BLE001 扫描异常不回抛，放行（仅记 warning）
        logger.warning(f"[QA Excel导入] 内容扫描异常，放行: {_e}")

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

    # 创建新的 qa_pairs 类型审批请求（按密级档位选取审批流：非高密两级 / 高密三级）
    from app.api.v1.approval import _select_workflow_by_classification

    cls_result = await db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == knowledge_id)
    )
    kn_item = cls_result.scalar_one_or_none()
    workflow = await _select_workflow_by_classification(
        db, kn_item.classification if kn_item else None
    )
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

    # 权限隔离强化：编辑问答对需 KB kb_editor/kb_admin，或 submitter 对 pending 审批流中的自有 QA
    if not await _can_modify_qa_pair(db, qa, item, current_user):
        raise HTTPException(status_code=403, detail="无权限编辑该问答对")

    # 封堵直改后门（统一复核状态机 Task 2.2）：本公开编辑端点不再接受 status，
    # 仅编辑内容字段 question/answer/qa_type。status 为内部流程状态，只能经由
    # 审批链（partial-qa）或治理确认队列（review_queue）推进，不能通过 PUT 直改。
    if data.question is not None:
        qa.question = data.question
    if data.answer is not None:
        qa.answer = data.answer
    if data.qa_type is not None:
        qa.qa_type = data.qa_type

    await db.commit()
    # 状态不再本端点内变更，故不再在这里触发向量化（向量化统一由审批/治理合法链路触发）
    return ApiResponse(message="问答对更新成功")


@router.put("/qa-pairs/{qa_id}/renew", response_model=ApiResponse)
async def renew_qa_pair(
    qa_id: uuid.UUID,
    body: RenewRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """治理整改 Task 11：QA 对续期（双线共用语义之 QA 线）

    语义同文档续期（无密级审批）：
    - new_expire_at > now 否则拒绝；reason 必填；
    - 写回 effective_at/expire_at + next_review_at，清「已过期」状态；
    - 已归档/下线（lifecycle_stage=retired）不可直接续期；
    - 若此前过期（expire_qa_pairs 已删向量）且 status=approved → 重新派发向量化恢复召回；
    - 审计 lifecycle_renew（qa_pair 资源）。
    """
    qa = (await db.execute(select(QAPair).where(QAPair.id == qa_id))).scalar_one_or_none()
    if not qa:
        raise HTTPException(status_code=404, detail="问答对不存在")
    item = (await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == qa.knowledge_id))).scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="问答对不存在")
    kb = (await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))).scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="问答对不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    if not await _can_modify_qa_pair(db, qa, item, current_user):
        raise HTTPException(status_code=403, detail="无权限续期该问答对")

    if not body.reason or not body.reason.strip():
        raise HTTPException(status_code=400, detail="续期原因必填")
    new_expire_at = _normalize_utc_naive(body.new_expire_at)
    now = datetime.utcnow()
    if new_expire_at <= now:
        raise HTTPException(status_code=400, detail="新的失效时间必须晚于当前时间")
    if (qa.lifecycle_stage or "admission").strip().lower() in ("retired", "archived"):
        raise HTTPException(status_code=400, detail="已归档/下线 QA 不可直接续期，请先取消下线/撤档")

    new_effective = _normalize_utc_naive(body.effective_at) if body.effective_at is not None else (
        qa.effective_at
    )
    if new_effective is not None and new_effective >= new_expire_at:
        raise HTTPException(status_code=400, detail="生效时间必须早于新的失效时间")

    before_val = {
        "effective_at": qa.effective_at.isoformat() if qa.effective_at else None,
        "expire_at": qa.expire_at.isoformat() if qa.expire_at else None,
        "next_review_at": qa.next_review_at.isoformat() if qa.next_review_at else None,
        "lifecycle_stage": qa.lifecycle_stage,
    }
    was_expired = (qa.lifecycle_stage or "").strip().lower() == "expired"

    qa.effective_at = new_effective
    qa.expire_at = new_expire_at
    if body.review_interval_days:
        qa.review_interval_days = body.review_interval_days
        qa.next_review_at = now + timedelta(days=max(1, body.review_interval_days))
    else:
        qa.next_review_at = None
    if was_expired:
        from app.services.document_lifecycle import qa_transition_stage, STAGE_PUBLISHED
        try:
            qa_transition_stage(qa, STAGE_PUBLISHED, actor_id=current_user.get("user_id"), db=db)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[renew] QA 续期后阶段流转失败（保留原阶段）qa={qa.id}: {e}")
        # 此前过期向量已删，重新派发向量化恢复召回（仅对已通过 QA）
        if qa.status == "approved":
            try:
                from app.workers.embedding_task import embed_qa_pairs_task
                embed_qa_pairs_task.delay(str(qa.knowledge_id), [str(qa.id)])
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[renew] QA 续期后重新向量化派发失败（不阻塞）qa={qa.id}: {e}")

    # 审计 lifecycle_renew（qa_pair）
    from app.models.analytics import AuditLog
    db.add(AuditLog(
        user_id=uuid.UUID(current_user["user_id"]),
        tenant_id=kb.tenant_id,
        action="lifecycle_renew",
        resource_type="qa_pair",
        resource_id=qa.id,
        detail={
            "reason": body.reason,
            "knowledge_id": str(qa.knowledge_id),
            "renewed_at": now.isoformat(),
        },
        before_value=before_val,
        after_value={
            "effective_at": new_effective.isoformat() if new_effective else None,
            "expire_at": new_expire_at.isoformat(),
            "next_review_at": qa.next_review_at.isoformat() if qa.next_review_at else None,
            "lifecycle_stage": qa.lifecycle_stage,
        },
    ))
    await db.commit()
    return ApiResponse(
        message="QA 续期成功",
        data={
            "id": str(qa.id),
            "effective_at": new_effective.isoformat() if new_effective else None,
            "expire_at": new_expire_at.isoformat(),
            "lifecycle_stage": qa.lifecycle_stage,
        },
    )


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
    """删除问答对（权限收紧：仅 kb_admin / 全局 admin，或 submitter 撤回自有 pending 审批流 QA）"""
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

    # 权限收紧：删除问答对需 KB kb_admin / 全局 admin，或 submitter 对 pending 审批流中的自有 QA
    if not await _can_delete_qa_pair(db, qa, item, current_user):
        raise HTTPException(status_code=403, detail="无权限删除该问答对")

    # 已审批/已发布 QA 对，或高密级条目（confidential/secret）下的 QA 对删除需走审批流程
    # （仅删除 QA 对本身，不删除关联知识条目）；submitter 撤回自有 pending 审批流 QA 直接删除
    needs_approval = qa.status in ("approved", "published") or (
        item.classification or ""
    ).lower() in ("confidential", "secret")
    if needs_approval and not await _is_pending_submitter_qa(db, qa, current_user):
        # 同一知识条目下若已有 pending 的 qa_deletion 审批请求则复用，否则创建新的
        deletion_req = await _get_or_create_qa_deletion_request(qa.knowledge_id, current_user, db)
        # 回填 approval_request_id，便于撤回/拒绝时通过该字段查询并恢复状态
        qa.approval_request_id = deletion_req.id
        qa.status = "pending_deletion"
        await _update_qa_deletion_count(deletion_req, db)
        _write_delete_audit(
            db,
            user_id=current_user.get("user_id"),
            tenant_id=kb.tenant_id,
            action="qa_pair.deletion_requested",
            resource_type="qa_pair",
            resource_id=qa.id,
            detail={"kb_id": str(item.kb_id), "knowledge_id": str(qa.knowledge_id), "approval_request_id": str(deletion_req.id)},
        )
        return ApiResponse(
            message="该问答对已审批通过或密级较高，删除请求已提交审批（仅删除问答对，不影响知识条目）",
            data={"approval_request_id": str(deletion_req.id), "needs_approval": True},
        )

    await db.delete(qa)
    _write_delete_audit(
        db,
        user_id=current_user.get("user_id"),
        tenant_id=kb.tenant_id,
        action="qa_pair.deleted",
        resource_type="qa_pair",
        resource_id=qa.id,
        detail={"kb_id": str(item.kb_id), "knowledge_id": str(qa.knowledge_id)},
    )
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
    # 权限收紧：批量删除仅对具备删除权限的 QA 对生效（KB kb_admin / 全局 admin 或 pending 自有撤回）
    authorized_pairs = []
    for p in pairs:
        p_item = (await db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == p.knowledge_id)
        )).scalar_one_or_none()
        if p_item is not None and await _can_delete_qa_pair(db, p, p_item, current_user):
            authorized_pairs.append((p, p_item))
    # 已审批/已发布 QA 对或高密级条目（confidential/secret）下的 QA 对删除需走审批流程；
    # 其余直接删除（仅删除 QA 对本身，不删除关联的知识条目）
    approval_pairs = []
    direct_pairs = []
    for p, p_item in authorized_pairs:
        needs_approval = p.status in ("approved", "published") or (
            p_item.classification or ""
        ).lower() in ("confidential", "secret")
        if needs_approval and not await _is_pending_submitter_qa(db, p, current_user):
            approval_pairs.append(p)
        else:
            direct_pairs.append(p)
    # 按知识条目分组：同一知识条目下的多个 QA 对合并为一条 qa_deletion 审批请求
    approval_req_map: dict = {}
    for qa in approval_pairs:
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
    for qa in direct_pairs:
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
    query = select(
        QAPair,
        KnowledgeItem.kb_id.label("item_kb_id"),
        KnowledgeItem.title.label("item_title"),
        KnowledgeItem.classification.label("item_classification"),
        KnowledgeBase.allow_confidential_preview.label("kb_allow_confidential_preview"),
        KnowledgeBase.allow_secret_preview.label("kb_allow_secret_preview"),
    ).where(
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
    # Task7: 前台 QA 检索隐藏软删 QA 对及其所属软删条目
    query = query.where(QAPair.deleted_at.is_(None), KnowledgeItem.deleted_at.is_(None))
    count_base = count_base.where(QAPair.deleted_at.is_(None), KnowledgeItem.deleted_at.is_(None))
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
    rows = result.all()

    # 权限隔离强化：confidential/secret 条目的 QA 对内容仅对具备权限的用户可见（与列表语义一致）
    items = []
    for qa, item_kb_id, item_title, item_cls, kb_allow_conf, kb_allow_sec in rows:
        d = QAPairResponse.model_validate(qa).model_dump(mode="json")
        d["knowledge_title"] = item_title
        d["kb_id"] = str(item_kb_id)
        d["source_run_id"] = qa.source_run_id
        # 治理整改：透出负反馈/复核标签（供 QA 治理详情展示）
        _em = qa.extra_meta or {}
        d["review_tag"] = _em.get("review_tag")
        d["negative_count"] = _em.get("negative_count") or 0
        d["negative_feedback_suggestions"] = _em.get("negative_feedback_suggestions") or []
        d["initial_attribution"] = _em.get("initial_attribution") or None
        if not await _can_view_item_content(
            db,
            item_kb_id,
            item_cls or "internal",
            current_user,
            kb_allow_confidential_preview=kb_allow_conf,
            kb_allow_secret_preview=kb_allow_sec,
        ):
            d["question"] = ""
            d["answer"] = ""
            d["permission_denied"] = True
        items.append(d)

    logger.info(
        f"[QA搜索] 查询完成: keyword='{keyword}', total={total}, 返回条数={len(rows)}, sort={sort}, "
        f"状态分布={ {s: sum(1 for r in rows if r[0].status == s) for s in set(r[0].status for r in rows)} }"
    )

    return ApiResponse(data={
        "items": items,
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
        # Task7: 前台搜索隐藏软删条目
        KnowledgeItem.deleted_at.is_(None),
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
        # M8: 复核状态从 extra_meta 读取
        item_dict["needs_review"] = bool((item.extra_meta or {}).get("needs_review"))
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
    # M7: 成员新增埋点（role 变更 / granted_by）
    from app.services.audit_classification import audit_classification_event
    await audit_classification_event(
        action="member_change",
        user_id=current_user.get("user_id"),
        tenant_id=kb.tenant_id,
        resource_type="knowledge_base_member",
        resource_id=member.id,
        detail={
            "kb_id": str(kb_id),
            "member_user_id": str(data.user_id),
            "change": "add",
            "role": data.role,
            "granted_by": current_user.get("user_id"),
        },
    )
    # M6: 新成员入库后失效其 KB 访问缓存，使其立即获得检索权限
    from app.services.permission_cache import invalidate_user_kb_access
    await invalidate_user_kb_access(data.user_id)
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
    # M6: 成员角色变更后失效其 KB 访问缓存（角色参与检索权限指纹）
    from app.services.permission_cache import invalidate_user_kb_access
    await invalidate_user_kb_access(user_id)
    return ApiResponse(message="成员角色更新成功")


@router.delete("/bases/{kb_id}/members/{user_id}", response_model=ApiResponse)
async def delete_kb_member(
    kb_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """移除 KB 成员（kb_admin / super_admin / admin）"""
    kb = await _check_kb_admin(db, kb_id, current_user)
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
    member_role = member.role
    await db.delete(member)
    await db.flush()
    # M7: 成员移除埋点（role 变更 / granted_by）
    from app.services.audit_classification import audit_classification_event
    await audit_classification_event(
        action="member_change",
        user_id=current_user.get("user_id"),
        tenant_id=kb.tenant_id,
        resource_type="knowledge_base_member",
        resource_id=member.id,
        detail={
            "kb_id": str(kb_id),
            "member_user_id": str(user_id),
            "change": "remove",
            "old_role": member_role,
            "granted_by": current_user.get("user_id"),
        },
    )
    # M6: 成员移除后失效其 KB 访问缓存，并吊销该成员在本 KB 下全部 active 访问令牌
    from app.services.permission_cache import invalidate_user_kb_access, revoke_kb_member_tokens
    await revoke_kb_member_tokens(db, kb_id, user_id)
    await invalidate_user_kb_access(user_id)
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
    """发起文档访问/编辑授权审批
    - body: {access_type: 'preview'|'download'|'edit', reason?, duration_days?}
    - edit：审批通过后写成员授权（kb_editor + expires_at=now+duration_days，见 approval.py），
      非令牌；reason 必填，duration_days 默认取全局 EDIT_GRANT_DAYS。
    - 若已有有效令牌（preview/download）：直接返回 token 信息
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

    # M8: edit 授权参数归一化——原因必填，时长默认取全局 EDIT_GRANT_DAYS
    from app.core.config import settings as _m8_s
    _duration_days = data.duration_days
    if data.access_type == "edit":
        if not (data.reason or "").strip():
            raise HTTPException(status_code=400, detail="申请编辑授权必须填写申请原因")
        if _duration_days is None:
            _duration_days = int(getattr(_m8_s, "EDIT_GRANT_DAYS", 30))

    # 1) 已有有效令牌（仅 preview/download 存在令牌路径）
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

    # 2) 已有 pending / partially_approved（双人复核中间态）审批
    existing_req_result = await db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == item.id,
            ApprovalRequest.submitter_id == user_uuid,
            ApprovalRequest.request_type == "document_access",
            ApprovalRequest.status.in_(["pending", "partially_approved"]),
        ).limit(1)
    )
    existing_req = existing_req_result.scalar_one_or_none()
    if existing_req:
        return ApiResponse(
            message="已有待审批的访问申请",
            data={"has_token": False, "request_id": str(existing_req.id), "status": existing_req.status},
        )

    # 3) 创建新的 document_access 审批
    wf_result = await db.execute(
        select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1)
    )
    workflow = wf_result.scalar_one_or_none()
    if not workflow:
        raise HTTPException(status_code=500, detail="未配置审批工作流")

    # M2: 按 KB 审批策略解析审批人（排除申请人）；secret 走双人复核
    # M8: Owner ≠ 审批人——edit 申请排除该条目维护责任人组成员
    _exclude = None
    if data.access_type == "edit" and item.owner_group_id:
        _owner_ids = (await db.execute(
            select(KnowledgeGroupMember.user_id).where(
                KnowledgeGroupMember.group_id == item.owner_group_id
            )
        )).scalars().all()
        _exclude = set(_owner_ids)
    approvers = await _resolve_document_approvers(db, kb, user_uuid, exclude_user_ids=_exclude)
    required_approvals = 1
    if classification == "secret":
        required_approvals = max(1, kb.secret_required_approvals or 2)
    # 双人复核（required>1）且审批人不足 → 409
    if required_approvals > 1 and len(approvers) < required_approvals:
        raise HTTPException(status_code=409, detail="审批人不足，无法发起绝密访问审批")

    approval_req = ApprovalRequest(
        workflow_id=workflow.id,
        knowledge_id=item.id,
        submitter_id=user_uuid,
        status="pending",
        current_step=1,
        request_type="document_access",
        # M2: 双人复核字段——所需复核人数 + 已复核人（初始为空）
        required_approvals=required_approvals,
        approved_by_ids=[],
        current_assignee_id=approvers[0].id if approvers else None,
        auto_check_result={
            "access_type": data.access_type,
            "classification": classification,
            "item_title": item.title,
            # M8: edit 授权参数（审批通过后写成员授权使用）
            "reason": data.reason,
            "duration_days": _duration_days,
        },
    )
    db.add(approval_req)
    await db.flush()
    # M2: 全部审批人写入 approval_assignees——第二人（非 current_assignee）可继续复核，
    # 且 pending 列表的 assignees 过滤可命中第二人
    for u in approvers:
        db.add(ApprovalAssignee(request_id=approval_req.id, step=1, user_id=u.id))
    return ApiResponse(
        message="访问审批已发起",
        data={
            "has_token": False,
            "request_id": str(approval_req.id),
            "status": "pending",
            "required_approvals": required_approvals,
            "approvers": [str(u.id) for u in approvers],
            # M8: edit 授权参数回显（审批列表/详情展示用）
            "access_type": data.access_type,
            "reason": data.reason,
            "duration_days": _duration_days,
        },
    )


@router.get("/items/{item_id}/access-status", response_model=ApiResponse)
async def get_document_access_status(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询当前用户对该条目的访问状态（含令牌/审批进度）"""
    from app.core.config import settings as _access_settings
    item = await _get_item_with_tenant_check(item_id, current_user, db)
    classification = item.classification or "internal"
    if classification in ("public", "internal"):
        return ApiResponse(data={
            "classification": classification,
            # M4: DLP 水印开关/绝密下载开关运行时下发（前端据此叠加水印/禁用下载）
            "watermark_enabled": _access_settings.WATERMARK_ENABLED,
            "secret_allow_download": _access_settings.SECRET_ALLOW_DOWNLOAD,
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
        # M4: DLP 水印开关/绝密下载开关运行时下发（前端据此叠加水印/禁用下载）
        "watermark_enabled": _access_settings.WATERMARK_ENABLED,
        "secret_allow_download": _access_settings.SECRET_ALLOW_DOWNLOAD,
        "preview": await _status_for("preview"),
        "download": await _status_for("download"),
    })


# ==================== M8：维护责任人组（责任岗）API ====================

def _group_to_dict(
    group: KnowledgeGroup,
    members: list,
    kb_ids: list | None = None,
    kb_names: list | None = None,
    can_manage: bool = False,
) -> dict:
    """责任岗序列化（含成员列表与绑定知识库，供列表/详情展示）"""
    return {
        "id": str(group.id),
        "name": group.name,
        "description": group.description,
        "parent_group_id": str(group.parent_group_id) if group.parent_group_id else None,
        "created_at": to_utc_iso(group.created_at),
        "member_count": len(members),
        "members": [
            {
                "user_id": str(m.user_id),
                "username": m.username,
                "display_name": m.display_name,
            }
            for m in members
        ],
        "kb_ids": kb_ids or [],
        "kb_names": kb_names or [],
        "can_manage": can_manage,
    }


async def _load_group_bindings(
    db: AsyncSession, group_ids: list[uuid.UUID]
) -> tuple[dict, dict]:
    """批量查询责任岗-知识库绑定，返回 (kb_ids_by_group, kb_names_by_group)

    key 为 group_id 字符串，value 为对应 kb_id / kb_name 字符串列表（顺序一致），避免 N+1。
    """
    if not group_ids:
        return {}, {}
    result = await db.execute(
        select(KnowledgeGroupBase.group_id, KnowledgeGroupBase.kb_id, KnowledgeBase.name)
        .join(KnowledgeBase, KnowledgeBase.id == KnowledgeGroupBase.kb_id)
        .where(KnowledgeGroupBase.group_id.in_(group_ids))
    )
    kb_ids_by_group: dict = {}
    kb_names_by_group: dict = {}
    for gid, kid, kname in result.all():
        kb_ids_by_group.setdefault(str(gid), []).append(str(kid))
        kb_names_by_group.setdefault(str(gid), []).append(kname)
    return kb_ids_by_group, kb_names_by_group


async def _load_group_kb_ids(db: AsyncSession, group_id: uuid.UUID) -> list[uuid.UUID]:
    """查询单个责任岗绑定的知识库 id 列表"""
    result = await db.execute(
        select(KnowledgeGroupBase.kb_id).where(KnowledgeGroupBase.group_id == group_id)
    )
    return [r[0] for r in result.all()]


async def _validate_kb_ids(db: AsyncSession, kb_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """去重并校验知识库存在性；存在不存在的知识库抛 400"""
    if not kb_ids:
        return []
    uniq = list(dict.fromkeys(kb_ids))
    result = await db.execute(select(KnowledgeBase.id).where(KnowledgeBase.id.in_(uniq)))
    existing = {r[0] for r in result.all()}
    if len(existing) != len(uniq):
        raise HTTPException(status_code=400, detail="知识库不存在")
    return uniq


async def _assert_can_manage_group(
    db: AsyncSession, kb_ids: list[uuid.UUID], current_user: dict
) -> None:
    """责任岗配置权限：全局管理员直接通过；否则需在绑定的任一知识库为 kb_admin

    kb_ids 为空时（非全局管理员）视为无管理归属，抛 403。
    """
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        return
    if not kb_ids:
        raise HTTPException(status_code=403, detail="责任岗必须绑定知识库后才能配置")
    for kb_id in kb_ids:
        member = await _check_kb_member(db, kb_id, current_user)
        if member is not None and member.role == "kb_admin":
            return
    raise HTTPException(status_code=403, detail="仅所属知识库的知识库管理员及以上权限可配置责任岗")


async def _can_manage_group(
    db: AsyncSession, kb_ids: list[uuid.UUID], current_user: dict
) -> bool:
    """_assert_can_manage_group 的布尔版本（供列表 can_manage 使用）"""
    try:
        await _assert_can_manage_group(db, kb_ids, current_user)
        return True
    except HTTPException:
        return False


@router.get("/groups", response_model=ApiResponse)
async def list_knowledge_groups(
    kb_id: uuid.UUID | None = Query(None),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """M8: 责任岗列表（含成员与绑定知识库）

    租户作用域：非全局管理员仅见绑定了本租户知识库的责任岗；
    全局管理员未切换租户时可见全部（含历史未绑定责任岗）。
    """
    scope_tid = _user_tenant_filter(current_user)
    query = select(KnowledgeGroup).order_by(KnowledgeGroup.created_at.asc())
    if scope_tid is not None or kb_id is not None:
        query = query.join(
            KnowledgeGroupBase, KnowledgeGroupBase.group_id == KnowledgeGroup.id
        ).join(KnowledgeBase, KnowledgeBase.id == KnowledgeGroupBase.kb_id)
        if scope_tid is not None:
            query = query.where(KnowledgeBase.tenant_id == scope_tid)
        if kb_id is not None:
            query = query.where(KnowledgeGroupBase.kb_id == kb_id)
        query = query.distinct()
    groups = (await db.execute(query)).scalars().all()
    if not groups:
        return ApiResponse(data={"items": [], "total": 0})

    group_ids = [g.id for g in groups]
    member_result = await db.execute(
        select(KnowledgeGroupMember, User.username, User.display_name)
        .outerjoin(User, User.id == KnowledgeGroupMember.user_id)
        .where(KnowledgeGroupMember.group_id.in_(group_ids))
    )
    members_by_group: dict = {}
    for gm, username, display_name in member_result.all():
        gm.username = username
        gm.display_name = display_name
        members_by_group.setdefault(str(gm.group_id), []).append(gm)

    kb_ids_by_group, kb_names_by_group = await _load_group_bindings(db, group_ids)
    data = []
    for g in groups:
        members = members_by_group.get(str(g.id), [])
        kb_ids = kb_ids_by_group.get(str(g.id), [])
        can_manage = await _can_manage_group(db, [uuid.UUID(x) for x in kb_ids], current_user)
        data.append(
            _group_to_dict(
                g,
                members,
                kb_ids=kb_ids,
                kb_names=kb_names_by_group.get(str(g.id), []),
                can_manage=can_manage,
            )
        )
    return ApiResponse(data={"items": data, "total": len(data)})


@router.get("/groups/available-users", response_model=ApiResponse)
async def list_group_available_users(
    kb_id: uuid.UUID | None = Query(None),
    keyword: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """M8: 责任岗可选成员用户列表

    - 传 kb_id：需为该库租户可见且调用方为全局管理员 / 该库 kb_admin，按该库租户过滤
    - 不传 kb_id：非全局管理员按其租户过滤，全局管理员未切换租户不过滤
    """
    if kb_id is not None:
        kb = (
            await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
        ).scalar_one_or_none()
        if kb is None:
            raise HTTPException(status_code=404, detail="知识库不存在")
        _check_tenant_access(kb.tenant_id, current_user)
        if current_user.get("role") not in _GLOBAL_ADMIN_ROLES:
            member = await _check_kb_member(db, kb_id, current_user)
            if member is None or member.role != "kb_admin":
                raise HTTPException(status_code=403, detail="需要知识库管理员权限")
        query = select(User).where(User.tenant_id == kb.tenant_id)
    else:
        scope_tid = _user_tenant_filter(current_user)
        query = select(User)
        if scope_tid is not None:
            query = query.where(User.tenant_id == scope_tid)

    query = query.where(User.status == "active")
    if keyword:
        like = f"%{keyword}%"
        query = query.where(
            or_(
                User.username.ilike(like),
                User.display_name.ilike(like),
                User.employee_no.ilike(like),
            )
        )
    query = query.order_by(User.username.asc()).limit(limit)
    users = (await db.execute(query)).scalars().all()
    return ApiResponse(
        data=[
            {
                "id": str(u.id),
                "username": u.username,
                "display_name": u.display_name,
                "employee_no": u.employee_no,
                "role": u.role,
            }
            for u in users
        ]
    )


@router.post("/groups", response_model=ApiResponse)
async def create_knowledge_group(
    data: KnowledgeGroupCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """M8: 创建责任岗——需绑定至少一个知识库，且具备其 kb_admin 及以上权限"""
    kb_ids = await _validate_kb_ids(db, data.kb_ids)
    # 权限：非全局管理员需在绑定知识库上任一 kb_admin（kb_ids 为空时抛 403）
    await _assert_can_manage_group(db, kb_ids, current_user)
    if not kb_ids:
        raise HTTPException(status_code=400, detail="责任岗必须至少绑定一个知识库")
    if data.parent_group_id is not None:
        _parent = await db.execute(select(KnowledgeGroup.id).where(KnowledgeGroup.id == data.parent_group_id))
        if _parent.scalar_one_or_none() is None:
            raise HTTPException(status_code=400, detail="父责任岗不存在")
    group = KnowledgeGroup(
        name=data.name,
        description=data.description,
        parent_group_id=data.parent_group_id,
    )
    db.add(group)
    await db.flush()
    # 知识库绑定写入
    for kb_id in kb_ids:
        db.add(KnowledgeGroupBase(group_id=group.id, kb_id=kb_id))
    # 成员批量写入（去重，忽略不存在的用户）
    valid_ids: list = []
    if data.member_ids:
        _u = await db.execute(
            select(User.id).where(User.id.in_(list(dict.fromkeys(data.member_ids))))
        )
        valid_ids = [r[0] for r in _u.all()]
    for uid in valid_ids:
        db.add(KnowledgeGroupMember(group_id=group.id, user_id=uid))
    await db.flush()
    members = []
    if valid_ids:
        _u = await db.execute(
            select(User.id, User.username, User.display_name).where(User.id.in_(valid_ids))
        )
        for uid, uname, dname in _u.all():
            _m = KnowledgeGroupMember(group_id=group.id, user_id=uid)
            _m.username = uname
            _m.display_name = dname
            members.append(_m)
    kb_names = (
        await db.execute(select(KnowledgeBase.name).where(KnowledgeBase.id.in_(kb_ids)))
    ).scalars().all()
    return ApiResponse(
        message="责任岗创建成功",
        data=_group_to_dict(
            group,
            members,
            kb_ids=[str(x) for x in kb_ids],
            kb_names=list(kb_names),
            can_manage=True,
        ),
    )


@router.put("/groups/{group_id}", response_model=ApiResponse)
async def update_knowledge_group(
    group_id: uuid.UUID,
    data: KnowledgeGroupUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """M8: 更新责任岗（名称/描述/父组/成员/绑定知识库全量重设）——需具备绑定库 kb_admin 及以上权限"""
    group = (await db.execute(select(KnowledgeGroup).where(KnowledgeGroup.id == group_id))).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="责任岗不存在")
    # 基于现有绑定校验管理权限
    existing_kb_ids = await _load_group_kb_ids(db, group.id)
    await _assert_can_manage_group(db, existing_kb_ids, current_user)

    if data.name is not None:
        group.name = data.name
    if data.description is not None:
        group.description = data.description
    if data.parent_group_id is not None:
        if data.parent_group_id == group.id:
            raise HTTPException(status_code=400, detail="父责任岗不能是自身")
        _parent = await db.execute(
            select(KnowledgeGroup.id).where(KnowledgeGroup.id == data.parent_group_id)
        )
        if _parent.scalar_one_or_none() is None:
            raise HTTPException(status_code=400, detail="父责任岗不存在")
        group.parent_group_id = data.parent_group_id
    # 成员全量重设（data.member_ids 非 None 时，忽略不存在的用户）
    if data.member_ids is not None:
        await db.execute(delete(KnowledgeGroupMember).where(KnowledgeGroupMember.group_id == group.id))
        _valid = []
        if data.member_ids:
            _u = await db.execute(
                select(User.id).where(User.id.in_(list(dict.fromkeys(data.member_ids))))
            )
            _valid = [r[0] for r in _u.all()]
        for uid in _valid:
            db.add(KnowledgeGroupMember(group_id=group.id, user_id=uid))
    # 绑定知识库全量重设（data.kb_ids 非 None 时）
    final_kb_ids = existing_kb_ids
    if data.kb_ids is not None:
        if not data.kb_ids:
            raise HTTPException(status_code=400, detail="责任岗必须至少绑定一个知识库")
        new_kb_ids = await _validate_kb_ids(db, data.kb_ids)
        # 防止把自己无管理权限的知识库挂上来
        await _assert_can_manage_group(db, new_kb_ids, current_user)
        await db.execute(delete(KnowledgeGroupBase).where(KnowledgeGroupBase.group_id == group.id))
        for kb_id in new_kb_ids:
            db.add(KnowledgeGroupBase(group_id=group.id, kb_id=kb_id))
        final_kb_ids = new_kb_ids
    await db.flush()

    member_result = await db.execute(
        select(KnowledgeGroupMember, User.username, User.display_name)
        .outerjoin(User, User.id == KnowledgeGroupMember.user_id)
        .where(KnowledgeGroupMember.group_id == group.id)
    )
    members = []
    for gm, username, display_name in member_result.all():
        gm.username = username
        gm.display_name = display_name
        members.append(gm)
    kb_ids_by_group, kb_names_by_group = await _load_group_bindings(db, [group.id])
    kb_ids_str = kb_ids_by_group.get(str(group.id), [str(x) for x in final_kb_ids])
    return ApiResponse(
        message="责任岗更新成功",
        data=_group_to_dict(
            group,
            members,
            kb_ids=kb_ids_str,
            kb_names=kb_names_by_group.get(str(group.id), []),
            can_manage=await _can_manage_group(db, [uuid.UUID(x) for x in kb_ids_str], current_user),
        ),
    )


@router.delete("/groups/{group_id}", response_model=ApiResponse)
async def delete_knowledge_group(
    group_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """M8: 删除责任岗——需具备绑定库 kb_admin 及以上权限；被条目引用或存在子组时拒绝"""
    group = (await db.execute(select(KnowledgeGroup).where(KnowledgeGroup.id == group_id))).scalar_one_or_none()
    if not group:
        raise HTTPException(status_code=404, detail="责任岗不存在")
    # 基于现有绑定校验管理权限
    existing_kb_ids = await _load_group_kb_ids(db, group.id)
    await _assert_can_manage_group(db, existing_kb_ids, current_user)
    # 被条目引用（owner_group_id）→ 拒绝
    _ref = await db.execute(
        select(KnowledgeItem.id).where(KnowledgeItem.owner_group_id == group_id).limit(1)
    )
    if _ref.scalar_one_or_none() is not None:
        raise HTTPException(status_code=400, detail="该责任岗仍被知识条目引用，无法删除")
    # 存在子组 → 拒绝（ondelete=RESTRICT 兜底）
    _child = await db.execute(
        select(KnowledgeGroup.id).where(KnowledgeGroup.parent_group_id == group_id).limit(1)
    )
    if _child.scalar_one_or_none() is not None:
        raise HTTPException(status_code=400, detail="该责任岗存在子责任岗，无法删除")
    # 显式删除知识库绑定行（不依赖异步关系懒加载）
    await db.execute(delete(KnowledgeGroupBase).where(KnowledgeGroupBase.group_id == group_id))
    await db.delete(group)
    await db.flush()
    return ApiResponse(message="责任岗已删除")


# ==================== M8：条目复核端点 ====================

async def _check_review_permission(
    db: AsyncSession, item: KnowledgeItem, current_user: dict
) -> None:
    """M8: 复核权限——维护责任人组成员 / 该 KB kb_admin / 全局 admin 可执行复核"""
    if current_user.get("role") in _GLOBAL_ADMIN_ROLES:
        return
    user_id = uuid.UUID(current_user["user_id"])
    # 该 KB kb_admin
    member = await _check_kb_member(db, item.kb_id, current_user)
    if member is not None and member.role == "kb_admin":
        return
    # 维护责任人组成员
    if await _is_owner_group_member(db, item.owner_group_id, user_id):
        return
    raise HTTPException(status_code=403, detail="仅维护责任人组成员或知识库管理员可执行复核")


@router.post("/items/{item_id}/review", response_model=ApiResponse)
async def review_knowledge_item(
    item_id: uuid.UUID,
    data: ItemReviewRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """M8: 条目复核——责任人对密级条目做定期复核

    action:
    - valid: 复核通过 → next_review_at = now + review_interval_days
    - needs_update: 内容需更新 → extra_meta.needs_update=True（待编辑标记）
    - classification_change: 密级需调整 → 走 M1 密级变更审批（target_classification）
    """
    item = await _get_item_with_tenant_check(item_id, current_user, db)
    kb = (await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))).scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    await _check_review_permission(db, item, current_user)

    meta = dict(item.extra_meta or {})
    if data.action == "valid":
        _interval = _effective_review_interval_days(item.review_interval_days, kb.review_interval_days)
        item.next_review_at = datetime.utcnow() + timedelta(days=_interval)
        # 复核通过：清除超期/待编辑标记
        meta.pop("needs_review", None)
        meta.pop("needs_update", None)
        item.extra_meta = meta
        msg = f"复核通过，下次复核时间已刷新（{_interval} 天后）"
    elif data.action == "needs_update":
        meta["needs_update"] = True
        meta["needs_update_at"] = datetime.utcnow().isoformat()
        item.extra_meta = meta
        msg = "已标记为待编辑，请维护责任人更新内容"
    else:  # classification_change
        _target = data.target_classification
        if _target not in ("public", "internal", "confidential", "secret"):
            raise HTTPException(status_code=400, detail="无效的目标密级")
        _old_cls = item.classification or "internal"
        if _target == _old_cls:
            raise HTTPException(status_code=400, detail="目标密级与当前密级相同，无需变更")
        # M8: 目标为密级时必须已有责任岗（升级方向校验）
        if cls_gt(_target, _old_cls):
            _assert_owner_group_required(_target, item.owner_group_id)
        # 走 M1 密级变更审批（降级复用 classification_downgrade 流）
        approval_req = await _get_or_create_classification_downgrade_request(
            item.id, current_user, db, _old_cls, _target
        )
        await db.flush()
        return ApiResponse(
            message="密级变更需走审批流程，已提交审批，审批通过后生效",
            data={
                "id": str(item.id),
                "approval_request_id": str(approval_req.id),
                "classification_change": True,
                "from_classification": _old_cls,
                "to_classification": _target,
            },
        )
    await db.flush()
    return ApiResponse(
        message=msg,
        data={
            "id": str(item.id),
            "next_review_at": to_utc_iso(item.next_review_at),
            "needs_review": bool(meta.get("needs_review")),
        },
    )


# ==================== 辅助函数 ====================

def _is_markdown_separator(line: str) -> bool:
    """判断一行是否为 markdown 表格分隔行（如 |---|---| / |:---:|---:|）。"""
    import re as _re
    s = line.strip()
    if not s:
        return False
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    cells = [c.strip() for c in s.split("|")]
    if not cells:
        return False
    return all(_re.fullmatch(r":?-+:?", c) for c in cells)


def _split_markdown_table_row(line: str) -> list:
    """把 markdown 表格行拆成单元格列表（保留空单元格）。

    仅按「未被反斜杠转义」的竖线切分；单元格内的 ``\\|`` 保持转义形态不还原，
    避免单元格内出现裸竖线 ``|`` 干扰下游按 `` | `` 的列解析。
    """
    import re as _re
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    cells = _re.split(r"(?<!\\)\|", s)
    return [c.strip() for c in cells]


def _markdown_tables_to_marked(text: str) -> str:
    """把 markdown 文本中的表格行块包成 ``[表格]`` ... ``[/表格]``。

    判定：连续「以 | 起始且以 | 结束」的行块，且块内第 2 行为 markdown 分隔行。
    输出：块内每行按单元格以 ``" | ".join(...)`` 连接，与 pdf/docx 分支文本形态一致，
    保证下游 ``table_utils.split_table_rows`` 与 ``extract_chunk_meta`` 按 `` | `` 解析。
    分隔行丢弃（避免下游把它当成一行数据）；各数据行列数对齐到表头列数
    （不足补空单元格、超出截断）。非表格文本逐字保留。
    """
    lines = text.split("\n")
    out = []
    i = 0
    total = len(lines)
    while i < total:
        stripped = lines[i].strip()
        if len(stripped) >= 2 and stripped.startswith("|") and stripped.endswith("|"):
            j = i
            block = []
            while j < total:
                s = lines[j].strip()
                if len(s) >= 2 and s.startswith("|") and s.endswith("|"):
                    block.append(lines[j])
                    j += 1
                else:
                    break
            if len(block) >= 2 and _is_markdown_separator(block[1]):
                header_cells = _split_markdown_table_row(block[0])
                col_count = len(header_cells)
                out.append("[表格]")
                out.append(" | ".join(header_cells))
                for row in block[2:]:
                    cells = _split_markdown_table_row(row)
                    if len(cells) < col_count:
                        cells = cells + [""] * (col_count - len(cells))
                    elif len(cells) > col_count:
                        cells = cells[:col_count]
                    out.append(" | ".join(cells))
                out.append("[/表格]")
                i = j
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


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
                texts.append("[表格]")
                for row in sheet.iter_rows(values_only=True):
                    texts.append(" | ".join([str(c) if c is not None else "" for c in row]))
                texts.append("[/表格]")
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
        elif ext == "md":
            # markdown：识别表格行块并包 [表格] 标记，其余文本逐字保留
            md_text = content_bytes.decode("utf-8", errors="ignore")
            return _markdown_tables_to_marked(md_text)
        elif ext in ("txt", "csv", "json"):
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
