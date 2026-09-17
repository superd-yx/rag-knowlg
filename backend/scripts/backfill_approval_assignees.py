"""一次性回填存量审批请求的处理人指派（治理整改：修复「待审批不可见」）

背景：上传/覆盖上传链路在建 ApprovalRequest 时未回填 current_assignee_id 与
approval_assignees，导致 /approval/pending 列表按「当前用户是处理人」过滤时
查不到这些待审批。本脚本扫描存量 `status='pending' 且 current_assignee_id IS NULL`
的审批请求，按各自 workflow 的首个 manual 步骤解析审批人并回填。

用法: python scripts/backfill_approval_assignees.py
"""
import asyncio
import uuid

from sqlalchemy import delete, select

from app.core.database import async_session_factory
from app.models.approval import ApprovalAssignee, ApprovalRequest, ApprovalWorkflow
from app.models.user import User


def _find_first_manual_step(steps: list) -> int:
    """找到第一个 manual 步骤的索引（跳过 auto 步骤）；找不到返回 -1"""
    for i, s in enumerate(steps or []):
        if (s or {}).get("type") == "manual":
            return i
    return -1


async def _resolve_step_assignees(db, steps: list, step: int, tenant_id) -> tuple:
    """解析某步骤审批人，返回 (current_assignee_id, [user_ids])——与 approval._resolve_next_assignees 语义一致

    - 优先 step.approver_ids（多人审批）
    - 兜底按 step.role 查 active 用户
    - 都没有则 (None, [])
    """
    if step >= len(steps) or step < 0:
        return None, []
    step_cfg = steps[step] or {}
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
        users = (await db.execute(query)).scalars().all()
        if users:
            user_ids = [u.id for u in users]
            return user_ids[0], user_ids
    return None, []


async def main() -> None:
    updated = 0
    skipped = 0
    async with async_session_factory() as db:
        reqs = (
            await db.execute(
                select(ApprovalRequest).where(
                    ApprovalRequest.status == "pending",
                    ApprovalRequest.current_assignee_id.is_(None),
                )
            )
        ).scalars().all()
        print(f"命中待回填的 pending 审批请求: {len(reqs)}")

        for req in reqs:
            wf = None
            if req.workflow_id:
                wf = (
                    await db.execute(
                        select(ApprovalWorkflow).where(ApprovalWorkflow.id == req.workflow_id)
                    )
                ).scalar_one_or_none()
            steps = list(wf.steps) if (wf and wf.steps) else []
            if not steps:
                skipped += 1
                print(f"  跳过（无审批流/无步骤）: request_id={req.id}")
                continue
            first_manual = _find_first_manual_step(steps)
            step = first_manual if first_manual >= 0 else 0
            current_assignee_id, user_ids = await _resolve_step_assignees(
                db, steps, step, wf.tenant_id if wf else None
            )
            # 幂等：先清空该请求既有 assignees 再重建
            await db.execute(
                delete(ApprovalAssignee).where(ApprovalAssignee.request_id == req.id)
            )
            req.current_step = step
            req.current_assignee_id = current_assignee_id
            for uid in user_ids:
                db.add(ApprovalAssignee(request_id=req.id, step=step, user_id=uid))
            await db.flush()
            updated += 1
            print(
                f"  已回填: request_id={req.id} step={step} "
                f"current_assignee={current_assignee_id} assignees={len(user_ids)}"
            )
        await db.commit()

    print(f"done: 回填 {updated} 条审批（跳过 {skipped} 条无审批流/无步骤）")


asyncio.run(main())