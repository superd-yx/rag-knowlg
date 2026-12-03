"""
审批系统 API
"""
import asyncio
import hashlib
import os
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.database import get_db
from app.core.item_status_machine import InvalidTransitionError, transition_status
from app.core.logging import logger
from app.core.security import create_file_access_token, get_current_user
from app.models.approval import ApprovalAssignee, ApprovalRecord, ApprovalRequest, ApprovalWorkflow
from app.models.department import Department
from app.models.knowledge import KnowledgeBase, KnowledgeBaseMember, KnowledgeItem, QAPair
from app.models.user import User
from app.schemas import ApiResponse, ApprovalActionRequest, to_utc_iso

router = APIRouter()


async def _enrich_steps_approvers(
    db: AsyncSession, steps: list, tenant_id: uuid.UUID | None = None
) -> list:
    """批量解析 workflow.steps 每步的审批人详情，返回每步加 approvers 的 dict 副本

    一次查 User 构建 id→{id,name,employee_no} 映射，保持每步原有字段与 index 顺序。
    前端 stepsItems 读 s.approvers；/pending /history 的 workflow_steps 同样走此函数。

    - approver_ids 优先：step 有非空 approver_ids 时 approvers 取这些用户
    - 否则回退 step.role：取该 role 的 active 用户（tenant_id 非空时限定同租户）
    - tenant_id 为新增可选参数，保持向后兼容（调用方可不传）
    """
    if not steps:
        return []
    all_user_ids: set[uuid.UUID] = set()
    all_roles: set[str] = set()
    for step in steps:
        if not isinstance(step, dict):
            continue
        for uid in (step.get("approver_ids") or []):
            try:
                all_user_ids.add(uuid.UUID(str(uid)))
            except (ValueError, TypeError):
                continue
        role = step.get("role")
        if isinstance(role, str) and role.strip():
            all_roles.add(role.strip())
    users_map: dict[str, dict] = {}
    if all_user_ids:
        users_result = await db.execute(select(User).where(User.id.in_(all_user_ids)))
        for u in users_result.scalars().all():
            users_map[str(u.id)] = {
                "id": str(u.id),
                "name": u.display_name or u.username,
                "employee_no": u.employee_no,
            }
    # role → [用户详情]，一次查库避免逐步查询
    roles_map: dict[str, list[dict]] = {}
    if all_roles:
        role_query = select(User).where(User.role.in_(all_roles), User.status == "active")
        if tenant_id is not None:
            role_query = role_query.where(User.tenant_id == tenant_id)
        role_result = await db.execute(role_query)
        for u in role_result.scalars().all():
            roles_map.setdefault(u.role, []).append({
                "id": str(u.id),
                "name": u.display_name or u.username,
                "employee_no": u.employee_no,
            })
    enriched = []
    for step in steps:
        step_dict = dict(step) if isinstance(step, dict) else (step or {})
        approver_ids = step_dict.get("approver_ids") or []
        if approver_ids:
            # 保持现有优先级：显式 approver_ids 优先于 role
            step_dict["approvers"] = [
                users_map[str(uid)] for uid in approver_ids if str(uid) in users_map
            ]
        else:
            role = step_dict.get("role")
            role_key = role.strip() if isinstance(role, str) else ""
            step_dict["approvers"] = list(roles_map.get(role_key) or [])
        enriched.append(step_dict)
    return enriched


def _build_scope_user_query(scope: str, tenant_id: uuid.UUID | None):
    """构造"审批人范围"对应的在职用户查询。

    候选列表接口与审批流配置校验共用此函数，确保"能选谁"与"谁合法"口径一致。
    - kb_admin：知识库 kb_admin 成员（同一用户可能命中多个库，调用方需去重）
    - dept_leader：部门负责人（departments.leader_id）
    - any：全部在职用户（不限范围）
    tenant_id 为 None 时不加租户过滤（super_admin 跨租户场景）。
    """
    if scope == "kb_admin":
        query = (
            select(User)
            .join(KnowledgeBaseMember, KnowledgeBaseMember.user_id == User.id)
            .join(KnowledgeBase, KnowledgeBase.id == KnowledgeBaseMember.kb_id)
            .where(KnowledgeBaseMember.role == "kb_admin", User.status == "active")
        )
        if tenant_id is not None:
            query = query.where(KnowledgeBase.tenant_id == tenant_id, User.tenant_id == tenant_id)
        return query
    if scope == "dept_leader":
        leader_ids = select(Department.leader_id).where(Department.leader_id.isnot(None))
        query = select(User).where(User.status == "active", User.id.in_(leader_ids))
        if tenant_id is not None:
            query = query.where(User.tenant_id == tenant_id)
        return query
    query = select(User).where(User.status == "active")
    if tenant_id is not None:
        query = query.where(User.tenant_id == tenant_id)
    return query


_SCOPE_LABELS = {"kb_admin": "知识库管理员及以上", "dept_leader": "部门主管"}


async def _validate_workflow_steps(db: AsyncSession, steps: list, tenant_id: uuid.UUID) -> None:
    """校验审批流步骤配置

    - 每步必须 dict、有非空 name、type ∈ {manual, auto}
    - manual 步骤必须满足 approver_ids（非空 list、元素为合法 UUID）或 role（非空 str）至少其一
    - approver_ids 中用户必须存在、同租户、status=active
    - approver_scope 若传值须 ∈ {kb_admin, dept_leader, any}（缺省按 any 处理）
    - approver_scope 非 any 时，所选 approver_ids 必须落在该范围内（服务端强制，防止绕过前端直接提交）
    """
    if not steps:
        raise HTTPException(status_code=400, detail="审批流至少需要一个步骤")
    # 范围 → 允许的用户 id 集合（按需查询并缓存，避免多步重复查库）
    scope_user_ids: dict[str, set[uuid.UUID]] = {}
    for i, step in enumerate(steps):
        idx = i + 1
        if not isinstance(step, dict):
            raise HTTPException(status_code=400, detail=f"第 {idx} 步格式错误")
        name = step.get("name")
        if not name or not str(name).strip():
            raise HTTPException(status_code=400, detail=f"第 {idx} 步缺少名称")
        stype = step.get("type")
        if stype not in ("manual", "auto"):
            raise HTTPException(status_code=400, detail=f"第 {idx} 步 type 无效")
        # 审批人范围：仅允许 kb_admin/dept_leader/any，未传视为 any
        approver_scope = step.get("approver_scope")
        if approver_scope is not None and approver_scope not in ("kb_admin", "dept_leader", "any"):
            raise HTTPException(status_code=400, detail=f"第 {idx} 步审批人范围无效")
        if stype != "manual":
            continue
        approver_ids = step.get("approver_ids") or []
        role = step.get("role")
        has_ids = isinstance(approver_ids, list) and len(approver_ids) > 0
        has_role = isinstance(role, str) and bool(role.strip())
        if not (has_ids or has_role):
            raise HTTPException(status_code=400, detail=f"第 {idx} 步 manual 必须配置审批人或角色")
        if not has_ids:
            continue
        user_ids = []
        for uid in approver_ids:
            try:
                user_ids.append(uuid.UUID(str(uid)))
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail=f"第 {idx} 步审批人 ID 非法")
        if not user_ids:
            raise HTTPException(status_code=400, detail=f"第 {idx} 步审批人 ID 非法")
        users_result = await db.execute(select(User).where(User.id.in_(user_ids)))
        user_map = {u.id: u for u in users_result.scalars().all()}
        for uid in user_ids:
            u = user_map.get(uid)
            if not u or str(u.tenant_id) != str(tenant_id) or u.status != "active":
                raise HTTPException(status_code=400, detail="审批人不存在或不在本租户")
        # 服务端强制：scope 非 any 时，所选审批人必须落在该范围内
        scope_key = approver_scope or "any"
        if scope_key != "any":
            if scope_key not in scope_user_ids:
                scope_result = await db.execute(_build_scope_user_query(scope_key, tenant_id))
                scope_user_ids[scope_key] = {u.id for u in scope_result.scalars().all()}
            allowed = scope_user_ids[scope_key]
            if any(uid not in allowed for uid in user_ids):
                label = _SCOPE_LABELS.get(scope_key, scope_key)
                raise HTTPException(
                    status_code=400,
                    detail=f"第 {idx} 步审批人超出所选范围（{label}）",
                )


def _trigger_qa_vectorization(knowledge_id: uuid.UUID, qa_ids: list) -> None:
    """审批通过后异步触发 QA 对向量化（失败不阻塞审批流程）"""
    try:
        from app.workers.embedding_task import embed_qa_pairs_task
        embed_qa_pairs_task.delay(str(knowledge_id), [str(qid) for qid in qa_ids])
        logger.info(f"已触发 QA 向量化: knowledge_id={knowledge_id}, qa_ids={qa_ids}")
    except Exception as e:
        logger.warning(f"触发 QA 向量化失败（不阻塞审批）: {e}")


def _trigger_chunks_vectorization(knowledge_id: uuid.UUID) -> None:
    """审批通过后异步触发文档切片向量化（失败不阻塞审批流程）

    若文档已在上传时向量化过（status='indexed'），重复执行 embed_chunks_task 会重复写入向量。
    当前实现接受这一重复（检索去重由 RRF 融合 + chunk_id 唯一性兜底），优先保证审批通过后内容一定可被检索。
    """
    try:
        from app.workers.embedding_task import embed_chunks_task
        embed_chunks_task.delay(str(knowledge_id))
        logger.info(f"已触发文档向量化: knowledge_id={knowledge_id}")
    except Exception as e:
        logger.warning(f"触发文档向量化失败（不阻塞审批）: {e}")


def _promote_approved_if_indexed(item) -> bool:
    """需求2：审批通过时按条目加工状态决定是否推进 approved（仅向量化入库完成才置已通过）

    上传链路在发布时即派发向量化任务，「向量化」与「审批」并行，因此审批通过时
    条目可能仍在解析/向量化中。规则：

    - indexed：向量化已完成 → 置为 approved（与原有行为一致）
    - pending/parsed：解析/向量化进行中 → 保持原状态不动，记录日志，由 worker 完成后推进
    - failed：解析/向量化失败 → 保持不动（等用户重试，重试成功后由 worker 推进），不抛异常
    - 其它状态（如 draft）：不在受控集合内，返回 False，由调用方按原有逻辑处理
      （普通分支抛 409；密级降级分支忽略 InvalidTransitionError）

    返回 True 表示已按规则处理（调用方无需再修改 item.status）；False 表示需回退原逻辑。
    """
    if item.status == "indexed":
        item.status = transition_status(item.status, "approved")
        return True
    if item.status in ("pending", "parsed"):
        logger.info(
            f"审批通过但条目尚未完成向量化，保持 {item.status}，"
            f"待向量化完成后由 worker 推进 approved: item_id={item.id}"
        )
        return True
    if item.status == "failed":
        logger.info(
            f"审批通过但条目处于 failed（解析/向量化失败），保持不动，"
            f"待用户重试成功后由 worker 推进 approved: item_id={item.id}"
        )
        return True
    return False


def _trigger_graph_build(knowledge_id: uuid.UUID, title: str, tags: list | None = None) -> None:
    """审批通过后异步触发知识图谱构建（失败不阻塞审批流程）

    从 KnowledgeItem.title + tags 抽取实体写入 Neo4j，
    使知识图谱检索（RAG 第三路）能够召回该知识项。
    与 _trigger_chunks_vectorization 同模式，仅触发不等待。
    """
    try:
        from app.workers.graph_builder import trigger_graph_build
        trigger_graph_build(knowledge_id, title, tags or [])
        logger.info(f"已触发知识图谱构建: knowledge_id={knowledge_id}")
    except Exception as e:
        logger.warning(f"触发知识图谱构建失败（不阻塞审批）: {e}")


async def _create_notification(
    db: AsyncSession,
    user_id: uuid.UUID,
    title: str,
    content: str,
    notification_type: str = "info",
    request_id: uuid.UUID | None = None,
) -> None:
    """创建审批通知（失败不阻塞主流程）"""
    try:
        from app.models.approval import ApprovalNotification
        notification = ApprovalNotification(
            user_id=user_id,
            request_id=request_id,
            title=title,
            content=content,
            notification_type=notification_type,
        )
        db.add(notification)
        await db.flush()
    except Exception as e:
        logger.warning(f"创建审批通知失败（不阻塞主流程）: {e}")


class DelegateRequest(BaseModel):
    """Part B: 转审请求体"""
    delegate_to_id: str = Field(..., description="目标审批人 user_id")
    reason: str = Field(..., min_length=1, max_length=500, description="转审理由")


def _generate_ticket_id(request_id: str, created_at: datetime | None) -> str:
    """根据 request_id 和 created_at 生成可读的审批电子流 ID

    格式: APR{YYYYMMDDHHmmss}{6位hash大写}，如 APR20260718143025AB12CD
    """
    ts = created_at.strftime('%Y%m%d%H%M%S') if created_at else '00000000000000'
    hash_part = hashlib.md5(str(request_id).encode()).hexdigest()[:6].upper()
    return f'APR{ts}{hash_part}'


# ==================== Task7：软删除后悔期（30 天）====================
_SOFT_DELETE_RETENTION_DAYS = 30


def _deletion_retention_left(deleted_at: datetime | None) -> int:
    """计算软删数据剩余可恢复天数（<0 表示已过后悔期）"""
    if deleted_at is None:
        return -1
    elapsed = max(0, (datetime.utcnow() - deleted_at).total_seconds())
    remain = int(_SOFT_DELETE_RETENTION_DAYS - elapsed / 86400)
    return max(0, remain)


async def _write_lifecycle_restore_audit(
    db: AsyncSession,
    resource_type: str,
    resource_id: uuid.UUID,
    approval_req: ApprovalRequest,
    current_user: dict,
    detail: dict,
) -> None:
    """写恢复审计（action=lifecycle_restore，失败静默不阻断）"""
    try:
        from app.models.analytics import AuditLog
        db.add(AuditLog(
            user_id=uuid.UUID(current_user["user_id"]),
            tenant_id=None,
            action="lifecycle_restore",
            resource_type=resource_type,
            resource_id=resource_id,
            detail={
                "approval_request_id": str(approval_req.id),
                "request_type": approval_req.request_type,
                **detail,
            },
        ))
        await db.flush()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[Task7] 恢复审计写入失败（静默）: {e}")


async def _check_restore_permission(
    db: AsyncSession, approval_req: ApprovalRequest, current_user: dict
) -> None:
    """恢复权限校验：super_admin/admin 放行；否则提交人本人 或 目标条目所属 KB 的 kb_admin。

    与审批历史查看（_check_approval_preview_permission）口径一致：提交人/审批处理人/知识库管理员可见并
    可操作恢复；租户归属通过目标条目所属知识库隐式约束（kb_admin 必须是该库成员，跨租户不可见）。
    """
    if current_user.get("role") in ("super_admin", "admin"):
        return
    user_id = uuid.UUID(current_user["user_id"])
    if approval_req.submitter_id == user_id:
        return
    if approval_req.knowledge_id is not None:
        item = (await db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id)
        )).scalar_one_or_none()
        if item is not None:
            from app.api.v1.knowledge import _check_kb_member
            member = await _check_kb_member(db, item.kb_id, current_user)
            if member is not None and member.role == "kb_admin":
                return
    raise HTTPException(status_code=403, detail="无权限恢复该删除数据")


