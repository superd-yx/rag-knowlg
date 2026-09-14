"""统一加工确认队列服务

把「流水线 QA 待确认」「图谱确认项」「文档级问题项」聚合为单一队列：

- 队列项 ID 复合格式：
    qa:{QAPair.id}                       流水线生成 QA（qa_type != graph_confirm）
    graph:{QAPair.id}                    图谱确认项（qa_type == graph_confirm）
    docissue:{KnowledgeItem.id}:{dim}:{idx}  文档级问题项（DocumentQuality.dimensions 内未处置问题）
- 队列项字段：来源类型 / 来源批次 / 关联知识条目 / 置信度 + 维度拆解 /
  证据片段引用 / 入队时间 / 是否已转审批
- 动作：批量确认 / 批量驳回 / 就地编辑后确认，逐条返回成败；
  确认写入处置留痕；QA 确认触发向量化；图谱确认写入图谱；
  文档问题确认/驳回写回 dimensions JSON。
- 收尾：来源批次若处于 awaiting_review 且待确认项全部处置 → 转 publishing 并派发发布。
"""
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger


def _to_uuid(value):
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def parse_queue_item_id(item_id: str) -> tuple[str, uuid.UUID, str | None, int | None]:
    """复合格式 → (item_type, uuid, dim_key, issue_idx)"""
    parts = str(item_id).split(":")
    if len(parts) >= 2 and parts[0] in ("qa", "graph"):
        u = _to_uuid(parts[1])
        if u is None:
            raise ValueError(f"无效队列项 ID: {item_id}")
        return parts[0], u, None, None
    if len(parts) == 4 and parts[0] == "docissue":
        u = _to_uuid(parts[1])
        if u is None:
            raise ValueError(f"无效队列项 ID: {item_id}")
        try:
            idx = int(parts[3])
        except ValueError:
            raise ValueError(f"无效问题项序号: {item_id}")
        return "docissue", u, parts[2], idx
    raise ValueError(f"无效队列项 ID: {item_id}")


def _unresolved_issues(dimensions: dict) -> list[dict]:
    """DocumentQuality.dimensions → 未处置问题项列表（附 dim/idx 定位）"""
    out: list[dict] = []
    for dim_key, dim in (dimensions or {}).items():
        if not isinstance(dim, dict):
            continue
        for i, issue in enumerate(dim.get("issues") or []):
            if isinstance(issue, dict) and not issue.get("status"):
                out.append({**issue, "_dim": dim_key, "_idx": i})
    return out


async def _latest_runs_by_source(db: AsyncSession, knowledge_ids: list) -> dict:
    """knowledge_id → 最近一次 PipelineRun.run_id"""
    if not knowledge_ids:
        return {}
    from app.models.pipeline import PipelineRun
    rows = (await db.execute(
        select(PipelineRun.source_id, PipelineRun.run_id, PipelineRun.created_at)
        .where(PipelineRun.source_id.in_(knowledge_ids))
        .order_by(PipelineRun.created_at.desc())
    )).all()
    out: dict = {}
    for sid, rid, _ in rows:
        out.setdefault(sid, rid)
    return out


async def _chunks_by_id(db: AsyncSession, chunk_ids: list) -> dict:
    """DocumentChunk.id → {content, chunk_index}"""
    if not chunk_ids:
        return {}
    from app.models.knowledge import DocumentChunk
    rows = (await db.execute(
        select(DocumentChunk.id, DocumentChunk.content, DocumentChunk.chunk_index)
        .where(DocumentChunk.id.in_(chunk_ids))
    )).all()
    return {cid: {"content": content, "chunk_index": idx} for cid, content, idx in rows}


