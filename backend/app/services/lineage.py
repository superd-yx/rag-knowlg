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
    database_evidence: dict | None = None,
) -> dict:
    """从检索结果组装血缘 JSON（纯函数）

    sources 为最终检索结果（含 chunk_id/item_id/knowledge_base_id/classification/
    version/source/relevance_score，见 retriever.retrieve 兜底补齐字段）；
    generated 取自 chain_trace.generation（LLM 生成摘要）。

    证据链泛化：hits 支持两类证据——
    - evidence_type=chunk（沿用文档字段，另补 evidence_type）
    - evidence_type=database（透传 data_source_name/schema_table/sql/columns/
      row_count/rows_sample，不回退文档字段）
    database_evidence 为问数（data_query）的数据库证据对象（见 app.services.evidence）。
    """
    hits: list[dict] = []
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        src = s.get("source", "document")
        evidence_type = "graph" if src == "graph" else "chunk"
        hits.append({
            "evidence_type": evidence_type,
            "chunk_id": s.get("chunk_id"),
            "item_id": s.get("item_id"),
            "kb_id": s.get("knowledge_base_id") or s.get("kb_id"),
            "classification": s.get("classification"),
            "version": s.get("version"),
            "source": src,
            "relevance_score": s.get("relevance_score"),
        })
    if database_evidence and isinstance(database_evidence, dict):
        # 数据库证据：透传数据字段（不回退文档字段）
        db_subset = {
            "evidence_type": "database",
            "evidence_id": database_evidence.get("evidence_id"),
            "data_source_id": database_evidence.get("data_source_id"),
            "data_source_name": database_evidence.get("data_source_name"),
            "schema_table": database_evidence.get("schema_table"),
            "sql": database_evidence.get("sql"),
            "columns": database_evidence.get("columns"),
            "row_count": database_evidence.get("row_count"),
            "rows_sample": database_evidence.get("rows_sample"),
            "executed_at": database_evidence.get("executed_at"),
        }
        if database_evidence.get("status") == "failed":
            db_subset["status"] = "failed"
            db_subset["reason"] = database_evidence.get("reason")
        hits.append(db_subset)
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
    # 证据链泛化：优先从 chain_trace.recall['database'] 重建数据库证据，缺省回退 ChatMessage.data_result
    db_evidence = await _reconstruct_database_evidence(db, rec)
    return build_source_chain(
        question=rec.question,
        session_id=rec.session_id,
        sources=rec.hit_chunks or [],
        chain_trace=rec.chain_trace,
        database_evidence=db_evidence,
    )


async def _reconstruct_database_evidence(db: AsyncSession, rec) -> dict | None:
    """从历史 QARecord / ChatMessage.data_result 重建 database 证据（无则返回 None）

    优先：chain_trace.recall 中 source='database' 项（本变更后落库的记录天然携带）
    兜底：source='database' 缺失时，按 message_id 读取 ChatMessage.data_result
          （新 data_result.evidence 直接复用；旧 data_result 由 sql/table 等字段重建，
           rows 采样上限对齐 EVIDENCE_SAMPLE_ROWS，避免全量落库）
    """
    from app.services.evidence import EVIDENCE_SAMPLE_ROWS

    def _from_recall(item: dict) -> dict:
        return {
            "evidence_type": "database",
            "evidence_id": item.get("evidence_id"),
            "data_source_id": item.get("data_source_id"),
            "data_source_name": item.get("data_source", item.get("data_source_name")),
            "schema_table": item.get("schema_table"),
            "sql": item.get("sql"),
            "columns": item.get("columns"),
            "row_count": item.get("row_count") if "row_count" in item else None,
            "rows_sample": item.get("rows_sample") or [],
            "executed_at": item.get("executed_at"),
            "status": item.get("status"),
            "reason": item.get("reason"),
        }

    recall = (rec.chain_trace or {}).get("recall") if isinstance(rec.chain_trace, dict) else None
    if recall:
        for item in recall or []:
            if isinstance(item, dict) and item.get("source") == "database":
                return _from_recall(item)

    # 第二层：按 message_id 读 ChatMessage.data_result
    if rec.message_id:
        from app.models.chat import ChatMessage

        cm = (
            await db.execute(select(ChatMessage).where(ChatMessage.id == rec.message_id))
        ).scalars().first()
        dr = cm.data_result if cm and isinstance(cm.data_result, dict) else None
        if dr:
            if isinstance(dr.get("evidence"), dict):
                return dr["evidence"]
            table = dr.get("table") or {}
            return {
                "evidence_type": "database",
                "data_source_name": dr.get("data_source"),
                "schema_table": dr.get("table_name"),
                "sql": dr.get("sql"),
                "columns": table.get("columns"),
                "row_count": dr.get("row_count"),
                "rows_sample": (table.get("rows") or [])[:EVIDENCE_SAMPLE_ROWS],
            }
    return None