# 审批类型 → 优先级（对齐前端 APPROVAL_TYPE_META：删除类高、发布/QA类中、权限类低）
_PRIORITY_BY_TYPE = {
    'knowledge_deletion': 'high',
    'qa_deletion': 'high',
    'kb_deletion': 'high',
    'knowledge_item': 'medium',
    'qa_pairs': 'medium',
    'document_access': 'low',
}
_PRIORITY_ORDER = {'high': 0, 'medium': 1, 'low': 2}
# 优先级 → 可过滤的编译器类型集合（删除类=high 等）
_PRIORITY_TYPES = {
    'high': {'knowledge_deletion', 'qa_deletion', 'kb_deletion'},
    'medium': {'knowledge_item', 'qa_pairs'},
    'low': {'document_access'},
}


def _priority_of(request_type: str | None) -> str:
    return _PRIORITY_BY_TYPE.get(request_type or '', 'medium')


def _priority_state_key(state) -> str:
    """把优先级字符串归一为 'high'/'medium'/'low'，用于列表过滤比较。"""
    s = (state or 'medium').lower()
    return s if s in _PRIORITY_ORDER else 'medium'


def _check_tenant_access(resource_tenant_id, current_user):
    """S-5: 租户归属校验，越权返回 404（不泄露存在性）"""
    if current_user.get("role") == "super_admin":
        return
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None or str(resource_tenant_id) != str(user_tenant):
        raise HTTPException(status_code=404, detail="资源不存在")


def _require_workflow_admin(current_user: dict = Depends(get_current_user)) -> dict:
    """审批流写接口鉴权：仅 admin / super_admin / tenant_admin 可配置审批流。

    作为 FastAPI 依赖使用，校验失败抛 403。
    """
    if current_user.get("role") in ("super_admin", "admin", "tenant_admin"):
        return current_user
    raise HTTPException(status_code=403, detail="无权限管理审批流")


def _user_tenant_filter(current_user):
    """S-5: 获取当前用户的租户 UUID；非 super_admin 且无租户时返回 None（用于过滤空集）"""
    if current_user.get("role") == "super_admin":
        return None
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None:
        return None
    return uuid.UUID(user_tenant)


async def _check_approver_permission(db: AsyncSession, approval_req: ApprovalRequest, current_user: dict) -> bool:
    """Part B: 校验当前用户是否是当前步骤的审批人

    - super_admin 直接放行（管理需要）
    - 否则要求 current_assignee_id == 当前用户 OR 在 approval_assignees 中
    """
    if current_user.get("role") == "super_admin":
        return True
    user_id = uuid.UUID(current_user["user_id"])
    if approval_req.current_assignee_id == user_id:
        return True
    result = await db.execute(
        select(ApprovalAssignee).where(
            ApprovalAssignee.request_id == approval_req.id,
            ApprovalAssignee.user_id == user_id,
        )
    )
    return result.scalars().first() is not None


async def _check_approval_preview_permission(
    db: AsyncSession,
    approval_req: ApprovalRequest,
    item: KnowledgeItem,
    kb: KnowledgeBase,
    current_user: dict,
) -> bool:
    """审批流内容/文件预览权限校验（权限隔离强化）

    以下任一方可查看审批内容（含 QA 对上下文与 file_url 文件预览）：
    ① 全局 admin / super_admin（全可见）
    ② 提交人 submitter（自己上传文档的人，必须放行——即使非 KB 成员）
    ③ 当前审批处理人 current_assignee 或审批人池（approval_assignees）
    ④ 该条目所属 KB 的成员（_check_kb_member 非 None，含全局 admin 虚拟成员）
    否则返回 False，调用方抛 403「无权限查看该审批内容」。
    """
    if current_user.get("role") in ("super_admin", "admin"):
        return True
    user_id = uuid.UUID(current_user["user_id"])
    if approval_req.submitter_id == user_id:
        return True
    if approval_req.current_assignee_id == user_id:
        return True
    result = await db.execute(
        select(ApprovalAssignee.id).where(
            ApprovalAssignee.request_id == approval_req.id,
            ApprovalAssignee.user_id == user_id,
        ).limit(1)
    )
    if result.scalar_one_or_none() is not None:
        return True
    # 该条目所属 KB 的成员（含全局 admin/super_admin 虚拟成员）
    from app.api.v1.knowledge import _check_kb_member
    member = await _check_kb_member(db, kb.id, current_user)
    return member is not None


async def _resolve_next_assignees(
    db: AsyncSession, workflow_steps: list, next_step: int, tenant_id: uuid.UUID | None
) -> tuple[uuid.UUID | None, list[uuid.UUID]]:
    """Part B: 解析下一步审批人，返回 (current_assignee_id, [assignee_user_ids])

    - 优先用 step.approver_ids（多人审批）
    - 兜底按 step.role 查 active 用户
    - 都没有则 (None, [])
    """
    if next_step >= len(workflow_steps) or next_step < 0:
        return None, []
    step_cfg = workflow_steps[next_step] or {}
    approver_ids = step_cfg.get("approver_ids") or []
    if approver_ids:
        user_ids = []
        for uid in approver_ids:
            try:
                user_ids.append(uuid.UUID(str(uid)))
            except (ValueError, TypeError):
                continue
        return (user_ids[0] if user_ids else None), user_ids
    role = step_cfg.get("role")
    if role:
        query = select(User).where(User.role == role, User.status == "active")
        if tenant_id is not None:
            query = query.where(User.tenant_id == tenant_id)
        result = await db.execute(query)
        users = result.scalars().all()
        if users:
            user_ids = [u.id for u in users]
            return user_ids[0], user_ids
    return None, []


async def _rebuild_assignees(
    db: AsyncSession, request_id: uuid.UUID, step: int, user_ids: list[uuid.UUID]
) -> None:
    """Part B: 重建审批指派记录——删除当前请求的全部 assignees，插入新 step 的 user_ids"""
    await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))
    for uid in user_ids:
        db.add(ApprovalAssignee(
            request_id=request_id,
            step=step,
            user_id=uid,
        ))


def _find_first_manual_step(steps: list) -> int:
    """Part B: 找到第一个 manual 步骤的索引，用于提交审批时跳过 auto 步骤；找不到返回 -1"""
    for i, s in enumerate(steps or []):
        if (s or {}).get("type") == "manual":
            return i
    return -1


async def _resolve_fallback_assignees(
    db: AsyncSession, tenant_id: uuid.UUID | None
) -> tuple[uuid.UUID | None, list[uuid.UUID]]:
    """审批处理人指派兜底：正常解析不到审批人时，取租户/全局的 approver，其次 admin。

    回退候选顺序：
      1) 租户内 role='approver' 且 status='active'（tenant_id 非空时限定同租户）
      2) 租户内 role in ('admin','super_admin','tenant_admin') 且 status='active'
      3) 均无 → (None, [])（不抛异常，仅 logger.warning）
    """
    def _query(roles: list[str]):
        q = select(User).where(User.role.in_(roles), User.status == "active")
        if tenant_id is not None:
            q = q.where(User.tenant_id == tenant_id)
        return q

    try:
        users = (await db.execute(_query(["approver"]))).scalars().all()
        if not users:
            users = (await db.execute(_query(["admin", "super_admin", "tenant_admin"]))).scalars().all()
        if not users:
            logger.warning(f"[approval] 无可指派审批人（approver/admin 均空，tenant_id={tenant_id}）")
            return None, []
        user_ids = [u.id for u in users]
        return user_ids[0], user_ids
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[approval] 兜底指派审批人失败: {e}")
        return None, []


async def init_request_assignees(
    db: AsyncSession, approval_req, tenant_id: uuid.UUID | None = None
) -> None:
    """审批请求创建后初始化当前处理人与审批人池（治理整改：修复「待审批不可见」）

    定位 workflow 首个 manual 步骤（跳过 auto），解析该步审批人并回填：
    `approval_req.current_assignee_id` + `approval_assignees`（ApprovalAssignee 行）。
    - 正常解析（approver_ids / step.role）得不到任何可指派用户时，走兜底回退
      （租户 approver → admin），杜绝审批悬空 current_assignee_id=None。
    - 无 workflow / 无 steps / 无 manual 步骤时静默跳过（不抛异常）。
    幂等：直接追加 ApprovalAssignee，调用方负责确保已 flush 出 request_id。
    """
    try:
        if not approval_req.workflow_id:
            return
        wf_result = await db.execute(
            select(ApprovalWorkflow).where(ApprovalWorkflow.id == approval_req.workflow_id)
        )
        wf = wf_result.scalar_one_or_none()
        workflow_steps = list(wf.steps) if (wf and wf.steps) else []
        if not workflow_steps:
            return
        first_manual = _find_first_manual_step(workflow_steps)
        if first_manual < 0:
            return  # 无 manual 步骤则无需指派审批人
        step = first_manual
        current_assignee_id, user_ids = await _resolve_next_assignees(
            db, workflow_steps, step, tenant_id
        )
        # 兜底回退：正常解析无审批人时改取租户 approver/admin，避免审批悬空
        if not current_assignee_id:
            current_assignee_id, user_ids = await _resolve_fallback_assignees(db, tenant_id)
        approval_req.current_step = step
        approval_req.current_assignee_id = current_assignee_id
        for uid in user_ids:
            db.add(ApprovalAssignee(
                request_id=approval_req.id,
                step=step,
                user_id=uid,
            ))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[approval] 初始化审批指派失败（不阻断上传）: {e}")