async def list_review_queue(
    db: AsyncSession,
    scope,
    thresholds: dict,
    *,
    source_type: str | None = None,
    kb_id=None,
    knowledge_id=None,
    conf_min: float | None = None,
    conf_max: float | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    to_approval: bool | None = None,
    order: str = "enqueued_desc",
    page: int = 1,
    page_size: int = 20,
) -> dict:
    """聚合三类待确认项，返回分页队列

    order: enqueued_desc（默认）| confidence_asc（低置信度优先，升序、无分数在前）
    to_approval: True 仅已转审批 / False 仅未转审批 / None 不过滤（缺省保持原行为）
    """
    from app.models.governance import DocumentQuality
    from app.models.knowledge import KnowledgeBase, KnowledgeItem, QAPair

    want_types = [source_type] if source_type in ("qa", "graph", "docissue") else ["qa", "graph", "docissue"]

    # ---- QA / 图谱确认项（QAPair pending_review）----
    qa_items: list[dict] = []
    chunk_ids: list = []
    if "qa" in want_types or "graph" in want_types:
        q = (
            select(QAPair, KnowledgeItem, KnowledgeBase.tenant_id)
            .join(KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id)
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
            .where(QAPair.status == "pending_review")
        )
        if "qa" not in want_types:
            q = q.where(QAPair.qa_type == "graph_confirm")
        elif "graph" not in want_types:
            q = q.where(QAPair.qa_type != "graph_confirm")
        if kb_id is not None:
            q = q.where(KnowledgeItem.kb_id == _to_uuid(kb_id))
        if knowledge_id is not None:
            q = q.where(QAPair.knowledge_id == _to_uuid(knowledge_id))
        if conf_min is not None:
            q = q.where(QAPair.quality_score >= conf_min)
        if conf_max is not None:
            q = q.where(QAPair.quality_score <= conf_max)
        if start is not None:
            q = q.where(QAPair.created_at >= start)
        if end is not None:
            q = q.where(QAPair.created_at <= end)
        if scope is not None:
            q = q.where(KnowledgeBase.tenant_id == scope)
        rows = (await db.execute(
            q.order_by(QAPair.created_at.desc()).limit(1000)
        )).all()
        for pair, item, _tenant in rows:
            qa_items.append({
                "pair": pair,
                "item": item,
            })
            if pair.source_chunk_id:
                chunk_ids.append(pair.source_chunk_id)

    runs_by_source = await _latest_runs_by_source(
        db, list({it["pair"].knowledge_id for it in qa_items})
    )
    chunks = await _chunks_by_id(db, chunk_ids)

    queue: list[dict] = []
    for it in qa_items:
        pair, item = it["pair"], it["item"]
        item_type = "graph" if pair.qa_type == "graph_confirm" else "qa"
        chunk = chunks.get(pair.source_chunk_id) if pair.source_chunk_id else None
        from app.rag.pipeline.confidence import confidence_breakdown
        breakdown = confidence_breakdown(
            pair.question or "", pair.answer or "",
            source_chunk=(chunk or {}).get("content", ""),
            source="graph" if item_type == "graph" else "rule",
            qa_type=pair.qa_type or "factual",
        )
        snippet = ""
        if chunk:
            content = chunk.get("content") or ""
            snippet = content[:300]
        queue.append({
            "id": f"{item_type}:{pair.id}",
            "item_type": item_type,
            "item_id": str(pair.id),
            "run_id": pair.source_run_id or runs_by_source.get(pair.knowledge_id),
            "knowledge_id": str(pair.knowledge_id),
            "knowledge_title": item.title,
            "kb_id": str(item.kb_id),
            "confidence": pair.quality_score,
            "confidence_breakdown": breakdown,
            "question": pair.question,
            "answer": pair.answer,
            "qa_type": pair.qa_type,
            "evidence": {
                "chunk_id": str(pair.source_chunk_id) if pair.source_chunk_id else None,
                "chunk_index": (chunk or {}).get("chunk_index"),
                "snippet": snippet,
                "document": item.title,
            },
            "enqueued_at": pair.created_at.isoformat() if pair.created_at else None,
            "to_approval": pair.approval_request_id is not None,
            "approval_request_id": str(pair.approval_request_id) if pair.approval_request_id else None,
        })

    # ---- 文档级问题项（DocumentQuality 未处置问题）----
    if "docissue" in want_types:
        dq_q = (
            select(DocumentQuality, KnowledgeItem, KnowledgeBase.tenant_id)
            .join(KnowledgeItem, DocumentQuality.knowledge_id == KnowledgeItem.id)
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
            .where(DocumentQuality.issue_count > 0)
        )
        if kb_id is not None:
            dq_q = dq_q.where(KnowledgeItem.kb_id == _to_uuid(kb_id))
        if knowledge_id is not None:
            dq_q = dq_q.where(DocumentQuality.knowledge_id == _to_uuid(knowledge_id))
        if scope is not None:
            dq_q = dq_q.where(KnowledgeBase.tenant_id == scope)
        if start is not None:
            dq_q = dq_q.where(DocumentQuality.updated_at >= start)
        if end is not None:
            dq_q = dq_q.where(DocumentQuality.updated_at <= end)
        dq_rows = (await db.execute(
            dq_q.order_by(DocumentQuality.updated_at.desc()).limit(500)
        )).all()
        dq_runs = await _latest_runs_by_source(db, [r[0].knowledge_id for r in dq_rows])
        for dq, item, _tenant in dq_rows:
            for issue in _unresolved_issues(dq.dimensions):
                sev_conf = {"high": 0.4, "medium": 0.6, "low": 0.8}.get(str(issue.get("severity") or "medium"), 0.6)
                if conf_min is not None and sev_conf < conf_min:
                    continue
                if conf_max is not None and sev_conf > conf_max:
                    continue
                queue.append({
                    "id": f"docissue:{dq.knowledge_id}:{issue['_dim']}:{issue['_idx']}",
                    "item_type": "docissue",
                    "item_id": f"{dq.knowledge_id}:{issue['_dim']}:{issue['_idx']}",
                    "run_id": dq.run_id or dq_runs.get(dq.knowledge_id),
                    "knowledge_id": str(dq.knowledge_id),
                    "knowledge_title": item.title,
                    "kb_id": str(item.kb_id),
                    "confidence": sev_conf,
                    "confidence_breakdown": None,
                    "question": str(issue.get("description") or issue.get("message") or "文档质量问题"),
                    "answer": f"维度 {issue.get('dimension') or issue['_dim']}，扣分 {issue.get('deduction', '-')}，定位：{issue.get('location') or '整篇'}",
                    "qa_type": "document_issue",
                    "evidence": {
                        "chunk_id": None,
                        "chunk_index": issue.get("paragraph_index"),
                        "snippet": str(issue.get("excerpt") or ""),
                        "document": item.title,
                        "rule": issue.get("rule"),
                    },
                    "enqueued_at": dq.updated_at.isoformat() if dq.updated_at else None,
                    "to_approval": False,
                    "approval_request_id": None,
                    "severity": issue.get("severity"),
                })

    # ---- 仅已转审批筛选 ----
    # 必须作用于两侧来源（QA/图谱确认项 + 文档问题项）聚合之后的全集，
    # 且在排序/分页/统计之前生效，保证 total 与 counts 与筛选口径一致。
    if to_approval is not None:
        queue = [
            it for it in queue
            if (bool(it.get("to_approval")) or bool(it.get("approval_request_id"))) == to_approval
        ]

    if order == "confidence_asc":
        queue.sort(key=lambda x: (x["confidence"] is None, x["confidence"] if x["confidence"] is not None else 0.0))
    else:
        queue.sort(key=lambda x: x["enqueued_at"] or "", reverse=True)

    total = len(queue)
    start_idx = (page - 1) * page_size
    items = queue[start_idx:start_idx + page_size]
    counts = {"qa": 0, "graph": 0, "docissue": 0}
    for it in queue:
        counts[it["item_type"]] += 1
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "counts": counts,
        "low_confidence_threshold": thresholds["low_confidence_threshold"],
        "items": items,
    }


