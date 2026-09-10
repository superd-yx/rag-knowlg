"""
知识加工流水线 Celery 任务编排（P1-06）

任务链：run_pipeline_task(source_id, doc_type, config)
    parse → clean → extract → generate_qa → validate → build_graph

PipelineRun 状态跟踪：
    pending → running（逐步骤更新 current_step）→ success / failed

设计要点：
1. 流水线对文档内容只读（不重写 document_chunks，避免破坏 P0 的 parse→embed 链路
   与向量索引一致性）；产物为：清洗结果（供下游）、QAPair（pending_review）、
   低置信图谱确认（QAPair qa_type=graph_confirm）、PipelineRun 状态记录
2. extract 步骤内顺带执行跨文档冲突检测（共享实体 + 相似段落 + 结论差异）
3. 每步独立 try/except：失败即记录 error 并置 failed，任务返回 {status: error}
4. config 支持：rules_source（清洗规则来源）、semantic_dedup（是否用 embedding 语义去重）、
   conflict_check（是否做冲突检测）、validate_rules（校验规则）
"""
import asyncio
import hashlib
import os
import uuid
from datetime import datetime

from app.core.logging import logger
from app.models import approval  # noqa: F401  注册 approval_requests 表（QAPair.approval_request_id FK 依赖）
from app.models.knowledge import DocumentChunk, KnowledgeItem
from app.models.pipeline import PipelineRun
from app.rag.pipeline.cleaner import PipelineCleaner, load_rules
from app.rag.pipeline.conflict_detector import conflict_detector
from app.rag.pipeline.extractor import extract_entities
from app.rag.pipeline.graph_builder import build_graph_semi_auto, persist_graph_confirms
from app.rag.pipeline.qa_gen import generate_qa, persist_qa_pairs
from app.rag.pipeline.types import CleanItem, Entities, ParsedDoc
from app.rag.pipeline.validate import validate
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope

PIPELINE_STEPS = ["parse", "clean", "extract", "generate_qa", "validate", "build_graph"]


def _to_uuid(value) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _new_run_id() -> str:
    return f"pl-{uuid.uuid4().hex[:16]}"


# ==================== PipelineRun 状态跟踪 ====================

def create_pipeline_run(source_id, source_type: str = "document", config: dict | None = None) -> str:
    """新建 PipelineRun，返回 run_id"""
    run_id = _new_run_id()
    with sync_session_scope() as db:
        db.add(PipelineRun(
            run_id=run_id,
            source_id=_to_uuid(source_id),
            source_type=source_type,
            status="pending",
            current_step=None,
            total_steps=len(PIPELINE_STEPS),
        ))
    return run_id


def update_pipeline_run(run_id: str, **fields) -> None:
    """更新 PipelineRun（独立 session，避免污染主事务）"""
    try:
        with sync_session_scope() as db:
            run = db.query(PipelineRun).filter(PipelineRun.run_id == run_id).first()
            if run is None:
                logger.warning(f"[pipeline] PipelineRun 不存在: {run_id}")
                return
            for k, v in fields.items():
                setattr(run, k, v)
    except Exception as e:
        logger.warning(f"[pipeline] 更新 PipelineRun 失败 run_id={run_id}: {e}")


# ==================== 流水线步骤 ====================

def _step_parse(source_id: str) -> ParsedDoc:
    """parse：从 KnowledgeItem 取内容/切片；无内容时尝试从原文件解析"""
    with sync_session_scope() as db:
        item = db.get(KnowledgeItem, _to_uuid(source_id))
        if item is None:
            raise ValueError(f"KnowledgeItem 不存在: {source_id}")
        title = item.title
        content = item.content or ""
        chunks = [
            c.content
            for c in db.query(DocumentChunk)
            .filter(DocumentChunk.knowledge_id == item.id)
            .order_by(DocumentChunk.chunk_index.asc())
            .all()
        ]
        file_path = item.file_path or ""
        file_type = item.file_type or ""
        meta = dict(item.extra_meta or {})
        meta["kb_id"] = str(item.kb_id) if item.kb_id else ""

    if not content and not chunks and file_path and os.path.exists(file_path):
        content = _parse_file(file_path, file_type)
    if not content and not chunks:
        raise ValueError(f"无内容可加工（未解析或无文件）: {source_id}")

    return ParsedDoc(
        source_id=str(source_id),
        title=title,
        content=content,
        source_type="document",
        meta=meta,
        chunks=chunks or [content],
    )


def _parse_file(file_path: str, file_type: str) -> str:
    """轻量文件解析（txt/csv/md 直读；其余复用 parse_document_content）"""
    ext = (file_type or os.path.splitext(file_path)[1]).lower().lstrip(".")
    if ext in ("txt", "csv", "md", "log"):
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    try:
        from app.api.v1.knowledge import parse_document_content
        with open(file_path, "rb") as f:
            content_bytes = f.read()
        return asyncio.run(parse_document_content(content_bytes, ext, file_path))
    except Exception as e:
        logger.warning(f"[pipeline] 文件解析失败，降级为空内容: {e}")
        return ""