@router.get("/pending", response_model=ApiResponse)
async def list_pending_approvals(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    request_type: str | None = Query(None, description="按审批类型过滤"),
    keyword: str | None = Query(None, description="按知识条目标题搜索"),
    start_date: str | None = Query(None, description="起始日期 (ISO)"),
    end_date: str | None = Query(None, description="截止日期 (ISO)"),
    scope: str | None = Query(None, description="my_submissions: 仅看我提交的"),
    result: str | None = Query(None, description="按结果过滤（pending 列表通常不用）"),
    priority: str | None = Query(None, description="按优先级过滤: high/medium/low"),
    status: str | None = Query(None, description="按状态过滤（scope=my_submissions 时对我提交的全部状态生效；缺省为待审批）"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取待审批列表

    Task 10.1 (BREAKING): 仅返回当前用户是 current_assignee_id 或在 approval_assignees 中的请求；
    super_admin 可见全部。
    Task 10.2: 响应追加 current_assignee_name / current_assignee_employee_no。

    增强:
    - 支持 request_type / keyword / start_date / end_date 过滤搜索
    - scope="my_submissions" 时返回当前用户自己提交的待审批请求（含 super_admin）
    """
    submitter = aliased(User)
    current_assignee = aliased(User)

    # M2: 默认"待审批"包含 partially_approved（双人复核中间态，等待其余审批人复核）
    if scope == "my_submissions" and status:
        _status_cond = ApprovalRequest.status == status
    else:
        _status_cond = ApprovalRequest.status.in_(["pending", "partially_approved"])

    query = select(
        ApprovalRequest,
        submitter.username.label("submitter_username"),
        submitter.display_name.label("submitter_display"),
        current_assignee.display_name.label("current_assignee_name"),
        current_assignee.employee_no.label("current_assignee_employee_no"),
        current_assignee.username.label("current_assignee_username"),
        KnowledgeItem.title.label("knowledge_title"),
        # 需求1：随查询带出条目加工状态，供响应 item_status 使用（避免循环内逐条查库）
        KnowledgeItem.status.label("knowledge_status"),
        KnowledgeBase.name.label("kb_name"),
        ApprovalWorkflow.steps.label("workflow_steps"),
        ApprovalWorkflow.name.label("workflow_name"),
        KnowledgeBase.tenant_id.label("kb_tenant_id"),
    ).join(
        submitter, ApprovalRequest.submitter_id == submitter.id
    # kb_deletion 请求无 knowledge_id（知识库级删除），经 kb_id 关联知识库，故均用外连接
    ).outerjoin(
        KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
    ).outerjoin(
        KnowledgeBase, or_(KnowledgeItem.kb_id == KnowledgeBase.id, ApprovalRequest.kb_id == KnowledgeBase.id)
    ).outerjoin(
        ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id
    ).outerjoin(
        current_assignee, ApprovalRequest.current_assignee_id == current_assignee.id
    ).where(_status_cond)

    count_query = select(func.count()).select_from(ApprovalRequest).where(
        _status_cond
    )

    # S-5: 非超管仅查看本租户提交的审批
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(submitter.tenant_id == user_tenant)
        count_query = count_query.join(submitter, ApprovalRequest.submitter_id == submitter.id).where(
            submitter.tenant_id == user_tenant
        )
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_query = count_query.where(False)

    if scope == "my_submissions":
        # 仅返回当前用户自己提交的待审批请求（含 super_admin）
        user_id = uuid.UUID(current_user["user_id"])
        query = query.where(ApprovalRequest.submitter_id == user_id)
        count_query = count_query.where(ApprovalRequest.submitter_id == user_id)
    else:
        # Task 10.1: 非超管仅返回当前用户是处理人的请求（current_assignee_id 命中 OR 在 approval_assignees 中）
        if current_user.get("role") != "super_admin":
            user_id = uuid.UUID(current_user["user_id"])
            assignee_exists = select(ApprovalAssignee).where(
                ApprovalAssignee.request_id == ApprovalRequest.id,
                ApprovalAssignee.user_id == user_id,
            ).exists()
            assignee_filter = or_(
                ApprovalRequest.current_assignee_id == user_id,
                assignee_exists,
            )
            query = query.where(assignee_filter)
            count_query = count_query.where(assignee_filter)

    # 过滤: request_type
    if request_type:
        query = query.where(ApprovalRequest.request_type == request_type)
        count_query = count_query.where(ApprovalRequest.request_type == request_type)

    # 过滤: priority（按类型归类，删除类=high / 发布QA类=medium / 权限类=low）
    if priority:
        pkey = _priority_state_key(priority)
        ptypes = _PRIORITY_TYPES.get(pkey)
        if ptypes:
            query = query.where(ApprovalRequest.request_type.in_(ptypes))
            count_query = count_query.where(ApprovalRequest.request_type.in_(ptypes))

    # 搜索: keyword (匹配知识条目标题)
    if keyword:
        keyword_filter = KnowledgeItem.title.ilike(f"%{keyword}%")
        query = query.where(keyword_filter)
        count_query = count_query.join(
            KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
        ).where(keyword_filter)

    # 过滤: start_date / end_date (按 created_at)
    # 前端发送的是北京时间(UTC+8)日期字符串(YYYY-MM-DD)，数据库存储UTC时间
    # 需要将日期转换为UTC再进行过滤
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="start_date 格式无效")
        # 北京时间00:00 = UTC前一天16:00
        start_dt = start_dt - timedelta(hours=8)
        query = query.where(ApprovalRequest.created_at >= start_dt)
        count_query = count_query.where(ApprovalRequest.created_at >= start_dt)
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="end_date 格式无效")
        # 北京时间当天结束(次日00:00) = UTC当天16:00，用 < 确保包含整天
        end_dt = (end_dt + timedelta(days=1)) - timedelta(hours=8)
        query = query.where(ApprovalRequest.created_at < end_dt)
        count_query = count_query.where(ApprovalRequest.created_at < end_dt)

    # 过滤: result（审批结果，对应终态 status；history 使用）
    if result:
        query = query.where(ApprovalRequest.status == result)
        count_query = count_query.where(ApprovalRequest.status == result)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(ApprovalRequest.created_at.desc())
    )
    rows = result.all()

    items = []
    for row in rows:
        req = row[0]
        submitter_name = f"{row.submitter_display} {row.submitter_username}" if row.submitter_display else row.submitter_username
        # kb_deletion 类型无条目标题，回退显示知识库名称
        knowledge_title = row.knowledge_title or (row.kb_name if req.request_type == "kb_deletion" else None)

        # 获取当前步骤名称
        steps = row.workflow_steps or []
        enriched_steps = await _enrich_steps_approvers(db, steps, row.kb_tenant_id)
        if req.current_step < len(steps):
            step_name = steps[req.current_step].get("name", f"步骤{req.current_step}")
        else:
            step_name = "已完成"
        # 当前步骤的全部可审批人：复用富化结果（approver_ids 优先，回退 role）；
        # 该步未配置审批人或流程已完成时回退为当前处理人（无则空数组）
        if req.current_step < len(enriched_steps):
            current_step_approvers = list(enriched_steps[req.current_step].get("approvers") or [])
            if not current_step_approvers and req.current_assignee_id:
                current_step_approvers = [{
                    "id": str(req.current_assignee_id),
                    "name": row.current_assignee_name or row.current_assignee_username,
                    "employee_no": row.current_assignee_employee_no,
                }]
        else:
            current_step_approvers = []

        # Phase D: 从 auto_check_result 提取 qa_count
        # 模块 A：document_access 类型提取 access_type / classification / item_title
        auto_result = req.auto_check_result or {}
        qa_count = auto_result.get("qa_count") if isinstance(auto_result, dict) else None
        access_type = auto_result.get("access_type") if isinstance(auto_result, dict) else None
        doc_classification = auto_result.get("classification") if isinstance(auto_result, dict) else None
        doc_item_title = auto_result.get("item_title") if isinstance(auto_result, dict) else None
        # M8: edit 授权申请参数（时长/原因，供审批列表/详情展示）
        edit_reason = auto_result.get("reason") if isinstance(auto_result, dict) else None
        edit_duration_days = auto_result.get("duration_days") if isinstance(auto_result, dict) else None

        items.append({
            "id": str(req.id),
            "ticket_id": _generate_ticket_id(str(req.id), req.created_at),
            "workflow_id": str(req.workflow_id),
            "knowledge_id": str(req.knowledge_id) if req.knowledge_id else None,
            "submitter_id": str(req.submitter_id),
            "status": req.status,
            "current_step": req.current_step,
            "submitter_name": submitter_name,
            "knowledge_title": knowledge_title,
            # 需求1：知识条目类型返回条目加工状态；其它类型/条目已删除返回 null
            "item_status": row.knowledge_status if req.request_type == "knowledge_item" else None,
            "current_step_name": step_name,
            "current_step_approvers": current_step_approvers,
            "workflow_steps": enriched_steps,
            "remind_count": req.remind_count,
            "workflow_name": row.workflow_name,
            "request_type": req.request_type,
            "priority": _priority_of(req.request_type),
            "qa_count": qa_count,
            "access_type": access_type,
            "doc_classification": doc_classification,
            "doc_item_title": doc_item_title,
            # M8: edit 授权申请参数
            "edit_reason": edit_reason,
            "edit_duration_days": edit_duration_days,
            "current_assignee_id": str(req.current_assignee_id) if req.current_assignee_id else None,
            "current_assignee_name": row.current_assignee_name or row.current_assignee_username,
            "current_assignee_employee_no": row.current_assignee_employee_no,
            # M2: 双人复核进度（document_access secret 审批）
            "required_approvals": req.required_approvals,
            "approved_by_ids": [str(x) for x in (req.approved_by_ids or [])],
            "created_at": to_utc_iso(req.created_at),
            "updated_at": to_utc_iso(req.updated_at),
            "completed_at": to_utc_iso(req.completed_at) if req.completed_at else None,
            "batch_group": str(req.batch_group) if hasattr(req, 'batch_group') and req.batch_group else None,
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.get("/history", response_model=ApiResponse)
async def list_approval_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    request_type: str | None = Query(None, description="按审批类型过滤"),
    keyword: str | None = Query(None, description="按知识条目标题搜索"),
    start_date: str | None = Query(None, description="起始日期 (ISO)"),
    end_date: str | None = Query(None, description="截止日期 (ISO)"),
    result: str | None = Query(None, description="按结果过滤: approved/rejected/recalled/withdrawn"),
    priority: str | None = Query(None, description="按优先级过滤: high/medium/low"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批历史

    Task 10.2: 响应追加 current_assignee_name / current_assignee_employee_no。

    增强: 支持 request_type / keyword / start_date / end_date / result 过滤搜索
    """
    submitter = aliased(User)
    current_assignee = aliased(User)

    query = select(
        ApprovalRequest,
        submitter.username.label("submitter_username"),
        submitter.display_name.label("submitter_display"),
        current_assignee.display_name.label("current_assignee_name"),
        current_assignee.employee_no.label("current_assignee_employee_no"),
        current_assignee.username.label("current_assignee_username"),
        KnowledgeItem.title.label("knowledge_title"),
        # 需求1：随查询带出条目加工状态，供响应 item_status 使用（避免循环内逐条查库）
        KnowledgeItem.status.label("knowledge_status"),
        KnowledgeBase.name.label("kb_name"),
        ApprovalWorkflow.steps.label("workflow_steps"),
        ApprovalWorkflow.name.label("workflow_name"),
        KnowledgeBase.tenant_id.label("kb_tenant_id"),
    ).join(
        submitter, ApprovalRequest.submitter_id == submitter.id
    # kb_deletion 请求无 knowledge_id（知识库级删除），经 kb_id 关联知识库，故均用外连接
    ).outerjoin(
        KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
    ).outerjoin(
        KnowledgeBase, or_(KnowledgeItem.kb_id == KnowledgeBase.id, ApprovalRequest.kb_id == KnowledgeBase.id)
    ).outerjoin(
        ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id
    ).outerjoin(
        current_assignee, ApprovalRequest.current_assignee_id == current_assignee.id
    )

    count_query = select(func.count()).select_from(ApprovalRequest)

    # S-5: 非超管仅查看本人提交的审批历史（保留原有 user_id 过滤，已防止跨租户越权）
    if current_user.get("role") != "super_admin":
        user_id = uuid.UUID(current_user["user_id"])
        query = query.where(ApprovalRequest.submitter_id == user_id)
        count_query = count_query.where(ApprovalRequest.submitter_id == user_id)

    # 过滤: request_type
    if request_type:
        query = query.where(ApprovalRequest.request_type == request_type)
        count_query = count_query.where(ApprovalRequest.request_type == request_type)

    # 过滤: priority（按类型归类，删除类=high / 发布QA类=medium / 权限类=low）
    if priority:
        pkey = _priority_state_key(priority)
        ptypes = _PRIORITY_TYPES.get(pkey)
        if ptypes:
            query = query.where(ApprovalRequest.request_type.in_(ptypes))
            count_query = count_query.where(ApprovalRequest.request_type.in_(ptypes))

    # 搜索: keyword (匹配知识条目标题)
    if keyword:
        keyword_filter = KnowledgeItem.title.ilike(f"%{keyword}%")
        query = query.where(keyword_filter)
        count_query = count_query.join(
            KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
        ).where(keyword_filter)

    # 过滤: start_date / end_date (按 created_at)
    # 前端发送的是北京时间(UTC+8)日期字符串(YYYY-MM-DD)，数据库存储UTC时间
    # 需要将日期转换为UTC再进行过滤
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="start_date 格式无效")
        # 北京时间00:00 = UTC前一天16:00
        start_dt = start_dt - timedelta(hours=8)
        query = query.where(ApprovalRequest.created_at >= start_dt)
        count_query = count_query.where(ApprovalRequest.created_at >= start_dt)
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="end_date 格式无效")
        # 北京时间当天结束(次日00:00) = UTC当天16:00，用 < 确保包含整天
        end_dt = (end_dt + timedelta(days=1)) - timedelta(hours=8)
        query = query.where(ApprovalRequest.created_at < end_dt)
        count_query = count_query.where(ApprovalRequest.created_at < end_dt)

    # 过滤: result（审批结果，对应终态 status；history 使用）
    if result:
        query = query.where(ApprovalRequest.status == result)
        count_query = count_query.where(ApprovalRequest.status == result)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(ApprovalRequest.created_at.desc())
    )
    rows = result.all()

    items = []
    for row in rows:
        req = row[0]
        submitter_name = f"{row.submitter_display} {row.submitter_username}" if row.submitter_display else row.submitter_username
        # kb_deletion 类型无条目标题，回退显示知识库名称
        knowledge_title = row.knowledge_title or (row.kb_name if req.request_type == "kb_deletion" else None)

        # 获取当前步骤名称
        steps = row.workflow_steps or []
        enriched_steps = await _enrich_steps_approvers(db, steps, row.kb_tenant_id)
        if req.current_step < len(steps):
            step_name = steps[req.current_step].get("name", f"步骤{req.current_step}")
        else:
            step_name = "已完成"
        # 当前步骤的全部可审批人：复用富化结果（approver_ids 优先，回退 role）；
        # 该步未配置审批人或流程已完成时回退为当前处理人（无则空数组）
        if req.current_step < len(enriched_steps):
            current_step_approvers = list(enriched_steps[req.current_step].get("approvers") or [])
            if not current_step_approvers and req.current_assignee_id:
                current_step_approvers = [{
                    "id": str(req.current_assignee_id),
                    "name": row.current_assignee_name or row.current_assignee_username,
                    "employee_no": row.current_assignee_employee_no,
                }]
        else:
            current_step_approvers = []

        # Phase D: 从 auto_check_result 提取 qa_count
        # 模块 A：document_access 类型提取 access_type / classification / item_title
        auto_result = req.auto_check_result or {}
        qa_count = auto_result.get("qa_count") if isinstance(auto_result, dict) else None
        access_type = auto_result.get("access_type") if isinstance(auto_result, dict) else None
        doc_classification = auto_result.get("classification") if isinstance(auto_result, dict) else None
        doc_item_title = auto_result.get("item_title") if isinstance(auto_result, dict) else None
        # M8: edit 授权申请参数（时长/原因，供审批列表/详情展示）
        edit_reason = auto_result.get("reason") if isinstance(auto_result, dict) else None
        edit_duration_days = auto_result.get("duration_days") if isinstance(auto_result, dict) else None

        items.append({
            "id": str(req.id),
            "ticket_id": _generate_ticket_id(str(req.id), req.created_at),
            "workflow_id": str(req.workflow_id),
            "knowledge_id": str(req.knowledge_id) if req.knowledge_id else None,
            "submitter_id": str(req.submitter_id),
            "status": req.status,
            "current_step": req.current_step,
            "submitter_name": submitter_name,
            "knowledge_title": knowledge_title,
            # 需求1：知识条目类型返回条目加工状态；其它类型/条目已删除返回 null
            "item_status": row.knowledge_status if req.request_type == "knowledge_item" else None,
            "current_step_name": step_name,
            "current_step_approvers": current_step_approvers,
            "workflow_steps": enriched_steps,
            "remind_count": req.remind_count,
            "workflow_name": row.workflow_name,
            "request_type": req.request_type,
            "priority": _priority_of(req.request_type),
            "qa_count": qa_count,
            "access_type": access_type,
            "doc_classification": doc_classification,
            "doc_item_title": doc_item_title,
            # M8: edit 授权申请参数
            "edit_reason": edit_reason,
            "edit_duration_days": edit_duration_days,
            "current_assignee_id": str(req.current_assignee_id) if req.current_assignee_id else None,
            "current_assignee_name": row.current_assignee_name or row.current_assignee_username,
            "current_assignee_employee_no": row.current_assignee_employee_no,
            # M2: 双人复核进度（document_access secret 审批）
            "required_approvals": req.required_approvals,
            "approved_by_ids": [str(x) for x in (req.approved_by_ids or [])],
            "created_at": to_utc_iso(req.created_at),
            "updated_at": to_utc_iso(req.updated_at),
            "completed_at": to_utc_iso(req.completed_at) if req.completed_at else None,
            "batch_group": str(req.batch_group) if hasattr(req, 'batch_group') and req.batch_group else None,
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.get("/{request_id}/qa-pairs", response_model=ApiResponse)
async def list_request_qa_pairs(
    request_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Phase D: 获取审批请求关联的所有 QA 对（用于审批人查看明细）"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # S-5: 通过知识条目→知识库校验租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 权限隔离强化：审批流内 QA 内容仅审批处理人/提交人/该条目 KB 成员可查看
    if not await _check_approval_preview_permission(db, approval_req, item, kb, current_user):
        raise HTTPException(status_code=403, detail="无权限查看该审批内容")

    qa_result = await db.execute(
        select(QAPair).where(QAPair.approval_request_id == request_id).order_by(QAPair.created_at)
    )
    qa_pairs = qa_result.scalars().all()

    return ApiResponse(data={
        "items": [
            {
                "id": str(qa.id),
                "knowledge_id": str(qa.knowledge_id),
                "question": qa.question,
                "answer": qa.answer,
                "qa_type": qa.qa_type,
                "quality_score": qa.quality_score,
                "status": qa.status,
                "ask_count": qa.ask_count,
                "created_at": to_utc_iso(qa.created_at),
            }
            for qa in qa_pairs
        ],
        "total": len(qa_pairs),
    })


@router.get("/{request_id}/item", response_model=ApiResponse)
async def get_request_knowledge_item(
    request_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批请求关联的内容（供审批人查看）

    按 request_type 分流：
    - knowledge_item / document_access：返回知识条目完整内容
    - qa_pairs：返回待审批 QA 对列表 + 所属知识条目信息（仅作上下文展示）
    - qa_deletion：返回待删除 QA 对列表 + 所属知识条目信息（仅作上下文展示，不删除条目）
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # kb_deletion：审批对象为知识库本身（无 knowledge_id），返回知识库信息作为审批上下文
    if approval_req.request_type == "kb_deletion":
        kb = (await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == approval_req.kb_id)
        )).scalar_one_or_none()
        if not kb:
            raise HTTPException(status_code=404, detail="审批请求不存在")
        _check_tenant_access(kb.tenant_id, current_user)
        # 权限隔离：审批内容仅限全局 admin / 提交人 / 当前审批处理人 / 该 KB 成员（item=None 仅作占位）
        if not await _check_approval_preview_permission(db, approval_req, None, kb, current_user):
            raise HTTPException(status_code=403, detail="无权限查看该审批内容")
        item_count = (await db.execute(
            select(func.count()).select_from(KnowledgeItem).where(KnowledgeItem.kb_id == kb.id)
        )).scalar() or 0
        return ApiResponse(data={
            "request_type": approval_req.request_type,
            "knowledge_base": {
                "id": str(kb.id),
                "name": kb.name,
                "description": kb.description,
                "status": kb.status,
                "max_classification": kb.max_classification,
                "allow_secret_preview": kb.allow_secret_preview,
                "allow_secret_download": kb.allow_secret_download,
                "item_count": item_count,
            },
        })

    # 查询知识条目 + 知识库名（qa_pairs / qa_deletion 也需要所属条目作为上下文）
    item_result = await db.execute(
        select(KnowledgeItem, KnowledgeBase.name.label("kb_name"))
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
        .where(KnowledgeItem.id == approval_req.knowledge_id)
    )
    row = item_result.first()
    if not row:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    item, kb_name = row

    # S-5: 租户归属校验
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 权限隔离强化：审批内容/文件预览仅限审批处理人/提交人/该条目 KB 成员
    # （qa_pairs / qa_deletion 分支返回的 QA 上下文同样受此约束）
    if not await _check_approval_preview_permission(db, approval_req, item, kb, current_user):
        raise HTTPException(status_code=403, detail="无权限查看该审批内容")

    # qa_pairs / qa_deletion 类型：返回 QA 对列表 + 所属知识条目信息
    # 审批对象是 QA 对，知识条目仅作为上下文（不会删除知识条目）
    if approval_req.request_type in ("qa_pairs", "qa_deletion"):
        # qa_deletion 只查 pending_deletion 状态；qa_pairs 查关联的所有 QA 对
        if approval_req.request_type == "qa_deletion":
            qa_query = select(QAPair).where(
                QAPair.approval_request_id == request_id,
                QAPair.status == "pending_deletion",
            )
        else:
            qa_query = select(QAPair).where(
                QAPair.approval_request_id == request_id,
            )
        qa_result = await db.execute(qa_query.order_by(QAPair.created_at))
        qa_pairs = qa_result.scalars().all()
        return ApiResponse(data={
            "request_type": approval_req.request_type,
            "knowledge_item": {
                "id": str(item.id),
                "title": item.title,
                "kb_name": kb_name,
                "kb_id": str(item.kb_id),
                "version": item.version,
                "status": item.status,
                "file_type": item.file_type,
            },
            "qa_pairs": [
                {
                    "id": str(qa.id),
                    "knowledge_id": str(qa.knowledge_id),
                    "question": qa.question,
                    "answer": qa.answer,
                    "qa_type": qa.qa_type,
                    "quality_score": qa.quality_score,
                    "status": qa.status,
                    "created_at": to_utc_iso(qa.created_at),
                }
                for qa in qa_pairs
            ],
            "qa_count": len(qa_pairs),
        })

    # 其他类型（knowledge_item / document_access）：返回知识条目完整内容
    # Generate a short-lived file access token for the approver to preview the file
    # 权限隔离强化：token 绑定条目 item_id，防止"拿一个 token 下载任意文件"
    file_url = None
    if item.file_path:
        try:
            file_token = create_file_access_token(uuid.UUID(current_user["user_id"]), str(item.id))
            file_url = f"/api/v1/knowledge/items/{item.id}/file?token={file_token}"
        except Exception:
            file_url = f"/api/v1/knowledge/items/{item.id}/file"

    # 兜底解析：若 content 为空 / 解析失败 / 二进制占位（旧文档 worker 缺解析依赖时上传），
    # 同步读取原始文件重新解析，确保审批预览可正常渲染。
    # 覆盖类型：pptx/ppt（幻灯片）以及 txt/csv/json/md/markdown 等纯文本
    preview_content = item.content
    file_type_lower = (item.file_type or "").lower()
    needs_reparse = (
        file_type_lower in ("pptx", "ppt", "txt", "csv", "json", "md", "markdown")
        and item.file_path
        and os.path.exists(item.file_path)
        and (
            not preview_content
            or preview_content.startswith("[解析失败")
            or preview_content.startswith("[二进制文件")
        )
    )
    if needs_reparse:
        logger.warning(
            f"审批预览兜底解析: item_id={item.id}, file_type={file_type_lower}"
        )

        reparse_ext = "md" if file_type_lower == "markdown" else file_type_lower

        def _reparse_document():
            try:
                from app.api.v1.knowledge import parse_document_content
                with open(item.file_path, "rb") as f:
                    content_bytes = f.read()
                # parse_document_content 为 async 函数（内部无 await），在线程内用 asyncio.run 取回文本
                return asyncio.run(
                    parse_document_content(content_bytes, reparse_ext, item.title or "document")
                )
            except Exception as e:
                logger.warning(f"兜底解析失败: {e}")
                return preview_content
        preview_content = await asyncio.to_thread(_reparse_document)

    return ApiResponse(data={
        "id": str(item.id),
        "title": item.title,
        "content": preview_content,
        "file_type": item.file_type,
        "file_size": item.file_size,
        "file_url": file_url,
        "kb_name": kb_name,
        "kb_id": str(item.kb_id),
        "version": item.version,
        "status": item.status,
        "tags": item.tags or [],
        "created_at": to_utc_iso(item.created_at),
        "updated_at": to_utc_iso(item.updated_at),
    })


@router.post("/{request_id}/approve", response_model=ApiResponse)
async def approve_request(
    request_id: uuid.UUID,
    data: ApprovalActionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """通过审批（Task 12: 支持多级审批流转）

    - 读取 ApprovalWorkflow.steps 判断是否还有下一步
    - 多步流转: current_step += 1, status 保持 pending, 仅记录 ApprovalRecord
    - 最后一步（或无 workflow / steps 为空）: 置 approved, 更新 KnowledgeItem.status

    Task 10.3: 校验当前用户是 current_assignee_id 或在 approval_assignees 中，否则 403；
    推进步骤时根据 workflow.steps[next_step] 设置新 current_assignee_id 并重建 approval_assignees。
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    # M2: partially_approved 为双人复核中间态（secret 第一人已通过，第二人可继续审批）
    if approval_req.status not in ("pending", "partially_approved"):
        raise HTTPException(status_code=400, detail="该审批已处理")
    # M2: 保存进入时的状态（is_final 分支会先置 approved，双人复核分支需基于原始状态判断）
    _orig_status = approval_req.status

    # S-5: 校验审批请求对应知识条目所属知识库的租户归属
    # kb_deletion 请求无 knowledge_id，直接按 kb_id 定位知识库
    if approval_req.request_type == "kb_deletion":
        item = None
        kb_result = await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == approval_req.kb_id)
        )
        kb = kb_result.scalar_one_or_none()
    else:
        item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
        item = item_result.scalar_one_or_none()
        if not item:
            raise HTTPException(status_code=404, detail="审批请求不存在")
        kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
        kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # Task 10.3: 权限校验——必须是当前步骤审批人
    if not await _check_approver_permission(db, approval_req, current_user):
        raise HTTPException(status_code=403, detail="您不是当前步骤的审批人")

    # Task 12.1: 读取 workflow.steps 判断是否还有下一步
    steps: list = []
    workflow = None
    if approval_req.workflow_id:
        wf_result = await db.execute(
            select(ApprovalWorkflow).where(ApprovalWorkflow.id == approval_req.workflow_id)
        )
        workflow = wf_result.scalar_one_or_none()
        if workflow and workflow.steps:
            steps = list(workflow.steps)

    next_step = approval_req.current_step + 1
    # 兼容 workflow.steps 为空或 workflow 不存在的情况：单步审批直接 approved
    is_final = (len(steps) == 0) or (next_step >= len(steps))

    # Task 12.2 / 12.3: 推进 current_step；最后一步才置 approved
    approval_req.current_step = next_step
    # M2: 双人复核中间态标记（第一人通过后进入 partially_approved，不生成令牌）
    dual_control_pending = False
    dual_control_progress: dict | None = None
    if is_final:
        approval_req.status = "approved"
        approval_req.completed_at = datetime.utcnow()
        # 指派清理（current_assignee / assignees）延迟到本分支末尾统一处理：
        # document_access 双人复核中间态（partially_approved）需保留指派供第二人继续复核
        msg = "审批已通过（流程完成）"
        # Phase D: 根据 request_type 决定更新哪个对象的状态
        if approval_req.request_type == "qa_pairs":
            # QA 对批量审批：把所有关联 QAPair 置为 approved
            qa_result = await db.execute(
                select(QAPair).where(QAPair.approval_request_id == request_id)
            )
            approved_qa_ids = []
            for qa in qa_result.scalars().all():
                qa.status = "approved"
                approved_qa_ids.append(qa.id)
            # 触发 QA 对向量化（异步，不阻塞审批响应）
            if approved_qa_ids:
                _trigger_qa_vectorization(approval_req.knowledge_id, approved_qa_ids)
        elif approval_req.request_type == "qa_deletion":
            # QA 删除审批通过：批量软删除所有关联的 pending_deletion 状态 QA 对
            # 仅软删除 QA 对本身，不删除关联的知识条目。
            # 软删（Task7）：置 deleted_at=now + status=deleted + lifecycle_stage=retired，
            # 保留 approval_request_id（restore 接口据此定位被删 QA）与 knowledge_id。
            # 向量切片暂不删除（30 天后悔期内可恢复；期间前台账单查询用 deleted_at IS NULL 隐藏）。
            now_u = datetime.utcnow()
            qa_result = await db.execute(
                select(QAPair).where(
                    QAPair.approval_request_id == request_id,
                    QAPair.status == "pending_deletion",
                )
            )
            deleted_qa_count = 0
            for qa_to_delete in qa_result.scalars().all():
                qa_to_delete.deleted_at = now_u
                qa_to_delete.status = "deleted"
                qa_to_delete.lifecycle_stage = "retired"
                deleted_qa_count += 1
            msg = f"审批已通过（流程完成），已软删除 {deleted_qa_count} 个问答对（30 天内可恢复）"
        elif approval_req.request_type == "document_access":
            # 模块 A：文档访问审批通过，生成 30 分钟有效的 DocumentAccessToken
            # M2: 双人复核——secret 审批需 required_approvals 人复核，第一人通过仅进入 partially_approved 中间态，
            #     不生成令牌；任一人驳回即终态 rejected。
            from app.models.knowledge import DocumentAccessToken
            acr = approval_req.auto_check_result or {}
            access_type = acr.get("access_type", "preview")
            approver_id = uuid.UUID(current_user["user_id"])
            # M2 防勾结：审批人不得是申请人本人
            if approver_id == approval_req.submitter_id:
                raise HTTPException(status_code=403, detail="申请人不能审批自己的访问申请")
            required = approval_req.required_approvals or 1
            already = [str(x) for x in (approval_req.approved_by_ids or [])]
            if required > 1:
                # 同一人不得重复复核
                if str(approver_id) in already:
                    raise HTTPException(status_code=403, detail="您已复核过该申请，请勿重复复核")
                if _orig_status != "partially_approved":
                    # 第一人（或中间人）通过 → 中间态，不生成令牌
                    already.append(str(approver_id))
                    approval_req.approved_by_ids = already
                    approval_req.status = "partially_approved"
                    approval_req.completed_at = None  # 中间态非终态，清除 is_final 分支预设的完成时间
                    dual_control_pending = True
                    dual_control_progress = {
                        "required": required,
                        "approved": len(already),
                    }
                    msg = f"已通过第 {len(already)}/{required} 人复核，等待其余审批人复核"
                else:
                    # 最后一人通过：记录后生成令牌（下方终态逻辑）
                    already.append(str(approver_id))
                    approval_req.approved_by_ids = already
            if not dual_control_pending:
                # 单人通过 / 第二人（或最后一人）通过 → 发授权
                if access_type == "edit":
                    # M8: 编辑授权——写成员授权（kb_editor + expires_at），非令牌
                    from app.core.config import settings as _m8_s
                    from app.models.knowledge import KnowledgeBaseMember
                    _days = acr.get("duration_days") or int(getattr(_m8_s, "EDIT_GRANT_DAYS", 30))
                    _member = (await db.execute(
                        select(KnowledgeBaseMember).where(
                            KnowledgeBaseMember.kb_id == item.kb_id,
                            KnowledgeBaseMember.user_id == approval_req.submitter_id,
                        )
                    )).scalar_one_or_none()
                    _expires_at = datetime.utcnow() + timedelta(days=_days)
                    if _member is None:
                        _member = KnowledgeBaseMember(
                            kb_id=item.kb_id,
                            user_id=approval_req.submitter_id,
                            role="kb_editor",
                            granted_by=approver_id,
                            expires_at=_expires_at,
                        )
                        db.add(_member)
                    else:
                        _member.role = "kb_editor"
                        _member.expires_at = _expires_at
                        _member.granted_by = approver_id
                    await db.flush()
                    # M6: 失效该用户 KB 访问缓存（成员授权变更后重查 DB）
                    from app.services.permission_cache import invalidate_user_kb_access
                    await invalidate_user_kb_access(approval_req.submitter_id)
                    # M7/M8: 审计 member_change（edit 授权授予）
                    from app.services.audit_classification import audit_classification_event
                    await audit_classification_event(
                        action="member_change",
                        user_id=approver_id,
                        tenant_id=kb.tenant_id,
                        resource_type="knowledge_base_member",
                        resource_id=_member.id,
                        detail={
                            "kb_id": str(item.kb_id),
                            "item_id": str(item.id),
                            "user_id": str(approval_req.submitter_id),
                            "role": "kb_editor",
                            "expires_at": _expires_at.isoformat(),
                            "reason": "edit_access_approved",
                            "approval_request_id": str(approval_req.id),
                            "duration_days": _days,
                            "grant_reason": acr.get("reason"),
                        },
                    )
                    msg = "编辑授权审批已通过，已授予编辑权限"
                else:
                    # 单人通过 / 第二人（或最后一人）通过 → 生成 30 分钟访问令牌
                    token = DocumentAccessToken(
                        request_id=approval_req.id,
                        user_id=approval_req.submitter_id,
                        knowledge_id=approval_req.knowledge_id,
                        access_type=access_type,
                        expires_at=datetime.utcnow() + timedelta(minutes=30),
                        status="active",
                    )
                    db.add(token)
                    await db.flush()
                    # M7: 令牌签发埋点（token_issued）
                    from app.services.audit_classification import (
                        audit_classification_event,
                        build_token_detail,
                    )
                    await audit_classification_event(
                        action="token_issued",
                        user_id=current_user.get("user_id"),  # 签发人（审批人）
                        tenant_id=kb.tenant_id,
                        resource_type="document_access_token",
                        resource_id=token.id,
                        detail=build_token_detail(
                            token_behavior="document_access",
                            classification=item.classification or "internal",
                            kb_id=item.kb_id,
                            item_id=item.id,
                            access_type=access_type,
                        ),
                    )
                    msg = "访问审批已通过，已发放 30 分钟访问令牌"
                # 不修改 item.status（与 knowledge_item 类型不同）
        elif approval_req.request_type == "knowledge_deletion":
            # 知识条目删除审批通过：硬删改为软删（Task7）
            # 软删：置 deleted_at=now + status=deleted + lifecycle_stage=retired + vector_hash=None，
            # 不再物理删除条目，从而：
            #   1) 其它 ApprovalRequest 的 knowledge_id 外键仍指向该存在行，无需解除（保留外键，
            #      restore 也依赖本请求的 knowledge_id 定位被删条目）；
            #   2) 30 天后悔期内可经 restore 完整恢复。
            # 图谱节点保留不删（恢复时重建），避免后悔期内无图谱上下文可恢复。
            now_u = datetime.utcnow()
            item.deleted_at = now_u
            item.status = "deleted"
            item.lifecycle_stage = "retired"
            item.vector_hash = None  # 恢复时触发重新向量化
            logger.info(
                f"[Task7] 知识条目已软删除（30 天可恢复）: item={item.id}, "
                f"request={request_id}, deleted_at={now_u.isoformat()}"
            )
            msg = "审批已通过（流程完成），知识条目已软删除（30 天内可恢复）"
        elif approval_req.request_type == "kb_deletion":
            # 知识库删除审批通过：物理删除知识库及其全部关联数据
            # （条目/QA/切片/向量/审批请求/成员/组绑定，参照 knowledge.py 的 _physically_delete_knowledge_base）
            # 先解除当前审批请求与知识库的外键引用（保留审批历史与本次通过记录），再执行删除
            approval_req.kb_id = None
            from app.api.v1.knowledge import _physically_delete_knowledge_base
            await _physically_delete_knowledge_base(db, kb.id)
            msg = "审批已通过（流程完成），知识库已删除"
        else:
            # 知识条目审批：更新 KnowledgeItem 状态
            # M1: 密级降级审批（auto_check_result.classification_downgrade=True）——
            #     更新条目密级 + 触发重新向量化（embed_chunks_task 幂等重写密级元数据）
            _acr = approval_req.auto_check_result or {}
            if _acr.get("classification_downgrade"):
                _target = _acr.get("target_classification")
                if _target in ("public", "internal", "confidential", "secret"):
                    item.classification = _target
                    logger.info(
                        f"M1: 密级降级审批通过，条目 {item.id} 密级 "
                        f"{_acr.get('classification_from', '?')} -> {_target}"
                    )
                    # M7: 密级变更生效路径埋点（审批链路）
                    from app.services.audit_classification import audit_classification_event
                    await audit_classification_event(
                        action="classification_change",
                        user_id=current_user.get("user_id"),  # 审批人
                        tenant_id=kb.tenant_id,
                        resource_type="knowledge_item",
                        resource_id=item.id,
                        detail={
                            "old_classification": _acr.get("classification_from", "internal"),
                            "new_classification": _target,
                            "kb_id": str(item.kb_id),
                            "item_id": str(item.id),
                            "via": "approval",
                            "approved": True,
                            "approval_request_id": str(approval_req.id),
                        },
                    )
                # 尝试推进状态（复用内容审批的场景），已处于终态（如 approved）时不阻塞
                try:
                    item.status = transition_status(item.status, "approved")
                except InvalidTransitionError:
                    pass
                item.approved_by = uuid.UUID(current_user["user_id"])
                # 触发重新向量化（异步，不阻塞审批响应）
                _trigger_chunks_vectorization(approval_req.knowledge_id)
                # M6: 密级变更后失效相关检索/语义缓存——批量失效该 KB 成员访问缓存 + 吊销该条目旧令牌
                from app.services.permission_cache import (
                    invalidate_kb_members_access,
                    revoke_item_access_tokens,
                )
                await invalidate_kb_members_access(db, item.kb_id)
                await revoke_item_access_tokens(db, item.id)
            else:
                # 需求2：仅向量化完成(indexed)才置 approved；pending/parsed/failed 保持不动；
                # 其它状态回退原有逻辑（抛 409）
                if not _promote_approved_if_indexed(item):
                    try:
                        item.status = transition_status(item.status, "approved")
                    except InvalidTransitionError as e:
                        raise HTTPException(status_code=409, detail=f"知识条目状态不允许审批通过: {e}")
                item.approved_by = uuid.UUID(current_user["user_id"])
                # 触发文档切片向量化（异步，不阻塞审批响应）
                _trigger_chunks_vectorization(approval_req.knowledge_id)
                # 触发知识图谱构建（异步，从 title+tags 抽取实体写入 Neo4j）
                _trigger_graph_build(item.id, item.title, getattr(item, "tags", None) or [])
        # 流程完成：清理指派（M2 双人复核中间态保留，等待第二人继续复核）
        if not dual_control_pending:
            approval_req.current_assignee_id = None
            await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))
    else:
        # 多步流转：保持 pending 状态
        approval_req.status = "pending"
        # Task 10.3: 解析下一步审批人并重建 assignees
        new_assignee_id, new_assignee_ids = await _resolve_next_assignees(
            db, steps, next_step, kb.tenant_id
        )
        approval_req.current_assignee_id = new_assignee_id
        await _rebuild_assignees(db, request_id, next_step, new_assignee_ids)
        msg = f"已通过当前步骤，进入下一步（步骤 {next_step + 1}/{len(steps)}）"

    # 记录审批操作（step 用推进后的值，便于回溯）
    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="approve",
        comment=data.comment,
    )
    db.add(record)

    # 通知提交人审批进展
    ticket_id = _generate_ticket_id(str(approval_req.id), approval_req.created_at)
    type_label = {"knowledge_item": "知识条目", "qa_pairs": "QA对批量", "qa_deletion": "QA对删除", "document_access": "文档访问", "batch_upload": "批量上传", "knowledge_deletion": "知识删除", "kb_deletion": "知识库删除"}.get(approval_req.request_type, approval_req.request_type)
    if dual_control_pending:
        # M2: 第一人复核通过 → 通知提交人等待其余审批人
        await _create_notification(
            db, approval_req.submitter_id,
            "访问审批已通过第一人复核",
            f"审批 {ticket_id}（类型：{type_label}，知识条目：{approval_req.knowledge_id}）已通过 {dual_control_progress['approved']}/{dual_control_progress['required']} 人复核，等待其余审批人",
            "info",
            approval_req.id,
        )
    else:
        await _create_notification(
            db, approval_req.submitter_id,
            "审批已通过" if is_final else "审批步骤已通过",
            f"审批 {ticket_id}（类型：{type_label}，知识条目：{approval_req.knowledge_id}）已{'通过' if is_final else '通过当前步骤'}",
            "approval_approved" if is_final else "info",
            approval_req.id,
        )

    await db.flush()
    return ApiResponse(
        message=msg,
        data={
            "request_id": str(approval_req.id),
            "status": approval_req.status,
            "current_step": approval_req.current_step,
            "current_assignee_id": str(approval_req.current_assignee_id) if approval_req.current_assignee_id else None,
            "workflow_steps": steps,
            "is_final": is_final,
            "request_type": approval_req.request_type,
            "dual_control": dual_control_progress,
        },
    )


@router.post("/{request_id}/reject", response_model=ApiResponse)
async def reject_request(
    request_id: uuid.UUID,
    data: ApprovalActionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """驳回审批

    Task 10.4: 校验当前用户是 current_assignee_id 或在 approval_assignees 中，否则 403。
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    # M2: partially_approved（双人复核中间态）同样可驳回——任一人拒绝即终态 rejected
    if approval_req.status not in ("pending", "partially_approved"):
        raise HTTPException(status_code=400, detail="该审批已处理")

    # S-5: 校验审批请求对应知识条目所属知识库的租户归属
    # kb_deletion 请求无 knowledge_id，直接按 kb_id 定位知识库
    if approval_req.request_type == "kb_deletion":
        item = None
        kb_result = await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == approval_req.kb_id)
        )
        kb = kb_result.scalar_one_or_none()
    else:
        item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
        item = item_result.scalar_one_or_none()
        if not item:
            raise HTTPException(status_code=404, detail="审批请求不存在")
        kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
        kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # Task 10.4: 权限校验——必须是当前步骤审批人
    if not await _check_approver_permission(db, approval_req, current_user):
        raise HTTPException(status_code=403, detail="您不是当前步骤的审批人")

    approval_req.status = "rejected"
    approval_req.completed_at = datetime.utcnow()
    approval_req.current_assignee_id = None
    # 流程终止：清理全部 assignees
    await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))

    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="reject",
        comment=data.comment,
    )
    db.add(record)

    # Phase D: 根据 request_type 决定更新哪个对象的状态
    if approval_req.request_type == "qa_pairs":
        # QA 对批量驳回：把所有关联 QAPair 置为 rejected
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        for qa in qa_result.scalars().all():
            qa.status = "rejected"
    elif approval_req.request_type == "qa_deletion":
        # QA 删除审批驳回：恢复关联 QA 对状态为 approved（取消删除标记）
        # 仅恢复 QA 对状态，不修改知识条目
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        for qa in qa_result.scalars().all():
            qa.status = "approved"
            # 清除审批请求关联，避免后续混淆
            qa.approval_request_id = None
    elif approval_req.request_type == "knowledge_deletion":
        # 知识条目删除审批驳回：恢复知识条目状态为 approved
        try:
            item.status = transition_status(item.status, "approved")
        except InvalidTransitionError as e:
            raise HTTPException(status_code=409, detail=f"知识条目状态不允许恢复: {e}")
    elif approval_req.request_type == "kb_deletion":
        # 知识库删除审批驳回：恢复知识库状态为 active
        if kb is not None and kb.status == "pending_deletion":
            kb.status = "active"
    else:
        # 知识条目审批：更新 KnowledgeItem 状态
        try:
            item.status = transition_status(item.status, "rejected")
        except InvalidTransitionError as e:
            raise HTTPException(status_code=409, detail=f"知识条目状态不允许驳回: {e}")

    # 通知提交人审批被驳回
    ticket_id = _generate_ticket_id(str(approval_req.id), approval_req.created_at)
    type_label = {"knowledge_item": "知识条目", "qa_pairs": "QA对批量", "qa_deletion": "QA对删除", "document_access": "文档访问", "batch_upload": "批量上传", "knowledge_deletion": "知识删除", "kb_deletion": "知识库删除"}.get(approval_req.request_type, approval_req.request_type)
    await _create_notification(
        db, approval_req.submitter_id,
        "审批已驳回",
        f"审批 {ticket_id}（类型：{type_label}，知识条目：{approval_req.knowledge_id}）已被驳回",
        "approval_rejected",
        approval_req.id,
    )

    await db.flush()
    return ApiResponse(message="审批已驳回")


