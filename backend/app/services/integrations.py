"""
M10: 端到端生态对接服务——AD/通讯录成员同步、OA 审批回调、DLP/加密网关上报（预留）

信创兼容性说明（见 docs/xinchuang/README.md 与 deployment-guide.md）：
- 本模块仅使用 Python 标准库 + 现有依赖（fastapi/pydantic/sqlalchemy），
  无新增外部依赖，纯 Python 跨架构（鲲鹏/海光 ARM64/x86_64）可直接运行，
  无需国产化替换评估；
- 真实对接 AD/LDAP 目录协议、OA 审批网关、加密网关/终端管控需要现场凭证与
  协议适配，本模块提供"接口 + 校验 + 落库/落审计"的最小可用实现，对接方式见各函数注释。
"""
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger

# ==================== 1. AD/通讯录成员同步 ====================

async def sync_directory_members(db: AsyncSession, entries: list[dict]) -> dict:
    """AD/通讯录成员同步（最小实现）

    入参条目格式：[{external_id, name, email, department}]
    - 按 email 匹配 User（status='active'，大小写不敏感）；未匹配计入 failed
    - department 映射 knowledge_groups：按名称查找，不存在则自动创建，用户加入该组；
      同时回写 user.department（通讯录属性同步）
    - 同步后触发 invalidate_user_kb_access（M6 缓存失效）并落审计（action=directory_sync）

    返回 {"mapped": [{user_id, email, department, group_id}], "failed": [{external_id, email, reason}]}

    对接方式（生产）：由调度任务/AD 连接器把 LDAP、钉钉、企微等通讯录拉取为
    entries 后调用本函数；本函数不直接依赖 AD 协议。
    """
    from app.models.analytics import AuditLog  # noqa: F401  确保模型注册（SQLite create_all）
    from app.models.knowledge import KnowledgeGroup, KnowledgeGroupMember
    from app.models.user import User
    from app.services.audit_classification import audit_classification_event
    from app.services.permission_cache import invalidate_user_kb_access

    mapped: list[dict] = []
    failed: list[dict] = []
    group_cache: dict[str, uuid.UUID] = {}
    for entry in entries or []:
        email = (entry.get("email") or "").strip().lower()
        department = (entry.get("department") or "").strip()
        external_id = entry.get("external_id")
        if not email:
            failed.append({"external_id": external_id, "email": email, "reason": "missing_email"})
            continue
        # 按 email 匹配用户（大小写不敏感）
        user = (await db.execute(
            select(User).where(func.lower(User.email) == email, User.status == "active")
        )).scalars().first()
        if user is None:
            failed.append({"external_id": external_id, "email": email, "reason": "user_not_found"})
            continue
        # 部门属性回写 + department → knowledge_group 映射（查找/创建 + 加入成员）
        group_id = None
        if department:
            if user.department != department:
                user.department = department
            if department not in group_cache:
                group = (await db.execute(
                    select(KnowledgeGroup).where(KnowledgeGroup.name == department)
                )).scalars().first()
                if group is None:
                    group = KnowledgeGroup(
                        name=department,
                        description="由通讯录部门同步自动创建（M10）",
                    )
                    db.add(group)
                    await db.flush()
                group_cache[department] = group.id
            group_id = group_cache[department]
            member = (await db.execute(
                select(KnowledgeGroupMember).where(
                    KnowledgeGroupMember.group_id == group_id,
                    KnowledgeGroupMember.user_id == user.id,
                )
            )).scalars().first()
            if member is None:
                db.add(KnowledgeGroupMember(group_id=group_id, user_id=user.id))
                await db.flush()
        # M6: 失效该用户 KB 访问缓存（成员/属性变更后重查 DB，失败静默）
        await invalidate_user_kb_access(user.id)
        mapped.append({
            "user_id": str(user.id),
            "email": email,
            "department": department or None,
            "group_id": str(group_id) if group_id else None,
        })
    await db.commit()
    # 审计（独立于业务事务，失败静默）
    await audit_classification_event(
        action="directory_sync",
        user_id=None,
        tenant_id=None,
        resource_type="user_directory",
        detail={
            "total": len(entries or []),
            "mapped": len(mapped),
            "failed": len(failed),
            "failed_items": failed[:20],
        },
    )
    return {"mapped": mapped, "failed": failed}


