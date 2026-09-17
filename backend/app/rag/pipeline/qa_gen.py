"""
QA 自动生成：复用 app.rag.qa_generator 批量生成 + 写 QAPair

设计要点：
1. generate_qa(chunks) 同步入口（Celery 上下文），内部 asyncio.run 驱动；
   agenerate_qa 为异步实现，供 API/测试直接 await
2. 逐 chunk 调用 QAGenerator.generate_qa_pairs，返回带 confidence 的 QA 行
3. persist_qa_pairs 幂等写库：pending_review=True、quality_score=confidence，
   同 knowledge_id 下 question 重复跳过（重跑流水线不产生重复）
"""
import asyncio

from app.core.logging import logger
from app.rag.qa_generator import qa_generator


async def agenerate_qa(
    chunks: list[str], metadata: dict | None = None
) -> list[dict]:
    """异步批量生成 QA 对

    Returns:
        [{"question", "answer", "qa_type", "confidence", "quality_score",
          "source_chunk_index", "source"}, ...]
    """
    results: list[dict] = []
    meta = metadata or {}
    for idx, chunk in enumerate(chunks):
        if not chunk or len(chunk.strip()) < 10:
            continue
        try:
            pairs = await qa_generator.generate_qa_pairs(chunk, meta)
        except Exception as e:
            logger.warning(f"[pipeline.qa_gen] chunk {idx} QA 生成失败: {e}")
            continue
        for p in pairs:
            q = (p.get("question") or "").strip()
            a = (p.get("answer") or "").strip()
            if not q or not a:
                continue
            conf = float(p.get("quality_score") or 0.5)
            # 兜底来源标注：答案未携带来源标注且元数据含标题时追加
            if "依据：《" not in a and meta.get("title"):
                a = a + f"（依据：《{meta.get('title')}》）"
            result = {
                "question": q,
                "answer": a,
                "qa_type": p.get("qa_type") or "factual",
                "confidence": round(conf, 4),
                "quality_score": round(conf, 4),
                "source_chunk_index": idx,
                "source": p.get("source") or "auto",
            }
            # 逐行待确认标记透传（faithfulness 硬门禁产出的 pending_review）
            if p.get("pending_review") is True:
                result["pending_review"] = True
            results.append(result)
    return results


def generate_qa(chunks: list[str], metadata: dict | None = None) -> list[dict]:
    """同步入口（Celery 任务上下文使用）"""
    return asyncio.run(agenerate_qa(chunks, metadata))


def persist_qa_pairs(
    db,
    knowledge_id,
    qa_rows: list[dict],
    pending_review: bool = True,
    source_run_id: str | None = None,
) -> int:
    """将 QA 行写入 QAPair 表（幂等：同 question 跳过）

    Args:
        db: 同步 session（sqlalchemy.orm.Session 或 AsyncSession 兼容调用）
        knowledge_id: KnowledgeItem.id（uuid.UUID）
        qa_rows: generate_qa / agenerate_qa 的输出
        pending_review: True → status=pending_review（默认，人工确认工作台可见）
        source_run_id: 来源加工批次 PipelineRun.run_id（治理工作台回填，缺省 None 向后兼容）

    Returns:
        实际写入条数
    """
    from app.models.knowledge import QAPair

    try:
        from sqlalchemy import select
        existing = set(
            db.execute(
                select(QAPair.question).where(QAPair.knowledge_id == knowledge_id)
            ).scalars().all()
        )
    except Exception:
        existing = set()

    count = 0
    for row in qa_rows:
        q = (row.get("question") or "").strip()
        if not q or q in existing:
            continue
        existing.add(q)
        # 逐行待确认：qa_quality 规则评估后按行决策（缺省回退参数默认值与旧行为一致）
        row_pending = row.get("pending_review", pending_review)
        extra_meta = dict(row.get("extra_meta") or {})
        if row.get("qa_quality_meta"):
            extra_meta["qa_quality"] = row["qa_quality_meta"]
        # Task 9: 自动发布标记——达标 QA（pending_review=False）直接落 approved 时打标，
        # 供后续抽检/治理追踪自动发布链路
        if not row_pending:
            extra_meta["auto_published"] = True
        db.add(QAPair(
            knowledge_id=knowledge_id,
            question=q,
            answer=row.get("answer") or "",
            qa_type=row.get("qa_type") or "auto",
            quality_score=row.get("confidence") or row.get("quality_score"),
            source_chunk_id=row.get("source_chunk_id"),
            status="pending_review" if row_pending else "approved",
            source_run_id=source_run_id,
            extra_meta=extra_meta,
        ))
        count += 1
    return count