@router.post("/{request_id}/restore", response_model=ApiResponse)
async def restore_deletion(
    request_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """恢复已软删除的数据（Task7：30 天后悔期内）

    仅对删除类审批请求（qa_deletion / knowledge_deletion）生效：
    - 校验目标数据已软删（deleted_at 非空）且未超 30 天后悔期；
    - 恢复：清 deleted_at、状态回 approved、lifecycle_stage='published'、
      补 effective_at/next_review_at、置 vector_hash=None 触发重向量化，
      知识条目恢复时重建图谱，QA 恢复时重建向量切片。
    - 审批请求本身可已是终态 approved（删除审批通过后才发生软删），本接口不依赖请求仍 pending，
      仅以 request 作为定位软删数据的凭证。

    校验：deleted_at 为空 → 400「该数据未删除」；now - deleted_at >= 30 天 → 409「已超过可恢复期」。
    权限：super_admin / admin、提交人、目标条目所属 KB 的 kb_admin（若条目已被物理清除，提交人仍可管）。
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.request_type not in ("qa_deletion", "knowledge_deletion"):
        raise HTTPException(status_code=400, detail="仅删除类审批请求支持恢复")

    now = datetime.utcnow()
    retention = timedelta(days=_SOFT_DELETE_RETENTION_DAYS)

    def _guard(deleted_at: datetime | None) -> int:
        """返回剩余可恢复天数；不满足时抛异常"""
        if deleted_at is None:
            raise HTTPException(status_code=400, detail="该数据未删除")
        if now - deleted_at >= retention:
            raise HTTPException(status_code=409, detail="已超过 30 天可恢复期，数据已被物理清除")
        return _deletion_retention_left(deleted_at)

    await _check_restore_permission(db, approval_req, current_user)

    from app.core.config import settings

    if approval_req.request_type == "qa_deletion":
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        qas = qa_result.scalars().all()
        if not qas:
            raise HTTPException(status_code=404, detail="未找到待恢复的问答对")
        restored = []
        for qa in qas:
            remain = _guard(qa.deleted_at)
            qa.deleted_at = None
            qa.status = "approved"
            qa.lifecycle_stage = "published"
            if qa.effective_at is None:
                qa.effective_at = now
            interval_days = qa.review_interval_days or getattr(settings, "REVIEW_INTERVAL_DAYS", 90)
            qa.next_review_at = now + timedelta(days=interval_days)
            await _write_lifecycle_restore_audit(
                db, "qa_pair", qa.id, approval_req, current_user,
                {"qa_id": str(qa.id), "knowledge_id": str(qa.knowledge_id), "remain_days": remain},
            )
            restored.append({"qa_id": str(qa.id), "remain_days": remain})
        # 触发 QA 向量切片重建（恢复后被召回）
        if restored:
            _trigger_qa_vectorization(
                approval_req.knowledge_id,
                [uuid.UUID(r["qa_id"]) for r in restored],
            )
        msg = f"已恢复 {len(restored)} 个问答对"
        return ApiResponse(message=msg, data={"restored_count": len(restored), "items": restored})

    # knowledge_deletion
    if approval_req.knowledge_id is None:
        raise HTTPException(status_code=400, detail="该审批请求未关联知识条目")
    item = (await db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id)
    )).scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="未找到待恢复的知识条目")
    remain = _guard(item.deleted_at)
    item.deleted_at = None
    item.status = "approved"
    item.lifecycle_stage = "published"
    if item.effective_at is None:
        item.effective_at = now
    interval_days = item.review_interval_days or getattr(settings, "REVIEW_INTERVAL_DAYS", 90)
    item.next_review_at = now + timedelta(days=interval_days)
    item.vector_hash = None  # 触发重向量化
    # 重建图谱（软删时节点保留；此处幂等重建，保证上下文一致）
    _trigger_graph_build(item.id, item.title, getattr(item, "tags", None) or [])
    # 触发文档切片向量化重建（恢复后被召回）
    _trigger_chunks_vectorization(item.id)
    await _write_lifecycle_restore_audit(
        db, "knowledge_item", item.id, approval_req, current_user,
        {"item_id": str(item.id), "kb_id": str(item.kb_id), "remain_days": remain},
    )
    msg = "已恢复知识条目"
    return ApiResponse(message=msg, data={"knowledge_item_id": str(item.id), "remain_days": remain})


class PartialQAActionRequest(BaseModel):
    """部分 QA 对审批请求体"""
    qa_ids: list[str] = Field(..., description="要操作的 QA 对 ID 列表")
    action: str = Field(..., description="approve 或 reject")
    comment: str = Field("", max_length=500)


@router.post("/{request_id}/partial-qa", response_model=ApiResponse)
async def partial_qa_action(
    request_id: uuid.UUID,
    data: PartialQAActionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """部分 QA 对通过/驳回（仅 qa_pairs 类型可用）"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理")
    if approval_req.request_type != "qa_pairs":
        raise HTTPException(status_code=400, detail="仅 QA 对批量审批支持部分操作")
    if not await _check_approver_permission(db, approval_req, current_user):
        raise HTTPException(status_code=403, detail="您不是当前步骤的审批人")

    # Tenant check
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    qa_ids = [uuid.UUID(qid) for qid in data.qa_ids]
    qa_result = await db.execute(
        select(QAPair).where(
            QAPair.approval_request_id == request_id,
            QAPair.id.in_(qa_ids),
        )
    )
    qa_pairs = qa_result.scalars().all()
    if not qa_pairs:
        raise HTTPException(status_code=400, detail="未找到匹配的 QA 对")

    affected_ids = []
    for qa in qa_pairs:
        if data.action == "approve":
            qa.status = "approved"
        else:
            qa.status = "rejected"
        affected_ids.append(qa.id)

    # Update qa_count in auto_check_result
    remaining_result = await db.execute(
        select(func.count()).select_from(QAPair).where(
            QAPair.approval_request_id == request_id,
            QAPair.status == "pending_review",
        )
    )
    remaining = remaining_result.scalar() or 0
    existing = approval_req.auto_check_result or {}
    approval_req.auto_check_result = {**existing, "qa_count": remaining}

    # If no remaining QA pairs, auto-complete the approval
    if remaining == 0:
        approval_req.status = "approved"
        approval_req.completed_at = datetime.utcnow()
        approval_req.current_assignee_id = None
        await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))

    # Record
    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="approve" if data.action == "approve" else "reject",
        comment=f"部分QA对{data.action}: {data.comment}" if data.comment else f"部分QA对{data.action}",
    )
    db.add(record)

    # Trigger vectorization for approved QA pairs
    if data.action == "approve" and affected_ids:
        _trigger_qa_vectorization(approval_req.knowledge_id, affected_ids)

    # Notify submitter
    ticket_id = _generate_ticket_id(str(approval_req.id), approval_req.created_at)
    await _create_notification(
        db, approval_req.submitter_id,
        f"QA 对已部分{'通过' if data.action == 'approve' else '驳回'}",
        f"审批 {ticket_id}：{len(affected_ids)} 条 QA 对已被{'通过' if data.action == 'approve' else '驳回'}（知识条目：{approval_req.knowledge_id}）",
        "info",
        approval_req.id,
    )

    await db.flush()
    return ApiResponse(
        message=f"已{'通过' if data.action == 'approve' else '驳回'} {len(affected_ids)} 条 QA 对",
        data={"affected_count": len(affected_ids), "remaining": remaining},
    )