# ==================== 2. OA 审批回调 ====================

async def _resolve_approver_user_id(db: AsyncSession, approver: str | None) -> uuid.UUID | None:
    """OA 回调的外部审批人字符串 → 内部 user_id（best-effort）

    优先按 username/display_name/email 匹配；匹配不到回退系统管理员
    （super_admin 中最近登录者）；再失败返回 None（跳过 ApprovalRecord，仅落审计）。
    """
    from app.models.user import User
    try:
        if approver:
            q = select(User).where(
                (User.username == approver) | (User.display_name == approver) | (User.email == approver),
                User.status == "active",
            )
            u = (await db.execute(q)).scalars().first()
            if u is not None:
                return u.id
        admin = (await db.execute(
            select(User).where(User.role == "super_admin", User.status == "active")
            .order_by(User.last_login_at.desc().nullslast()).limit(1)
        )).scalars().first()
        return admin.id if admin else None
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[M10] OA 回调审批人解析失败（跳过 ApprovalRecord）: {e}")
        return None


async def apply_oa_approval(
    db: AsyncSession,
    *,
    approval_request_id,
    result: str,
    approver: str | None = None,
    comment: str | None = None,
) -> dict:
    """OA 审批回调处理（复用 approval.py 的审批状态更新与令牌/授权生成逻辑）

    result ∈ {approved, rejected}
    - approved：状态置 approved + 完成时间 + 清理指派；
      document_access → 生成 30 分钟访问令牌（DocumentAccessToken）+ token_issued 审计；
      其余类型 → 知识条目状态推进 approved + 触发文档向量化（复用 approval.py 辅助）
    - rejected：状态置 rejected + 清理指派；知识条目状态回退（复用 item_status_machine）
    - 均写 ApprovalRecord（外部审批人解析为内部 user_id，失败跳过）+ oa_approval 审计

    对接方式（生产）：OA/钉钉审批流回调本系统，网关侧按 X-OA-Token 鉴权后调用本函数；
    多级审批流/双人复核等复杂场景仍建议走内部审批界面（approval.py）。
    """
    from app.api.v1.approval import _create_notification, _generate_ticket_id, _trigger_chunks_vectorization
    from app.core.item_status_machine import InvalidTransitionError, transition_status
    from app.models.analytics import AuditLog  # noqa: F401  确保模型注册（SQLite create_all）
    from app.models.approval import ApprovalAssignee, ApprovalRecord, ApprovalRequest
    from app.models.knowledge import DocumentAccessToken, KnowledgeItem
    from app.models.user import User  # noqa: F401  审批人解析用
    from app.services.audit_classification import audit_classification_event, build_token_detail

    try:
        rid = uuid.UUID(str(approval_request_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("approval_request_id 非法")
    req = (await db.execute(
        select(ApprovalRequest).where(ApprovalRequest.id == rid)
    )).scalars().first()
    if req is None:
        raise LookupError("审批请求不存在")
    # 状态合法性校验（对齐 approval.py：pending / partially_approved 可处理）
    if req.status not in ("pending", "partially_approved"):
        raise ValueError(f"该审批已处理（当前状态: {req.status}）")
    if result not in ("approved", "rejected"):
        raise ValueError("result 必须为 approved 或 rejected")
    # kb_deletion（知识库删除）需走 approval.py 单条审批完成物理删除，OA 回调不处理该类型
    if req.request_type == "kb_deletion":
        raise ValueError("知识库删除审批不支持 OA 回调处理")

    approver_id = await _resolve_approver_user_id(db, approver)
    ticket_id = _generate_ticket_id(str(req.id), req.created_at)
    type_label = {"knowledge_item": "知识条目", "qa_pairs": "QA对批量", "qa_deletion": "QA对删除",
                  "document_access": "文档访问", "batch_upload": "批量上传",
                  "knowledge_deletion": "知识删除", "kb_deletion": "知识库删除"}.get(req.request_type, req.request_type)

    if result == "approved":
        req.status = "approved"
        req.completed_at = datetime.utcnow()
        req.current_assignee_id = None
        await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == req.id))
        if req.request_type == "document_access":
            # 令牌/授权生成（复用 approval.py 的 30 分钟访问令牌逻辑）
            acr = req.auto_check_result or {}
            access_type = acr.get("access_type", "preview")
            token = DocumentAccessToken(
                request_id=req.id,
                user_id=req.submitter_id,
                knowledge_id=req.knowledge_id,
                access_type=access_type,
                expires_at=datetime.utcnow() + timedelta(minutes=30),
                status="active",
            )
            db.add(token)
            await db.flush()
            await audit_classification_event(
                action="token_issued",
                user_id=approver_id,
                tenant_id=None,
                resource_type="document_access_token",
                resource_id=token.id,
                detail=build_token_detail(
                    token_behavior="document_access",
                    classification=(acr.get("classification") or "internal"),
                    kb_id=acr.get("kb_id"),
                    item_id=req.knowledge_id,
                    access_type=access_type,
                    reason="oa_approval",
                ),
            )
        else:
            # 知识条目类审批：状态推进 approved + 触发向量化（复用 approval.py 辅助）
            item = (await db.execute(
                select(KnowledgeItem).where(KnowledgeItem.id == req.knowledge_id)
            )).scalars().first()
            if item is not None:
                try:
                    item.status = transition_status(item.status, "approved")
                except InvalidTransitionError:
                    pass
                _trigger_chunks_vectorization(req.knowledge_id)
        await _create_notification(
            db, req.submitter_id, "审批已通过（OA 回调）",
            f"审批 {ticket_id}（类型：{type_label}）已由 OA 流程通过",
            "approval_approved", req.id,
        )
    else:
        # rejected：对齐 reject_request 的终态处理
        req.status = "rejected"
        req.completed_at = datetime.utcnow()
        req.current_assignee_id = None
        await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == req.id))
        item = (await db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == req.knowledge_id)
        )).scalars().first()
        if item is not None:
            try:
                item.status = transition_status(item.status, "rejected")
            except InvalidTransitionError:
                pass
        await _create_notification(
            db, req.submitter_id, "审批已驳回（OA 回调）",
            f"审批 {ticket_id}（类型：{type_label}）已被 OA 流程驳回",
            "approval_rejected", req.id,
        )

    # 审批操作留痕（ApprovalRecord；外部审批人解析失败则跳过，不影响主流程）
    if approver_id is not None:
        record = ApprovalRecord(
            request_id=req.id,
            approver_id=approver_id,
            step=req.current_step,
            action=result,
            comment=comment or "",
        )
        db.add(record)
    # 落审计（oa_approval）
    await audit_classification_event(
        action="oa_approval",
        user_id=approver_id,
        tenant_id=None,
        resource_type="approval_request",
        resource_id=req.id,
        detail={
            "approval_request_id": str(req.id),
            "result": result,
            "approver": approver,
            "comment": comment,
            "request_type": req.request_type,
        },
    )
    await db.commit()
    return {"approval_request_id": str(req.id), "result": result, "status": req.status}


# ==================== 3. DLP/加密网关对接（预留） ====================

async def record_dlp_report(db: AsyncSession, *, user, action, object_, severity, detail=None) -> dict:
    """DLP/加密网关事件上报落审计（最小实现）

    入参：{user, action, object, severity}（见 DLP 标准事件模型），detail 为扩展字段。
    落 AuditLog（action=dlp_report），失败静默不阻断上报接口。

    对接方式（生产）：加密网关/终端管控（如防泄漏终端、打印/外发管控）把脱敏后的
    DLP 事件推送到本接口，由网关侧完成鉴权与传输加密；本函数仅负责审计落库，
    后续可扩展为告警/阻断联动。
    """
    from app.services.audit_classification import audit_classification_event
    result = await audit_classification_event(
        action="dlp_report",
        user_id=None,
        tenant_id=None,
        resource_type="dlp",
        detail={
            "user": user,
            "action": action,
            "object": object_,
            "severity": severity,
            **(detail or {}),
        },
    )
    return {"recorded": True}
