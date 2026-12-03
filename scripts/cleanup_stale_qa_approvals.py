#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清理存量僵尸审批（QA 已 approved 但 ApprovalRequest 仍 pending/partially_approved）

背景：在治理确认收束到审批流（review_queue 回写 ApprovalRequest）之前，
可能存在 QA 已被处置为 approved 但其关联审批流仍未回写的存量数据，导致
审批工作台仍显示 pending、同一 QA 可被二次确认。

僵尸定义：
- QAPair.approval_request_id 非空 且 QAPair.status='approved'（QA 实际已处置完成）
- 对应 ApprovalRequest.status 仍为 pending / partially_approved

清理动作（--apply 才写库）：
- 先收集上述僵尸 approval_request_id 集合
- 对每个 Request：若其关联 QA 已全部处置（无 pending_review 剩余）→ 置
  status='approved'、completed_at=now、清空 current_assignee_id / approved_by_ids、
  删除 approval_assignees、更新 auto_check_result.qa_count，并补写一条
  ApprovalRecord 审计（approver 取 super_admin/admin 治理用户，缺省回退 submitter）

用法：
    python scripts/cleanup_stale_qa_approvals.py                     # dry-run：只巡检不写库
    python scripts/cleanup_stale_qa_approvals.py --apply              # 实际写库
    python scripts/cleanup_stale_qa_approvals.py --knowledge_id <uuid>  # 仅处理指定条目
"""
import argparse
import os
import sys
import uuid
from datetime import datetime

BACKEND = os.path.join(os.path.dirname(__file__), "..", "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, os.path.abspath(BACKEND))


def _to_uuid(value):
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _pick_audit_approver(db, request):
    """挑选写 ApprovalRecord 的 approver_id：治理管理员 > 提交人 > 现任审批人

    ApprovalRecord.approver_id 为非空外键，需落到真实 User 上。
    """
    from app.models.user import User

    gov = (
        db.query(User)
        .filter(User.role.in_(["super_admin", "admin"]), User.status == "active")
        .first()
    )
    if gov is not None:
        return gov.id
    if request.submitter_id is not None:
        return request.submitter_id
    return request.current_assignee_id


def main():
    p = argparse.ArgumentParser(
        description="清理存量僵尸审批（QA approved 但 ApprovalRequest 仍待办）"
    )
    p.add_argument("--apply", action="store_true",
                   help="实际写库（默认 dry-run 只巡检不写库）")
    p.add_argument("--knowledge_id", type=str, default=None,
                   help="仅处理指定 knowledge_id（条目下 QA 的僵尸审批）")
    args = p.parse_args()

    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    from app.models.approval import ApprovalAssignee, ApprovalRecord, ApprovalRequest
    from app.models.knowledge import QAPair
    from app.workers.db import sync_session_scope

    only_id = _to_uuid(args.knowledge_id)

    with sync_session_scope() as db:
        # 1) 找出 approved 的 QA 关联的审批请求
        q = db.query(QAPair.approval_request_id).filter(
            QAPair.approval_request_id.isnot(None),
            QAPair.status == "approved",
        )
        if only_id:
            q = q.filter(QAPair.knowledge_id == only_id)
        request_ids = {rid for (rid,) in q.all()}
        print(f"QA 已 approved 且挂审批的请求数: {len(request_ids)}")

        # 2) 筛出仍 pending / partially_approved 的僵尸请求
        zombie = (
            db.query(ApprovalRequest)
            .filter(
                ApprovalRequest.id.in_(list(request_ids)),
                ApprovalRequest.status.in_(["pending", "partially_approved"]),
            )
            .all()
        )
        print(f"僵尸审批（待处理）数: {len(zombie)}")

        fixed = []
        skipped = []
        for req in zombie:
            # 3) 该请求是否仍有 pending_review 的 QA 未处置完毕
            remaining = (
                db.query(QAPair.id)
                .filter(
                    QAPair.approval_request_id == req.id,
                    QAPair.status == "pending_review",
                )
                .limit(1)
                .first()
            )
            if remaining is not None:
                skipped.append((str(req.id), "仍有 pending_review QA，跳过", ))
                continue

            # 全处置完 → 关闭僵尸审批
            existing = req.auto_check_result or {}
            new_qc = (
                db.query(QAPair.id)
                .filter(QAPair.approval_request_id == req.id)
                .count()
            )
            if args.apply:
                req.status = "approved"
                req.completed_at = datetime.utcnow()
                req.current_assignee_id = None
                req.approved_by_ids = []
                req.auto_check_result = {**existing, "qa_count": new_qc}
                db.query(ApprovalAssignee).filter(
                    ApprovalAssignee.request_id == req.id
                ).delete()
                approver_id = _pick_audit_approver(db, req)
                if approver_id is not None:
                    db.add(ApprovalRecord(
                        request_id=req.id,
                        approver_id=approver_id,
                        step=req.current_step,
                        action="approve",
                        comment=f"[僵尸审批清理] 关联 QA 已全部 approved，关闭残留待办（qa_count={new_qc}）",
                    ))
            fixed.append((str(req.id), new_qc))

        for sid, reason in skipped:
            print(f"  - skip {sid}: {reason}")
        print(f"[{'apply' if args.apply else 'dry-run'}] 修复僵尸审批 {len(fixed)} 个（qa_count 见下）:")
        for sid, qc in fixed:
            print(f"  - {sid}  qa_count={qc}")


if __name__ == "__main__":
    main()