@router.post("/{request_id}/delegate", response_model=ApiResponse)
async def delegate_approval(
    request_id: uuid.UUID,
    body: DelegateRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """转审：将当前审批任务转给其他用户

    Task 10.5:
    - 校验请求存在 + pending
    - 校验当前用户权限（is current_assignee or in assignees）
    - 校验 delegate_to_id 用户存在 + 同租户 + status=active
    - 更新 current_assignee_id = delegate_to_id
    - 重建 approval_assignees：仅保留 delegate_to_id
    - 写 ApprovalRecord(action="delegate", delegate_to_id, delegate_reason)
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理")

    # S-5: 校验租户归属
    if approval_req.request_type == "kb_deletion":
        # kb_deletion 请求无 knowledge_id，经 kb_id 定位知识库
        kb_result = await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == approval_req.kb_id)
        )
        kb = kb_result.scalar_one_or_none()
        if not kb:
            raise HTTPException(status_code=404, detail="审批请求不存在")
    else:
        item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
        item = item_result.scalar_one_or_none()
        if not item:
            raise HTTPException(status_code=404, detail="审批请求不存在")
        kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
        kb = kb_result.scalar_one_or_none()
        if not kb:
            raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 校验当前用户权限
    if not await _check_approver_permission(db, approval_req, current_user):
        raise HTTPException(status_code=403, detail="您不是当前步骤的审批人")

    # 解析并校验 delegate_to_id
    try:
        delegate_to_id = uuid.UUID(body.delegate_to_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="delegate_to_id 格式无效")

    current_user_id = uuid.UUID(current_user["user_id"])
    if delegate_to_id == current_user_id:
        raise HTTPException(status_code=400, detail="不能转审给自己")

    target_result = await db.execute(select(User).where(User.id == delegate_to_id))
    target_user = target_result.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="目标用户不存在")
    if target_user.status != "active":
        raise HTTPException(status_code=400, detail="目标用户不可用")
    # 同租户校验（super_admin 可跨租户转审）
    if current_user.get("role") != "super_admin":
        user_tenant = current_user.get("tenant_id")
        if user_tenant is None or str(target_user.tenant_id) != str(user_tenant):
            raise HTTPException(status_code=403, detail="仅可转审给本租户用户")

    # 更新 current_assignee_id
    approval_req.current_assignee_id = delegate_to_id

    # 重建 approval_assignees：仅保留 delegate_to_id
    await _rebuild_assignees(db, request_id, approval_req.current_step, [delegate_to_id])

    # 写 ApprovalRecord
    record = ApprovalRecord(
        request_id=request_id,
        approver_id=current_user_id,
        step=approval_req.current_step,
        action="delegate",
        delegate_to_id=delegate_to_id,
        delegate_reason=body.reason,
    )
    db.add(record)

    # 通知新审批人收到转审任务
    ticket_id = _generate_ticket_id(str(approval_req.id), approval_req.created_at)
    type_label = {"knowledge_item": "知识条目", "qa_pairs": "QA对批量", "qa_deletion": "QA对删除", "document_access": "文档访问", "batch_upload": "批量上传", "knowledge_deletion": "知识删除", "kb_deletion": "知识库删除"}.get(approval_req.request_type, approval_req.request_type)
    await _create_notification(
        db, delegate_to_id,
        "收到转审任务",
        f"审批 {ticket_id}（类型：{type_label}，知识条目：{approval_req.knowledge_id}）已转给您处理",
        "approval_delegated",
        approval_req.id,
    )

    await db.flush()
    return ApiResponse(message="转审成功", data={
        "request_id": str(approval_req.id),
        "current_assignee_id": str(delegate_to_id),
    })


class WithdrawRequest(BaseModel):
    comment: str | None = None


@router.post("/{request_id}/withdraw", response_model=ApiResponse)
async def withdraw_request(
    request_id: uuid.UUID,
    data: WithdrawRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """撤回/终止审批请求（仅提交人可操作，仅 pending 状态可撤回）"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理，无法撤回")
    # 仅提交人或 super_admin 可撤回
    if (approval_req.submitter_id != uuid.UUID(current_user["user_id"])
            and current_user.get("role") != "super_admin"):
        raise HTTPException(status_code=403, detail="仅提交人可撤回审批请求")

    approval_req.status = "withdrawn"
    approval_req.current_assignee_id = None
    # 清理审批人列表
    await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))

    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="withdraw",
        comment=data.comment or "提交人撤回审批",
    )
    db.add(record)

    # 恢复关联 QA 对状态（如果是 QA 审批）
    if approval_req.request_type in ("qa_pairs", "qa_deletion"):
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        for qa in qa_result.scalars().all():
            if approval_req.request_type == "qa_deletion":
                # 删除审批撤回：恢复 QA 状态为 approved（取消删除标记）
                qa.status = "approved"
            else:
                # QA 审批撤回：恢复为 pending_review
                qa.status = "pending_review"
            # 清除审批请求关联
            qa.approval_request_id = None
    elif approval_req.request_type == "knowledge_deletion":
        # 删除审批撤回：恢复知识条目状态为 approved
        wd_item_result = await db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id)
        )
        wd_item = wd_item_result.scalar_one_or_none()
        if wd_item is not None:
            try:
                wd_item.status = transition_status(wd_item.status, "approved")
            except Exception:
                pass  # 状态恢复失败不阻塞撤回
    elif approval_req.request_type == "kb_deletion":
        # 删除审批撤回：恢复知识库状态为 active
        wd_kb = (await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == approval_req.kb_id)
        )).scalar_one_or_none()
        if wd_kb is not None and wd_kb.status == "pending_deletion":
            wd_kb.status = "active"

    await db.flush()
    return ApiResponse(message="审批已撤回")