async def _mark_issue(db: AsyncSession, knowledge_id, dim: str, idx: int, status: str) -> bool:
    """把 DocumentQuality.dimensions 中指定问题项置为 resolved/ignored"""
    from app.models.governance import DocumentQuality
    dq = (await db.execute(
        select(DocumentQuality).where(DocumentQuality.knowledge_id == _to_uuid(knowledge_id))
    )).scalar_one_or_none()
    if dq is None or not isinstance(dq.dimensions, dict):
        return False
    dim_obj = dq.dimensions.get(dim)
    if not isinstance(dim_obj, dict):
        return False
    issues = dim_obj.get("issues") or []
    if idx < 0 or idx >= len(issues):
        return False
    issues[idx]["status"] = status
    issues[idx]["resolved_at"] = datetime.utcnow().isoformat()
    dim_obj["issues"] = issues
    dq.dimensions = dict(dq.dimensions)
    dq.issue_count = len(_unresolved_issues(dq.dimensions))
    return True


async def apply_queue_actions(
    db: AsyncSession,
    scope,
    *,
    action: str,
    items: list[dict],
    actor_id=None,
    note: str | None = None,
    write_graph_fn=None,
    enqueue_qa_embed_fn=None,
    enqueue_publish_fn=None,
) -> dict:
    """批量处置：approve / reject / edit_approve，逐条返回成败

    items: [{"id": "qa:...", "question": "...", "answer": "..."}, ...]
    （question/answer 仅 edit_approve 时生效）
    """
    from app.models.knowledge import KnowledgeBase, KnowledgeItem, QAPair
    from app.models.pipeline import PipelineRun
    from app.services.review_actions import record_review_action_async

    if action not in ("approve", "reject", "edit_approve"):
        raise ValueError(f"不支持的动作: {action}")

    # 解析目标
    qa_ids: list[uuid.UUID] = []
    docissue_ids: list[tuple[uuid.UUID, str, int]] = []
    edits: dict[str, dict] = {}
    results: list[dict] = []
    for raw in items:
        try:
            it = raw if isinstance(raw, dict) else {"id": str(raw)}
            itype, uid, dim, idx = parse_queue_item_id(it["id"])
            edits[it["id"]] = {"question": it.get("question"), "answer": it.get("answer")}
            if itype in ("qa", "graph"):
                qa_ids.append(uid)
            else:
                docissue_ids.append((uid, dim, idx))
        except ValueError as e:
            results.append({"id": raw if isinstance(raw, str) else raw.get("id"), "success": False, "error": str(e)})

    # QA / 图谱项处置
    pairs_by_id: dict = {}
    if qa_ids:
        rows = (await db.execute(
            select(QAPair, KnowledgeItem, KnowledgeBase.tenant_id)
            .join(KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id)
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
            .where(QAPair.id.in_(qa_ids))
        )).all()
        for pair, item, tenant in rows:
            if scope is not None and tenant != scope:
                continue
            pairs_by_id[pair.id] = (pair, item)

    approved_qa_ids: list[str] = []
    graph_write_count = 0
    touched_runs: set[str] = set()
    seen_qa: set = set()
    for pair, item in pairs_by_id.values():
        qid = str(pair.id)
        item_type = "graph" if pair.qa_type == "graph_confirm" else "qa"
        edit_diff = None
        if action == "edit_approve":
            e = edits.get(f"{item_type}:{qid}") or {}
            new_q = (e.get("question") or "").strip()
            new_a = (e.get("answer") or "").strip()
            edit_diff = {}
            if new_q and new_q != pair.question:
                edit_diff["question"] = {"before": pair.question, "after": new_q}
                pair.question = new_q
            if new_a and new_a != pair.answer:
                edit_diff["answer"] = {"before": pair.answer, "after": new_a}
                pair.answer = new_a
            edit_diff = edit_diff or None

        if action in ("approve", "edit_approve"):
            pair.status = "approved"
            if item_type == "graph" and action == "approve" and write_graph_fn is not None:
                try:
                    ok = await write_graph_fn(db, pair, pair.knowledge_id)
                    if ok:
                        graph_write_count += 1
                except Exception as e:
                    logger.warning(f"[review-queue] 图谱确认写入失败 qa_id={pair.id}: {e}")
            if item_type == "qa":
                approved_qa_ids.append(qid)
        else:
            pair.status = "rejected"

        if pair.source_run_id:
            touched_runs.add(pair.source_run_id)
        await record_review_action_async(
            db, item_type, pair.id,
            "edit_approve" if action == "edit_approve" else action,
            actor_id=actor_id,
            run_id=pair.source_run_id,
            tenant_id=scope,
            enqueued_at=pair.created_at,
            edit_diff=edit_diff,
            note=note,
        )
        results.append({"id": f"{item_type}:{qid}", "success": True})
        seen_qa.add(pair.id)

    # 未命中/越权的 QA 目标 → 失败
    for uid in qa_ids:
        if uid not in seen_qa:
            results.append({"id": f"qa:{uid}", "success": False, "error": "队列项不存在或无权处置"})

    # 文档问题项处置
    for kid, dim, idx in docissue_ids:
        status = "resolved" if action in ("approve", "edit_approve") else "ignored"
        ok = await _mark_issue(db, kid, dim, idx, status)
        results.append({
            "id": f"docissue:{kid}:{dim}:{idx}",
            "success": ok,
            **({} if ok else {"error": "问题项不存在或已处置"}),
        })
        if ok:
            await record_review_action_async(
                db, "document_issue", kid,
                "edit_approve" if action == "edit_approve" else action,
                actor_id=actor_id, tenant_id=scope, note=note,
                edit_diff={"issue": {"dim": dim, "idx": idx, "status": status}},
            )

    # 确认通过 → 触发 QA 向量化
    if approved_qa_ids and enqueue_qa_embed_fn is not None:
        try:
            enqueue_qa_embed_fn(pairs_by_id[uuid.UUID(approved_qa_ids[0])][0].knowledge_id, approved_qa_ids)
        except Exception as e:
            logger.warning(f"[review-queue] 触发 QA 向量化失败: {e}")

    # 收尾：awaiting_review 批次待确认项全部处置 → publishing + 发布
    publishing: list[str] = []
    for run_id in touched_runs:
        run = (await db.execute(
            select(PipelineRun).where(PipelineRun.run_id == run_id)
        )).scalar_one_or_none()
        if run is None or run.status != "awaiting_review":
            continue
        pending = (await db.execute(
            select(QAPair.id).where(
                QAPair.knowledge_id == run.source_id,
                QAPair.status == "pending_review",
            ).limit(1)
        )).scalar_one_or_none()
        if pending is None:
            run.status = "publishing"
            run.current_step = "publish"
            publishing.append(run_id)
            if enqueue_publish_fn is not None:
                try:
                    enqueue_publish_fn(str(run.source_id), run_id)
                except Exception as e:
                    logger.warning(f"[review-queue] 派发发布失败 run_id={run_id}: {e}")

    processed = sum(1 for r in results if r["success"])
    return {
        "action": action,
        "processed": processed,
        "failed": [r for r in results if not r["success"]],
        "results": results,
        "graph_written": graph_write_count,
        "qa_embedded": approved_qa_ids,
        "publishing_runs": publishing,
    }
