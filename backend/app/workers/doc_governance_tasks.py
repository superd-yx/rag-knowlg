"""文档级质量评估与全生命周期治理 Celery 任务（治理工作台 Task 1.4 / 1.5）

- doc_quality.evaluate         按 knowledge_id 评估文档质量（五维度加权 + 落 DocumentQuality）
- doc_lifecycle.sweep_review   每日扫描复核到期（写 review_status=due/overdue + 提醒 + 审计）
- doc_lifecycle.sweep_expired  每日扫描已过 expire_at 文档（置 lifecycle_stage=expired + 清向量 + 审计）

调度见 `app/workers/celery_app.py`（避开既有 expiry/m8 任务时刻，防止同时刻竞争）。
"""
import asyncio

from app.core.logging import logger
from app.workers.celery_app import celery_app


@celery_app.task(name="doc_quality.evaluate")
def doc_quality_evaluate_task(knowledge_id: str, run_id: str | None = None):
    """按 knowledge_id 评估文档级质量并 upsert（内部异常不向上抛出）"""
    from app.services.doc_quality import evaluate_document_quality_sync

    result = evaluate_document_quality_sync(knowledge_id, run_id=run_id)
    logger.info(
        f"[doc_quality] 评估完成 knowledge_id={knowledge_id} "
        f"grade={result.get('grade')} score={result.get('total_score')} "
        f"issues={result.get('issue_count')}"
    )
    return result


@celery_app.task(name="doc_lifecycle.sweep_review")
def doc_lifecycle_sweep_review(tenant_id: str | None = None):
    """复核到期扫描：写 review_status（due/overdue）+ 提醒 + 审计"""
    async def _run():
        from app.core.database import async_session_factory
        from app.services.document_lifecycle import sweep_review_due

        async with async_session_factory() as db:
            res = await sweep_review_due(db, tenant_id=tenant_id)
            await db.commit()
            return res

    try:
        return asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        logger.error(f"[doc_lifecycle] sweep_review 任务失败: {e}")
        return {"error": str(e)}


@celery_app.task(name="doc_lifecycle.sweep_expired")
def doc_lifecycle_sweep_expired(tenant_id: str | None = None):
    """过期流转扫描：置 lifecycle_stage=expired + 清向量 + 审计"""
    async def _run():
        from app.core.database import async_session_factory
        from app.services.document_lifecycle import sweep_expired

        async with async_session_factory() as db:
            res = await sweep_expired(db, tenant_id=tenant_id)
            await db.commit()
            return res

    try:
        return asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        logger.error(f"[doc_lifecycle] sweep_expired 任务失败: {e}")
        return {"error": str(e)}