@router.post("/{request_id}/resubmit", response_model=ApiResponse)
async def resubmit_request(
    request_id: uuid.UUID,
    data: WithdrawRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重新提交被驳回的审批电子流（仅提交人或 super_admin 可操作，仅 rejected 状态可重提）

    复用同一 ApprovalRequest：重置 status=pending、current_step 回到首个 manual 步骤、
    重指派 current_assignee_id + approval_assignees、清除完成时间，并按请求类型恢复关联对象
    （knowledge_item / knowledge_deletion → 条目回 pending_review；qa_pairs / qa_deletion → QA 回待确认）。
    reject 时留下的同意/驳回历史（ApprovalRecord）保留，便于审计留痕。
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "rejected":
        raise HTTPException(status_code=400, detail="仅被驳回的审批可重新提交")
    if (approval_req.submitter_id != uuid.UUID(current_user["user_id"])
            and current_user.get("role") != "super_admin"):
        raise HTTPException(status_code=403, detail="仅提交人可重新提交审批请求")

    # 定位首个 manual 步骤（跳过 auto），重指派
    workflow_steps: list = []
    if approval_req.workflow_id:
        wf_result = await db.execute(
            select(ApprovalWorkflow).where(ApprovalWorkflow.id == approval_req.workflow_id)
        )
        wf = wf_result.scalar_one_or_none()
        workflow_steps = list(wf.steps) if (wf and wf.steps) else []
    initial_step = 0
    if workflow_steps:
        fm = _find_first_manual_step(workflow_steps)
        if fm >= 0:
            initial_step = fm

    approval_req.status = "pending"
    approval_req.current_step = initial_step
    approval_req.completed_at = None
    approval_req.current_assignee_id = None

    tenant_id = None
    item = None
    resubmit_kb = None
    if approval_req.request_type == "kb_deletion":
        # kb_deletion：知识库级删除请求，经 kb_id 定位知识库（供租户/状态恢复使用）
        resubmit_kb = (await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == approval_req.kb_id)
        )).scalar_one_or_none()
        if resubmit_kb is not None:
            tenant_id = resubmit_kb.tenant_id
    elif approval_req.knowledge_id:
        item_result = await db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id)
        )
        item = item_result.scalar_one_or_none()
        if item is not None:
            kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
            kb = kb_result.scalar_one_or_none()
            if kb is not None:
                tenant_id = kb.tenant_id

    # 重指派：清空旧 assignees，写入首个 manual 步骤审批人
    if workflow_steps:
        current_assignee_id, user_ids = await _resolve_next_assignees(
            db, workflow_steps, initial_step, tenant_id
        )
        approval_req.current_assignee_id = current_assignee_id
        await _rebuild_assignees(db, request_id, initial_step, user_ids)
    else:
        await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))

    # 按类型恢复关联对象状态（reject 时置为 rejected/待删，此处回退为待审批）
    if approval_req.request_type == "knowledge_item":
        if item is not None and item.status == "rejected":
            try:
                item.status = transition_status(item.status, "pending_review")
            except InvalidTransitionError:
                pass
    elif approval_req.request_type == "knowledge_deletion":
        if item is not None and item.status in ("pending", "rejected", "pending_deletion"):
            try:
                item.status = transition_status(item.status, "pending_review")
            except InvalidTransitionError:
                pass
    elif approval_req.request_type == "kb_deletion":
        # 知识库删除审批重新提交：知识库状态回待删除（pending_deletion），等待再次审批
        if resubmit_kb is not None and resubmit_kb.status == "active":
            resubmit_kb.status = "pending_deletion"
    elif approval_req.request_type in ("qa_pairs", "qa_deletion"):
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        for qa in qa_result.scalars().all():
            # 重新提交：QA 回待确认（删除类同样回待确认，供重新审批删除）
            qa.status = "pending_review"
            if approval_req.request_type == "qa_deletion":
                # 删除类撤销删除标记后重新挂回本请求，等待再次审批
                qa.approval_request_id = request_id

    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=initial_step,
        action="resubmit",
        comment=data.comment or "提交人重新提交审批",
    )
    db.add(record)
    await db.flush()
    return ApiResponse(message="审批已重新提交", data={
        "request_id": str(approval_req.id),
        "status": approval_req.status,
        "current_step": approval_req.current_step,
        "current_assignee_id": str(approval_req.current_assignee_id) if approval_req.current_assignee_id else None,
    })