def _step_clean(run_id: str, doc: ParsedDoc, config: dict):
    """clean：清洗 + 去重（config.semantic_dedup=True 时启用 embedding 语义去重）"""
    # P1-13：config["rules"] 支持直接注入治理中台配置的规则（优先级最高）；
    # 否则按 rules_source（default / db / JSON 文件）加载
    rules = config.get("rules") or load_rules(config.get("rules_source", "default"))
    if config.get("semantic_dedup"):
        from app.rag.embedding import embedding_manager
        cleaner = PipelineCleaner(embed_fn=embedding_manager.embed_texts, rules=rules)
        result = asyncio.run(cleaner.aclean(doc, rules))
    else:
        result = PipelineCleaner(rules=rules).clean(doc, rules)
    # 清洗结果回填到 doc，供 extract / generate_qa 使用
    doc.chunks = [it.text for it in result.items]
    if result.items:
        doc.content = "\n".join(it.text for it in result.items)
    logger.info(
        f"[pipeline] clean 完成: {doc.source_id} 原{result.original_count}→"
        f"现{result.final_count}，去水印{result.removed_watermarks}，"
        f"术语统一{result.unified_terms}，去重{len(result.dedup_trace)}"
    )
    return result


def _step_extract(run_id: str, doc: ParsedDoc, config: dict) -> tuple[Entities, list]:
    """extract：结构化抽取 + 顺带跨文档冲突检测"""
    entities = extract_entities(doc)
    conflicts: list = []
    if config.get("conflict_check", True):
        conflicts = _detect_conflicts_for(doc, entities)
    return entities, conflicts


def _detect_conflicts_for(doc: ParsedDoc, entities: Entities) -> list:
    """对同主题（共享实体）文档做冲突检测"""
    kb_id = doc.meta.get("kb_id", "")
    if not kb_id:
        return []
    try:
        from app.rag.entity_extractor import entity_extractor as _ee
        current_names = {e.name for e in entities.entities}
        if not current_names:
            return []
        siblings: list[ParsedDoc] = []
        with sync_session_scope() as db:
            items = (
                db.query(KnowledgeItem)
                .filter(
                    KnowledgeItem.kb_id == _to_uuid(kb_id),
                    KnowledgeItem.status.in_(["approved", "indexed", "parsed"]),
                )
                .limit(50)
                .all()
            )
            for it in items:
                if str(it.id) == str(doc.source_id):
                    continue
                text = f"{it.title} {it.content or ''}"
                if not text.strip():
                    continue
                ents = {e.name for e in _ee.extract(text[:2000], max_entities=10)}
                if ents & current_names:
                    siblings.append(ParsedDoc(
                        source_id=str(it.id),
                        title=it.title,
                        content=it.content or "",
                    ))
        if not siblings:
            return []
        reports = conflict_detector.detect([doc] + siblings)
        return [r.to_dict() for r in reports]
    except Exception as e:
        logger.warning(f"[pipeline] 冲突检测失败: {e}")
        return []


def _step_generate_qa(run_id: str, doc: ParsedDoc, config: dict) -> int:
    """generate_qa：批量生成 QA 并写 QAPair（pending_review）"""
    chunks = doc.chunks or [doc.content]
    qa_rows = generate_qa(chunks, metadata={"title": doc.title})
    with sync_session_scope() as db:
        count = persist_qa_pairs(db, _to_uuid(doc.source_id), qa_rows)
    logger.info(f"[pipeline] QA 生成完成: {doc.source_id} 生成{len(qa_rows)} 新写{count}")
    return count


def _step_validate(run_id: str, doc: ParsedDoc, config: dict):
    """validate：唯一性/完整性/规则校验与质量打分"""
    items = [CleanItem(text=t) for t in (doc.chunks or [doc.content])]
    return validate(items, config.get("validate_rules"))


def _step_build_graph(run_id: str, doc: ParsedDoc, entities: Entities, config: dict) -> dict:
    """build_graph：高置信直写 Neo4j，低置信进人工确认队列"""
    result = asyncio.run(build_graph_semi_auto(
        doc.source_id,
        doc.title,
        entities,
        kb_id=doc.meta.get("kb_id", ""),
    ))
    confirm_count = 0
    if result["pending_confirm"]:
        with sync_session_scope() as db:
            confirm_count = persist_graph_confirms(
                db, _to_uuid(doc.source_id), result["pending_confirm"]
            )
    result["confirm_count"] = confirm_count
    return result


# ==================== 流水线编排任务 ====================

def _record_clean_task(run_id: str, task_type: str, input_hash: str | None = None,
                       output_hash: str | None = None, status: str = "success",
                       error: str | None = None, duration_ms: int | None = None) -> None:
    """记录 CleanTask（P1-13 治理中台）：独立 session + 失败仅告警，不阻塞流水线"""
    try:
        from app.models.governance import CleanTask
        with sync_session_scope() as db:
            db.add(CleanTask(
                run_id=run_id, task_type=task_type, input_hash=input_hash,
                output_hash=output_hash, status=status, error=error,
                duration_ms=duration_ms,
            ))
    except Exception as e:
        logger.warning("[pipeline] 记录 CleanTask 失败 run_id={} : {}", run_id, e)


