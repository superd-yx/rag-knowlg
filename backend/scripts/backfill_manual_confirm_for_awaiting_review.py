"""backfill_manual_confirm_for_awaiting_review.py —— 治理整改存量补记

为「status='awaiting_review' 但 CleanTask 中缺 manual_confirm 步骤」的存量批次
补记一条 task_type='manual_confirm', status='pending' 的 CleanTask，
使加工批次展开后能显示「人工确认」节点并可点击跳转加工确认。

幂等：已存在 manual_confirm 记录的批次跳过。仅为展示增强，不影响确认流程与状态机。
用法：docker compose run --rm backend python scripts/backfill_manual_confirm_for_awaiting_review.py
"""
from app.models.governance import CleanTask
from app.models.pipeline import PipelineRun
from app.workers.db import sync_session_scope


def main() -> int:
    from sqlalchemy import func, select

    with sync_session_scope() as db:
        # 找出所有 awaiting_review 批次
        runs = db.execute(
            select(PipelineRun.run_id).where(PipelineRun.status == "awaiting_review")
        ).scalars().all()
        inserted = 0
        skipped = 0
        for run_id in runs:
            has = db.execute(
                select(func.count())
                .select_from(CleanTask)
                .where(CleanTask.run_id == run_id, CleanTask.task_type == "manual_confirm")
            ).scalar_one() or 0
            if has:
                skipped += 1
                continue
            db.add(CleanTask(run_id=run_id, task_type="manual_confirm", status="pending"))
            inserted += 1
        db.commit()
    print(f"backfill done: awaiting_review_runs={len(runs)} inserted={inserted} already_had={skipped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())