@router.get("/{request_id}/records", response_model=ApiResponse)
async def list_approval_records(
    request_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批记录列表

    Task 10.6: 返回审批记录列表（含审批人姓名+工号+动作+评论+时间），
    JOIN users 获取 approver 和 delegate_to 的姓名+工号，按 created_at 升序。
    """
    # 校验请求存在
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # S-5: 租户校验
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # JOIN users 获取 approver 和 delegate_to 的姓名+工号
    approver_user = aliased(User)
    delegate_user = aliased(User)
    query = select(
        ApprovalRecord,
        approver_user.display_name.label("approver_display"),
        approver_user.username.label("approver_username"),
        approver_user.employee_no.label("approver_employee_no"),
        delegate_user.display_name.label("delegate_to_display"),
        delegate_user.username.label("delegate_to_username"),
        delegate_user.employee_no.label("delegate_to_employee_no"),
    ).outerjoin(
        approver_user, ApprovalRecord.approver_id == approver_user.id
    ).outerjoin(
        delegate_user, ApprovalRecord.delegate_to_id == delegate_user.id
    ).where(
        ApprovalRecord.request_id == request_id
    ).order_by(ApprovalRecord.created_at.asc())

    records_result = await db.execute(query)
    rows = records_result.all()

    items = []
    for row in rows:
        record = row[0]
        approver_name = row.approver_display or row.approver_username
        delegate_to_name = None
        if row.delegate_to_display or row.delegate_to_username:
            delegate_to_name = row.delegate_to_display or row.delegate_to_username

        items.append({
            "id": str(record.id),
            "approver_id": str(record.approver_id),
            "approver_name": approver_name,
            "approver_employee_no": row.approver_employee_no,
            "step": record.step,
            "action": record.action,
            "comment": record.comment,
            "delegate_to_id": str(record.delegate_to_id) if record.delegate_to_id else None,
            "delegate_to_name": delegate_to_name,
            "delegate_to_employee_no": row.delegate_to_employee_no,
            "delegate_reason": record.delegate_reason,
            "created_at": to_utc_iso(record.created_at),
        })

    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/workflow-approver-candidates", response_model=ApiResponse)
async def list_workflow_approver_candidates(
    scope: str = Query("any", description="审批人范围: kb_admin | dept_leader | any（缺省 any）"),
    keyword: str | None = Query(None, description="按姓名/用户名/工号模糊搜索"),
    current_user: dict = Depends(_require_workflow_admin),
    db: AsyncSession = Depends(get_db),
):
    """审批人范围候选查询（审批流配置步骤选择审批人时使用）

    - kb_admin：租户内所有知识库的 kb_admin 成员（去重、status=active）
    - dept_leader：部门负责人（Departments.leader_id，去重、status=active）
    - any：租户内全部 status=active 用户

    均限 current_user 租户；super_admin 且无 tenant_id 时不加租户过滤。
    """
    if scope not in ("kb_admin", "dept_leader", "any"):
        raise HTTPException(status_code=400, detail="审批人范围无效")
    user_tenant = _user_tenant_filter(current_user)
    # 非超管且无租户归属 → 空集（不泄露跨租户数据）
    if user_tenant is None and current_user.get("role") != "super_admin":
        return ApiResponse(data={"items": [], "total": 0})
    query = _build_scope_user_query(scope, user_tenant)

    if keyword:
        kw = f"%{keyword}%"
        query = query.where(or_(
            User.display_name.ilike(kw),
            User.username.ilike(kw),
            User.employee_no.ilike(kw),
        ))

    result = await db.execute(query)
    # 去重（kb_admin 可能命中同一用户的多个库成员记录）
    users = {str(u.id): u for u in result.scalars().all()}
    items = [{
        "id": str(u.id),
        "name": u.display_name or u.username,
        "employee_no": u.employee_no,
        "role": u.role,
        "department": u.department,
        "position": u.position,
    } for u in users.values()]
    items.sort(key=lambda x: x["name"] or "")
    items = items[:200]
    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/workflows", response_model=ApiResponse)
async def list_workflows(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批流配置

    Task 10.8: steps 中每个 step 追加 approvers: [{id, name, employee_no}]，
    通过 JOIN users 把 approver_ids 解析为用户详情。
    """
    query = select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active")
    # S-5: 非超管仅查看本租户审批流
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(ApprovalWorkflow.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
    result = await db.execute(query)
    workflows = result.scalars().all()

    data = []
    for w in workflows:
        enriched_steps = await _enrich_steps_approvers(db, w.steps or [], w.tenant_id)
        data.append({
            "id": str(w.id),
            "name": w.name,
            "steps": enriched_steps,
            "auto_rules": w.auto_rules,
        })
    return ApiResponse(data=data)


class WorkflowStep(BaseModel):
    """审批流步骤"""
    name: str = Field(..., description="步骤名称")
    type: str = Field(..., description="manual | auto")
    approver_ids: list[str] | None = Field(None, description="审批人 user_id 列表")
    role: str | None = Field(None, description="按角色解析审批人")
    # 审批人范围：kb_admin(库管理员) | dept_leader(部门负责人) | any(全部)，缺省按 any 处理
    approver_scope: str | None = Field(None, description="审批人范围: kb_admin | dept_leader | any")


class WorkflowCreateRequest(BaseModel):
    """创建审批流请求体"""
    name: str = Field(..., min_length=1, description="审批流名称")
    steps: list[WorkflowStep] = Field(..., description="审批步骤")
    auto_rules: dict = Field(default_factory=dict, description="自动审核规则")
    tenant_id: str | None = Field(None, description="租户 ID（super_admin 无租户时必须）")


class WorkflowUpdateRequest(BaseModel):
    """更新审批流请求体（仅传需要更新的字段）"""
    name: str | None = Field(None, min_length=1)
    steps: list[WorkflowStep] | None = Field(None)
    status: str | None = Field(None, description="active | disabled")


class RemindRequest(BaseModel):
    """催单请求体"""
    comment: str | None = Field(None, description="催办留言")


@router.post("/workflows", response_model=ApiResponse)
async def create_workflow(
    data: WorkflowCreateRequest,
    current_user: dict = Depends(_require_workflow_admin),
    db: AsyncSession = Depends(get_db),
):
    """创建审批流配置"""
    tenant_id = current_user.get("tenant_id")
    if tenant_id is None:
        tenant_id = data.tenant_id
    if tenant_id is None:
        raise HTTPException(status_code=400, detail="缺少租户")
    try:
        tenant_uuid = uuid.UUID(str(tenant_id))
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="租户 ID 无效")

    steps_list = [dict(s) for s in data.steps]
    await _validate_workflow_steps(db, steps_list, tenant_uuid)

    wf = ApprovalWorkflow(
        tenant_id=tenant_uuid,
        name=data.name,
        steps=steps_list,
        auto_rules=data.auto_rules or {},
        status="active",
    )
    db.add(wf)
    await db.flush()
    enriched_steps = await _enrich_steps_approvers(db, wf.steps, wf.tenant_id)
    return ApiResponse(message="审批流创建成功", data={
        "id": str(wf.id),
        "name": wf.name,
        "steps": enriched_steps,
        "status": wf.status,
    })


@router.put("/workflows/{workflow_id}", response_model=ApiResponse)
async def update_workflow(
    workflow_id: uuid.UUID,
    data: WorkflowUpdateRequest,
    current_user: dict = Depends(_require_workflow_admin),
    db: AsyncSession = Depends(get_db),
):
    """更新审批流配置"""
    result = await db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.id == workflow_id))
    wf = result.scalar_one_or_none()
    if not wf:
        raise HTTPException(status_code=404, detail="审批流不存在")
    _check_tenant_access(wf.tenant_id, current_user)

    if data.name is not None:
        wf.name = data.name
    if data.steps is not None:
        steps_list = [dict(s) for s in data.steps]
        await _validate_workflow_steps(db, steps_list, wf.tenant_id)
        wf.steps = steps_list
    if data.status is not None:
        if data.status not in ("active", "disabled"):
            raise HTTPException(status_code=400, detail="状态无效")
        wf.status = data.status
    await db.flush()
    enriched_steps = await _enrich_steps_approvers(db, wf.steps, wf.tenant_id)
    return ApiResponse(message="审批流更新成功", data={
        "id": str(wf.id),
        "name": wf.name,
        "steps": enriched_steps,
        "status": wf.status,
    })


@router.delete("/workflows/{workflow_id}", response_model=ApiResponse)
async def delete_workflow(
    workflow_id: uuid.UUID,
    current_user: dict = Depends(_require_workflow_admin),
    db: AsyncSession = Depends(get_db),
):
    """删除审批流配置"""
    result = await db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.id == workflow_id))
    wf = result.scalar_one_or_none()
    if not wf:
        raise HTTPException(status_code=404, detail="审批流不存在")
    _check_tenant_access(wf.tenant_id, current_user)

    # 有进行中的审批引用 → 停用而非删除
    ref_count = (await db.execute(
        select(func.count()).select_from(ApprovalRequest).where(
            ApprovalRequest.workflow_id == workflow_id,
            ApprovalRequest.status.in_(["pending", "partially_approved"]),
        )
    )).scalar() or 0
    if ref_count > 0:
        wf.status = "disabled"
        await db.flush()
        return ApiResponse(message="该审批流存在进行中的审批，已停用", data={
            "id": str(workflow_id),
            "status": wf.status,
        })
    await db.delete(wf)
    await db.flush()
    return ApiResponse(message="审批流已删除", data={
        "id": str(workflow_id),
        "status": "deleted",
    })


