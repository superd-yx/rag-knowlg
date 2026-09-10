"""P2-18 (Task 19.3) 知识库批量质量评估 runner

复用 rag/evaluation.EvaluationPipeline（RAGAS 风格指标）：
从 QARecord 抽取近期问答作为评测集，跑检索+生成后输出
context_precision / context_recall / faithfulness / answer_relevance。

用法（在 backend 容器内）：
    python -m scripts.kb_eval --days 7 --limit 20
"""
import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


async def main(days: int, limit: int, out: str | None) -> int:
    from sqlalchemy import select

    from app.core.database import async_session_factory
    from app.models.analytics import QARecord
    from app.rag.evaluation import EvaluationPipeline
    from app.rag.generator import generator
    from app.rag.retriever import HybridRetriever

    # 1. 收集评测集：近期有命中文档的问答
    from datetime import datetime, timedelta

    since = datetime.utcnow() - timedelta(days=days)
    async with async_session_factory() as db:
        rows = (
            await db.execute(
                select(QARecord)
                .where(QARecord.created_at >= since, QARecord.hit_documents.isnot(None))
                .order_by(QARecord.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()

    if not rows:
        print(f"[eval] 近 {days} 天无带命中问答的 QARecord，请先产生真实问答数据")
        return 1

    test_cases = [
        {"query": r.question, "expected_answer": r.answer or ""}
        for r in rows
        if r.question and len(r.question) > 4
    ][:limit]

    # 2. 运行评估
    retriever = HybridRetriever()
    pipeline = EvaluationPipeline()
    result = await pipeline.evaluate(test_cases, retriever, generator)

    # 3. 输出
    report = {
        "test_cases": len(test_cases),
        "metrics": result["metrics"],
        "source": f"QARecord(近{days}天)",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"[eval] 报告已写入 {out}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="知识库批量质量评估")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--out", type=str, default=None, help="报告 JSON 输出路径")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.days, args.limit, args.out)))