def _h(data) -> str | None:
    """内容哈希（供 CleanTask 哈希级比对）"""
    try:
        import hashlib
        return hashlib.sha256(str(data).encode("utf-8")).hexdigest()
    except Exception:
        return None


def json_dump(data) -> str:
    """dataclass/对象安全序列化（供哈希计算）"""
    try:
        import dataclasses
        import json
        if isinstance(data, (list, tuple)) and data and dataclasses.is_dataclass(data[0]):
            data = [dataclasses.asdict(x) for x in data]
        return json.dumps(data, ensure_ascii=False, default=str)
    except Exception:
        return str(data)


@celery_app.task(name="pipeline.run")
def run_pipeline_task(source_id: str, source_type: str = "document", config: dict | None = None,
                      run_id: str | None = None):
    """知识加工流水线：parse → clean → extract → generate_qa → validate → build_graph

    Args:
        source_id: 知识条目 ID（KnowledgeItem.id）
        source_type: 来源类型（document）
        config: 流水线配置（rules_source / rules / semantic_dedup / conflict_check / validate_rules）
        run_id: 可选，外部预建的 PipelineRun.run_id（P1-13 治理中台在 API 层预建以便
                立即返回 run_id）；为空时内部新建（向后兼容 Task 8 行为）
    """
    config = config or {}
    run_id = run_id or create_pipeline_run(source_id, source_type, config)
    logger.info(f"[pipeline] 开始流水线 run_id={run_id} source_id={source_id}")
    update_pipeline_run(run_id, status="running", current_step="parse")
    import time as _time
    _t0 = _time.monotonic()
    try:
        _s = _time.monotonic()
        doc = _step_parse(source_id)
        _record_clean_task(run_id, "parse", output_hash=_h(doc.content),
                           duration_ms=int((_time.monotonic() - _s) * 1000))

        update_pipeline_run(run_id, current_step="clean")
        _s = _time.monotonic()
        clean_result = _step_clean(run_id, doc, config)
        _record_clean_task(
            run_id, "clean",
            input_hash=_h("\n".join(doc.chunks) if doc.chunks else doc.content),
            output_hash=_h(json_dump(clean_result.items)),
            duration_ms=int((_time.monotonic() - _s) * 1000),
        )

        update_pipeline_run(run_id, current_step="extract")
        _s = _time.monotonic()
        entities, conflicts = _step_extract(run_id, doc, config)
        _record_clean_task(run_id, "extract",
                           input_hash=_h("\n".join(doc.chunks) if doc.chunks else doc.content),
                           output_hash=_h(entities.entities), duration_ms=int((_time.monotonic() - _s) * 1000))

        update_pipeline_run(run_id, current_step="generate_qa")
        _s = _time.monotonic()
        qa_count = _step_generate_qa(run_id, doc, config)
        _record_clean_task(run_id, "generate_qa", input_hash=_h(doc.chunks),
                           output_hash=_h({"qa_count": qa_count}),
                           duration_ms=int((_time.monotonic() - _s) * 1000))

        update_pipeline_run(run_id, current_step="validate")
        _s = _time.monotonic()
        quality = _step_validate(run_id, doc, config)
        _record_clean_task(run_id, "validate", input_hash=_h(doc.chunks),
                           output_hash=_h(quality.total), duration_ms=int((_time.monotonic() - _s) * 1000))

        update_pipeline_run(run_id, current_step="build_graph")
        _s = _time.monotonic()
        graph_result = _step_build_graph(run_id, doc, entities, config)
        _record_clean_task(run_id, "build_graph", input_hash=_h(entities.entities),
                           output_hash=_h(graph_result), duration_ms=int((_time.monotonic() - _s) * 1000))

        update_pipeline_run(
            run_id,
            status="success",
            current_step="done",
            finished_at=datetime.utcnow(),
        )
        logger.info(f"[pipeline] 流水线完成 run_id={run_id} source_id={source_id}"
                    f"（总耗时 {int((_time.monotonic() - _t0) * 1000)}ms）")
        return {
            "status": "success",
            "run_id": run_id,
            "source_id": source_id,
            "qa_count": qa_count,
            "clean": {
                "original_count": clean_result.original_count,
                "final_count": clean_result.final_count,
                "dedup_count": len(clean_result.dedup_trace),
                "unified_terms": clean_result.unified_terms,
            },
            "entities": len(entities.entities),
            "relations": len(entities.relations),
            "conflicts": len(conflicts),
            "quality_score": quality.total,
            "graph": graph_result,
        }
    except Exception as e:
        logger.error("[pipeline] 流水线失败 run_id={} source_id={} : {}", run_id, source_id, e, exc_info=True)
        _record_clean_task(run_id, "pipeline", status="failed", error=str(e)[:2000])
        update_pipeline_run(
            run_id,
            status="failed",
            error=str(e)[:2000],
            finished_at=datetime.utcnow(),
        )
        return {"status": "error", "run_id": run_id, "source_id": source_id, "error": str(e)}