@router.post("/{request_id}/remind", response_model=ApiResponse)
async def remind_approval(
    request_id: uuid.UUID,
    data: RemindRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """催单：提交人催办当前审批人尽快处理"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # S-5: 通过知识条目→知识库校验租户归属
    if approval_req.request_type == "kb_deletion":
        # kb_deletion 请求无 knowledge_id，经 kb_id 定位知识库
        kb_result = await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == approval_req.kb_id)
        )
        kb = kb_result.scalar_one_or_none()
        if not kb:
            raise HTTPException(status_code=404, detail="审批请求不存在")
    else:
        item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
        item = item_result.scalar_one_or_none()
        if not item:
            raise HTTPException(status_code=404, detail="审批请求不存在")
        kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
        kb = kb_result.scalar_one_or_none()
        if not kb:
            raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 状态必须待审批
    if approval_req.status not in ("pending", "partially_approved"):
        raise HTTPException(status_code=400, detail="该审批已处理")

    # 仅提交人或 super_admin 可催单
    if (approval_req.submitter_id != uuid.UUID(current_user["user_id"])
            and current_user.get("role") != "super_admin"):
        raise HTTPException(status_code=403, detail="仅提交人可催单")

    # 防骚扰：60 秒内仅允许一次
    last_remind = (await db.execute(
        select(ApprovalRecord)
        .where(ApprovalRecord.request_id == request_id, ApprovalRecord.action == "remind")
        .order_by(ApprovalRecord.created_at.desc())
        .limit(1)
    )).scalar_one_or_none()
    if last_remind is not None and last_remind.created_at is not None:
        elapsed = (datetime.utcnow() - last_remind.created_at).total_seconds()
        if elapsed < 60:
            raise HTTPException(status_code=429, detail="催单过于频繁，请稍后再试")

    approval_req.remind_count = (approval_req.remind_count or 0) + 1

    # 通知当前审批人（current_assignee + 审批人池，去重剔除 None）
    notify_user_ids: set[uuid.UUID] = set()
    if approval_req.current_assignee_id is not None:
        notify_user_ids.add(approval_req.current_assignee_id)
    assignee_ids = (await db.execute(
        select(ApprovalAssignee.user_id).where(ApprovalAssignee.request_id == request_id)
    )).scalars().all()
    for uid in assignee_ids:
        if uid is not None:
            notify_user_ids.add(uid)

    ticket_id = _generate_ticket_id(str(approval_req.id), approval_req.created_at)
    type_label = {"knowledge_item": "知识条目", "qa_pairs": "QA对批量", "qa_deletion": "QA对删除", "document_access": "文档访问", "batch_upload": "批量上传", "knowledge_deletion": "知识删除", "kb_deletion": "知识库删除"}.get(approval_req.request_type, approval_req.request_type)
    for uid in notify_user_ids:
        await _create_notification(
            db, uid, "审批催办提醒",
            f"审批 {ticket_id}（类型：{type_label}，知识条目：{approval_req.knowledge_id}）已被提交人催办，请尽快处理",
            "approval_reminded", approval_req.id,
        )

    # 写催单审计记录
    record = ApprovalRecord(
        request_id=request_id,
        approver_id=approval_req.submitter_id,
        step=approval_req.current_step,
        action="remind",
        comment=data.comment or "",
    )
    db.add(record)
    await db.flush()
    return ApiResponse(message="催单已发送", data={
        "request_id": str(approval_req.id),
        "remind_count": approval_req.remind_count,
    })


@router.get("/stats", response_model=ApiResponse)
async def get_approval_stats(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """审批统计概览"""
    # Base query for tenant filtering
    user_tenant = _user_tenant_filter(current_user)
    tenant_filter = []
    if user_tenant is not None:
        tenant_filter.append(User.tenant_id == user_tenant)

    # Total counts by status
    status_query = select(
        ApprovalRequest.status,
        func.count(ApprovalRequest.id)
    ).join(User, ApprovalRequest.submitter_id == User.id)
    if user_tenant is not None:
        status_query = status_query.where(User.tenant_id == user_tenant)
    status_query = status_query.group_by(ApprovalRequest.status)
    status_result = await db.execute(status_query)
    status_counts = {row[0]: row[1] for row in status_result.all()}

    # Counts by request_type
    type_query = select(
        ApprovalRequest.request_type,
        func.count(ApprovalRequest.id)
    ).join(User, ApprovalRequest.submitter_id == User.id)
    if user_tenant is not None:
        type_query = type_query.where(User.tenant_id == user_tenant)
    type_query = type_query.group_by(ApprovalRequest.request_type)
    type_result = await db.execute(type_query)
    type_counts = {row[0]: row[1] for row in type_result.all()}

    # 今日/本周时间边界（按完成时间统计已审，国籍时区以数据库时间为准）
    now_utc = datetime.utcnow()
    today_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    # 本周一（周一为一周起点）
    weekday = now_utc.isoweekday()
    week_start = (now_utc - timedelta(days=weekday - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    # Today's pending count
    today_pending = await db.execute(
        select(func.count()).select_from(ApprovalRequest).where(
            ApprovalRequest.status == "pending",
            ApprovalRequest.created_at >= today_start,
        )
    )

    # 今日已审 / 本周已审：按 completed_at（终态时间）统计
    reviewed = select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.status.in_(["approved", "rejected"]),
        ApprovalRequest.completed_at.isnot(None),
    )
    today_reviewed = (await db.execute(
        reviewed.where(ApprovalRequest.completed_at >= today_start)
    )).scalar() or 0
    week_reviewed = (await db.execute(
        reviewed.where(ApprovalRequest.completed_at >= week_start)
    )).scalar() or 0

    # Average processing time (for approved/rejected) — 以 completed_at - created_at 计算，回退 updated_at
    avg_time_query = select(
        func.avg(
            func.extract(
                'epoch',
                func.coalesce(ApprovalRequest.completed_at, ApprovalRequest.updated_at)
                - ApprovalRequest.created_at,
            )
        )
    ).where(ApprovalRequest.status.in_(["approved", "rejected"]))
    avg_time_result = await db.execute(avg_time_query)
    avg_processing_seconds = avg_time_result.scalar()

    # Pending by type
    pending_by_type_query = select(
        ApprovalRequest.request_type,
        func.count(ApprovalRequest.id)
    ).join(User, ApprovalRequest.submitter_id == User.id).where(
        ApprovalRequest.status == "pending"
    )
    if user_tenant is not None:
        pending_by_type_query = pending_by_type_query.where(User.tenant_id == user_tenant)
    pending_by_type_query = pending_by_type_query.group_by(ApprovalRequest.request_type)
    pending_by_type_result = await db.execute(pending_by_type_query)
    pending_by_type = {row[0]: row[1] for row in pending_by_type_result.all()}

    return ApiResponse(data={
        "status_counts": status_counts,
        "type_counts": type_counts,
        "pending_by_type": pending_by_type,
        "today_pending": today_pending.scalar() or 0,
        "today_reviewed": today_reviewed,
        "week_reviewed": week_reviewed,
        "avg_processing_hours": round((avg_processing_seconds or 0) / 3600, 1),
        # M2: total_pending 含 partially_approved（双人复核中间态）
        "total_pending": status_counts.get("pending", 0) + status_counts.get("partially_approved", 0),
        "total_approved": status_counts.get("approved", 0),
        "total_rejected": status_counts.get("rejected", 0),
    })


@router.get("/stats/trend", response_model=ApiResponse)
async def get_approval_stats_trend(
    days: int = Query(30, ge=7, le=180, description="趋势统计最近天数"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """审批统计增强：月度总量+环比、通过率/驳回率+环比、平均耗时+环比、近 N 天双折线趋势、本月按类型分布（含占比）。

    对齐设计稿独立统计 Tab：4 个 KPI（本月审批总数/通过率/平均耗时/驳回率，均含较上月 delta）、
    近 30 天审批趋势（提交数/完成数双折线）、审批类型分布（横向条形图 + 数量 + 占比）。
    """
    user_tenant = _user_tenant_filter(current_user)
    now_utc = datetime.utcnow()
    # 本月起点（UTC 月粒度）
    month_start = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev_month_start = (month_start - timedelta(days=1)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def _tenant_where(q):
        if user_tenant is not None:
            q = q.join(User, ApprovalRequest.submitter_id == User.id).where(User.tenant_id == user_tenant)
        return q

    # 本月 / 上月各状态数量
    async def month_counts(start):
        q = select(
            ApprovalRequest.status, func.count(ApprovalRequest.id)
        ).where(ApprovalRequest.created_at >= start)
        res = await db.execute(_tenant_where(q).group_by(ApprovalRequest.status))
        return {row[0]: row[1] for row in res.all()}

    this_month = await month_counts(month_start)
    prev_month = await month_counts(prev_month_start)
    month_total = sum(this_month.values())
    prev_total = sum(prev_month.values())
    month_delta_pct = round(((month_total - prev_total) / prev_total) * 100, 1) if prev_total else None

    def _calc_rates(counts: dict):
        decided = counts.get("approved", 0) + counts.get("rejected", 0)
        return {
            "total": decided,
            "pass": round(counts.get("approved", 0) * 100 / decided, 1) if decided else 0.0,
            "reject": round(counts.get("rejected", 0) * 100 / decided, 1) if decided else 0.0,
        }

    cur = _calc_rates(this_month)
    prev = _calc_rates(prev_month)
    pass_rate = cur["pass"]
    reject_rate = cur["reject"]
    # 环比 = 当前值 - 上月值（百分点差）
    pass_rate_delta = round(pass_rate - prev["pass"], 1) if prev["total"] else None
    reject_rate_delta = round(reject_rate - prev["reject"], 1) if prev["total"] else None

    # 本月 / 上月平均处理时长（h）：completed_at - created_at，回退 updated_at
    async def month_avg_hours(start):
        q = select(
            func.avg(
                func.extract(
                    'epoch',
                    func.coalesce(ApprovalRequest.completed_at, ApprovalRequest.updated_at)
                    - ApprovalRequest.created_at,
                )
            )
        ).where(
            ApprovalRequest.created_at >= start,
            ApprovalRequest.status.in_(["approved", "rejected"]),
        )
        res = await db.execute(_tenant_where(q))
        seconds = res.scalar()
        return round((seconds or 0) / 3600, 1)

    avg_processing_hours = await month_avg_hours(month_start)
    prev_avg_hours = await month_avg_hours(prev_month_start)
    avg_hours_delta = round(avg_processing_hours - prev_avg_hours, 1) if prev_avg_hours else None

    # 近 days 天逐日趋势（按 created_at 的 UTC 自然日）
    since = now_utc - timedelta(days=days - 1)
    since_day = since.replace(hour=0, minute=0, second=0, microsecond=0)
    trend_q = select(
        func.date_trunc('day', ApprovalRequest.created_at).label("day"),
        ApprovalRequest.status,
        func.count(ApprovalRequest.id),
    ).where(ApprovalRequest.created_at >= since_day)
    trend_rows = (await db.execute(_tenant_where(trend_q).group_by(
        "day", ApprovalRequest.status
    ))).all()

    by_day: dict = {}
    for day, status, cnt in trend_rows:
        key = day.strftime("%Y-%m-%d")
        by_day.setdefault(key, {"date": key, "created": 0, "approved": 0, "rejected": 0, "completed": 0})
        by_day[key][status if status in ("approved", "rejected") else "created"] += cnt
        if status in ("approved", "rejected"):
            by_day[key]["completed"] += cnt
    trend = []
    for i in range(days):
        day = since_day + timedelta(days=i)
        key = day.strftime("%Y-%m-%d")
        trend.append(by_day.get(key, {"date": key, "created": 0, "approved": 0, "rejected": 0, "completed": 0}))

    # 本月按类型分布（含占比）
    type_q = select(
        ApprovalRequest.request_type, func.count(ApprovalRequest.id)
    ).where(ApprovalRequest.created_at >= month_start)
    type_rows = (await db.execute(_tenant_where(type_q).group_by(ApprovalRequest.request_type))).all()
    total_type = sum(c for _, c in type_rows) or 1
    by_type = [{"type": t, "count": c, "pct": round(c * 100 / total_type, 1)} for t, c in type_rows]

    return ApiResponse(data={
        "month_total": month_total,
        "month_delta_pct": month_delta_pct,
        "pass_rate": pass_rate,
        "reject_rate": reject_rate,
        "pass_rate_delta": pass_rate_delta,
        "reject_rate_delta": reject_rate_delta,
        "avg_processing_hours": avg_processing_hours,
        "avg_hours_delta": avg_hours_delta,
        "trend": trend,
        "by_type": by_type,
        "days": days,
    })


@router.get("/notifications", response_model=ApiResponse)
async def list_notifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    unread_only: bool = Query(False),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前用户的通知列表"""
    from app.models.approval import ApprovalNotification
    user_id = uuid.UUID(current_user["user_id"])
    query = select(ApprovalNotification).where(ApprovalNotification.user_id == user_id)
    count_query = select(func.count()).select_from(ApprovalNotification).where(ApprovalNotification.user_id == user_id)
    if unread_only:
        query = query.where(ApprovalNotification.is_read == False)
        count_query = count_query.where(ApprovalNotification.is_read == False)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.order_by(ApprovalNotification.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )
    notifications = result.scalars().all()

    # Count unread
    unread_count_result = await db.execute(
        select(func.count()).select_from(ApprovalNotification).where(
            ApprovalNotification.user_id == user_id,
            ApprovalNotification.is_read == False,
        )
    )
    unread_count = unread_count_result.scalar() or 0

    return ApiResponse(data={
        "items": [
            {
                "id": str(n.id),
                "title": n.title,
                "content": n.content,
                "notification_type": n.notification_type,
                "is_read": n.is_read,
                "request_id": str(n.request_id) if n.request_id else None,
                "created_at": to_utc_iso(n.created_at),
            }
            for n in notifications
        ],
        "total": total,
        "unread_count": unread_count,
        "page": page,
        "page_size": page_size,
    })


@router.post("/notifications/{notification_id}/read", response_model=ApiResponse)
async def mark_notification_read(
    notification_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """标记通知为已读"""
    from app.models.approval import ApprovalNotification
    result = await db.execute(
        select(ApprovalNotification).where(ApprovalNotification.id == notification_id)
    )
    notification = result.scalar_one_or_none()
    if not notification:
        raise HTTPException(status_code=404, detail="通知不存在")
    if notification.user_id != uuid.UUID(current_user["user_id"]):
        raise HTTPException(status_code=403, detail="无权操作")
    notification.is_read = True
    await db.flush()
    return ApiResponse(message="已标记为已读")


@router.post("/notifications/read-all", response_model=ApiResponse)
async def mark_all_notifications_read(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """标记所有通知为已读"""
    from app.models.approval import ApprovalNotification
    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(ApprovalNotification).where(
            ApprovalNotification.user_id == user_id,
            ApprovalNotification.is_read == False,
        )
    )
    for n in result.scalars().all():
        n.is_read = True
    await db.flush()
    return ApiResponse(message="已全部标记为已读")


async def _select_workflow_by_classification(
    db: AsyncSession, classification: str | None
) -> ApprovalWorkflow | None:
    """按密级档位选取审批工作流（批准级数随密级分级，spec Task 6）。

    档位判定：
    - 非高密（public/internal）→ 两级审批
    - 高密（confidential/secret）→ 三级审批

    匹配约定：通过 workflow.name 关键字匹配（见 scripts/seed_data.py 的预设）：
    - 高密三级：name 含 "高密" 或 "三级"
    - 非高密两级：name 含 "普通" 或 "低密" 或 "两级"
    注意：非高密档 name 避免用 "非高密"（其含子串 "高密"，会被高密档误匹配）。
    不走数据库列，避免新增迁移。

    兜底：未匹配到对应档位的 active workflow 时，回退第一个 active workflow
    （保持与旧逻辑 `select(...).where(status=='active').limit(1)` 兼容，不抛错）。
    """
    if classification in ("confidential", "secret"):
        keywords = ("高密", "三级")
    else:
        keywords = ("普通", "低密", "两级")

    result = await db.execute(
        select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active")
    )
    workflows = list(result.scalars().all())

    for wf in workflows:
        name = (wf.name or "").lower()
        if any(k in name for k in keywords):
            return wf

    # 兜底：第一个 active workflow
    return workflows[0] if workflows else None


@router.post("/submit/{knowledge_id}", response_model=ApiResponse)
async def submit_for_approval(
    knowledge_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交知识条目审批

    Task 10.7: 提交时根据 workflow.steps 初始化 current_assignee_id 和 approval_assignees。
    若第一步是 auto，直接推进到第一个 manual step 并初始化其 assignees。
    """
    # 验证知识条目
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    if item.status not in ("draft", "rejected"):
        raise HTTPException(status_code=400, detail="当前状态不允许提交审批")

    # 获取按密级档位匹配的审批流（非高密两级 / 高密三级），未匹配则回退第一个 active
    workflow = await _select_workflow_by_classification(db, item.classification)

    # 自动审核
    auto_check = await auto_check_item(item)

    # Task 10.7: 确定初始步骤——跳过 auto 步骤，定位到第一个 manual step
    steps: list = list(workflow.steps) if (workflow and workflow.steps) else []
    initial_step = 0
    if steps:
        first_manual = _find_first_manual_step(steps)
        if first_manual >= 0:
            initial_step = first_manual

    # 创建审批请求
    approval_req = ApprovalRequest(
        workflow_id=workflow.id if workflow else None,
        knowledge_id=knowledge_id,
        submitter_id=uuid.UUID(current_user["user_id"]),
        status="pending",
        current_step=initial_step,
        auto_check_result=auto_check,
    )
    db.add(approval_req)

    item.status = transition_status(item.status, "pending_review")
    await db.flush()

    # Task 10.7: 初始化当前步骤的 current_assignee_id 和 approval_assignees
    if steps:
        current_assignee_id, assignee_user_ids = await _resolve_next_assignees(
            db, steps, initial_step, kb.tenant_id
        )
        approval_req.current_assignee_id = current_assignee_id
        for uid in assignee_user_ids:
            db.add(ApprovalAssignee(
                request_id=approval_req.id,
                step=initial_step,
                user_id=uid,
            ))

    return ApiResponse(message="已提交审批", data={
        "request_id": str(approval_req.id),
        "auto_check": auto_check,
        "current_step": approval_req.current_step,
        "current_assignee_id": str(approval_req.current_assignee_id) if approval_req.current_assignee_id else None,
    })


async def auto_check_item(item: KnowledgeItem) -> dict:
    """自动审核知识条目"""
    issues = []
    warnings = []

    if not item.content or len(item.content) < 50:
        issues.append("内容过短，可能不完整")
    if not item.title:
        issues.append("缺少标题")
    if len(item.content or "") > 50000:
        warnings.append("内容较长，建议拆分")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "warnings": warnings,
        "score": 1.0 if len(issues) == 0 else 0.5,
    }


class BatchApproveRequest(BaseModel):
    """批量审批请求体"""
    request_ids: list[str] = Field(..., description="审批请求 ID 列表")
    action: str = Field(..., description="approve 或 reject")
    comment: str = Field("", max_length=500)


@router.post("/batch-action", response_model=ApiResponse)
async def batch_approval_action(
    data: BatchApproveRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量审批操作（同一 batch_group 的请求一起通过/驳回）"""
    if not data.request_ids:
        raise HTTPException(status_code=400, detail="请提供审批请求 ID 列表")
    if data.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="无效的操作类型")

    request_ids = [uuid.UUID(rid) for rid in data.request_ids]
    result = await db.execute(
        select(ApprovalRequest).where(ApprovalRequest.id.in_(request_ids))
    )
    requests = result.scalars().all()
    if not requests:
        raise HTTPException(status_code=404, detail="未找到审批请求")

    success_count = 0
    errors = []
    for req in requests:
        if req.status != "pending":
            errors.append({"id": str(req.id), "error": "该审批已处理"})
            continue
        # kb_deletion（知识库删除）需走单条审批完成物理删除，批量接口跳过
        if req.request_type == "kb_deletion":
            errors.append({"id": str(req.id), "error": "知识库删除审批请使用单条审批接口"})
            continue
        # Check permission
        if not await _check_approver_permission(db, req, current_user):
            errors.append({"id": str(req.id), "error": "无权操作"})
            continue

        # Perform action
        if data.action == "approve":
            req.status = "approved"
            req.completed_at = datetime.utcnow()
            req.current_assignee_id = None
            # Update associated item
            item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == req.knowledge_id))
            item = item_result.scalar_one_or_none()
            if item:
                try:
                    item.status = transition_status(item.status, "approved")
                    item.approved_by = uuid.UUID(current_user["user_id"])
                except Exception:
                    pass
                _trigger_chunks_vectorization(req.knowledge_id)
        else:
            req.status = "rejected"
            req.completed_at = datetime.utcnow()
            req.current_assignee_id = None
            item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == req.knowledge_id))
            item = item_result.scalar_one_or_none()
            if item:
                try:
                    item.status = transition_status(item.status, "rejected")
                except Exception:
                    pass

        # Clean assignees
        await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == req.id))

        # Record
        record = ApprovalRecord(
            request_id=req.id,
            approver_id=uuid.UUID(current_user["user_id"]),
            step=req.current_step,
            action=data.action,
            comment=data.comment,
        )
        db.add(record)

        # Notify
        ticket_id = _generate_ticket_id(str(req.id), req.created_at)
        type_label = {"knowledge_item": "知识条目", "qa_pairs": "QA对批量", "qa_deletion": "QA对删除", "document_access": "文档访问", "batch_upload": "批量上传", "knowledge_deletion": "知识删除", "kb_deletion": "知识库删除"}.get(req.request_type, req.request_type)
        await _create_notification(
            db, req.submitter_id,
            f"审批已{'通过' if data.action == 'approve' else '驳回'}",
            f"审批 {ticket_id}（类型：{type_label}，知识条目：{req.knowledge_id}）已{'通过' if data.action == 'approve' else '驳回'}",
            "approval_approved" if data.action == "approve" else "approval_rejected",
            req.id,
        )
        success_count += 1

    await db.flush()
    return ApiResponse(
        message=f"已{'通过' if data.action == 'approve' else '驳回'} {success_count} 条审批",
        data={"success_count": success_count, "errors": errors},
    )


class TimeoutSettingsRequest(BaseModel):
    """审批超时设置"""
    timeout_hours: int = Field(..., ge=1, le=720, description="超时小时数")
    timeout_action: str = Field("notify_only", description="超时动作: auto_approve/auto_reject/notify_only")
    request_ids: list[str] = Field(..., description="要设置的审批请求 ID 列表")


@router.post("/timeout-settings", response_model=ApiResponse)
async def set_approval_timeout(
    data: TimeoutSettingsRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """设置审批超时参数"""
    if data.timeout_action not in ("auto_approve", "auto_reject", "notify_only"):
        raise HTTPException(status_code=400, detail="无效的超时动作")

    request_ids = [uuid.UUID(rid) for rid in data.request_ids]
    result = await db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.id.in_(request_ids),
            ApprovalRequest.status == "pending",
        )
    )
    requests = result.scalars().all()
    for req in requests:
        req.timeout_hours = data.timeout_hours
        req.timeout_action = data.timeout_action

    await db.flush()
    return ApiResponse(message=f"已设置 {len(requests)} 条审批的超时参数")
