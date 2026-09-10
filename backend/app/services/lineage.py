"""
M10: 端到端血缘（用户→会话→片段→条目回溯）

- build_source_chain:    从检索结果 + 检索链组装血缘 JSON（纯函数，便于单测）
  {question, session_id, hits: [{chunk_id, item_id, kb_id, classification, version,
   source, relevance_score}], generated: {model, duration_ms, status}}
- get_question_lineage:  按 用户/会话/问题 回溯最近一条问答的血缘（审计/追溯辅助函数）

与 P0-04 QARecord 的关系：source_chain 为 QARecord 上的 JSON 列，
本模块为组装与查询的辅助层；前端审计页可直接读取该字段展示"提问→片段→条目"血缘。

信创兼容性：仅依赖 Python 标准库 + 现有 sqlalchemy，无新增外部依赖。
"""
import uuid

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.analytics import QARecord


def _to_uuid(val) -> uuid.UUID | None:
    """转 UUID，失败返回 None（QARecord 的 user_id/session_id 均可空）"""
    if val is None or isinstance(val, uuid.UUID):
        return val
    try:
        return uuid.UUID(str(val))
    except Exception:
        return None


def build_source_chain(
    *,
    question: str,
    session_id,
    sources: list,
    chain_trace: dict | None = None,
) -> dict:
    """从检索结果组装血缘 JSON（纯函数）

    sources 为最终检索结果（含 chunk_id/item_id/knowledge_base_id/classification/
    version/source/relevance_score，见 retriever.retrieve 兜底补齐字段）；
    generated 取自 chain_trace.generation（LLM 生成摘要）。
    """
    hits: list[dict] = []
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        hits.append({
            "chunk_id": s.get("chunk_id"),
            "item_id": s.get("item_id"),
            "kb_id": s.get("knowledge_base_id") or s.get("kb_id"),
            "classification": s.get("classification"),
            "version": s.get("version"),
            "source": s.get("source", "document"),
            "relevance_score": s.get("relevance_score"),
        })
    return {
        "question": question,
        "session_id": str(session_id) if session_id else None,
        "hits": hits,
        "generated": (chain_trace or {}).get("generation") or None,
    }


async def get_question_lineage(
    db: AsyncSession,
    *,
    user_id=None,
    session_id=None,
    question: str | None = None,
) -> dict | None:
    """回溯查询：用户→会话→片段→条目

    按 用户/会话/问题 过滤取最近一条 QARecord：
    - 已落 source_chain 直接返回；
    - 历史数据（未落血缘）从 hit_chunks/chain_trace 兜底组装，保证可回溯。
    无匹配记录返回 None。
    """
    stmt = select(QARecord).order_by(QARecord.created_at.desc()).limit(1)
    conds = []
    if user_id is not None:
        conds.append(QARecord.user_id == _to_uuid(user_id))
    if session_id is not None:
        conds.append(QARecord.session_id == _to_uuid(session_id))
    if question:
        conds.append(QARecord.question == question)
    if conds:
        stmt = stmt.where(and_(*conds))
    rec = (await db.execute(stmt)).scalars().first()
    if rec is None:
        return None
    if rec.source_chain:
        return rec.source_chain
    # 旧数据兜底：从现有字段组装（hit_chunks 含 chunk_id/source/relevance_score）
    return build_source_chain(
        question=rec.question,
        session_id=rec.session_id,
        sources=rec.hit_chunks or [],
        chain_trace=rec.chain_trace,
    )
