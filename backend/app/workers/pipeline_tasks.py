"""
知识加工流水线 Celery 任务编排（P1-06 / 可恢复化 / 信息架构重构·链路模板）

任务链（阶段 A 起按链路模板执行，见 PIPELINE_TEMPLATES）：
    document   : parse → clean → chunk → embed → publish
    qa_generate: parse → clean → extract → generate_qa → validate → embed → publish
    qa_import  : import → validate → embed → publish
    旧批次（pipeline_template 为空）沿用旧 6 步：parse → clean → extract →
                generate_qa → validate → build_graph（续跑行为不回归）

PipelineRun 状态跟踪（见 app/rag/pipeline/run_state.py）：
    pending → running → awaiting_review → publishing → success
    异常分支：running → failed（非终态，可 resume 续跑回 running）

设计要点：
1. 流水线对文档内容只读（不重写 document_chunks，避免破坏 P0 的 parse→embed 链路
   与向量索引一致性）；产物为：清洗结果（供下游）、QAPair（pending_review）、
   低置信图谱确认（QAPair qa_type=graph_confirm）、冲突记录（ConflictRecord）、
   PipelineRun 状态 + result_summary
2. extract 步骤内顺带执行跨文档冲突检测（共享实体 + 相似段落 + 结论差异），
   结果落库 ConflictRecord（run_id + 文档对 + 主题 幂等）
3. 步骤级重试：消费 PIPELINE_STEP_MAX_RETRIES / PIPELINE_STEP_RETRY_BACKOFF_SECONDS，
   失败按指数退避重试；重试仍失败才置 failed，且保留已完成步骤产物
4. 断点续跑：resume_pipeline_run(run_id) 依据该 run 下 CleanTask.status=success 的
   task_type 判定已完成步骤，从失败步骤继续，保持同一 run_id
5. LLM 增强开关：PIPELINE_LLM_RELATIONS_ENABLED（extract 关系抽取）、
   PIPELINE_LLM_CONFLICT_ANNOTATION_ENABLED（冲突结论标注），默认关闭时与改造前逐字一致
6. 收尾：待确认项 >0 → awaiting_review（不自动发布）；=0 → publishing（沿用既有发布路径，
   发布完成后由 mark_run_published 置 success）
7. 文档质量评估钩子（validate 之后）：防御性调用 app.services.doc_quality，异常不影响主流程
8. config 支持：rules_source（清洗规则来源，默认 db，与 services.governance 一致）、
   semantic_dedup（是否用 embedding 语义去重）、conflict_check（是否做冲突检测）、
   validate_rules（校验规则）、qa_pairs（qa_import 模板导入数据）
"""
import asyncio
import os
import time
import uuid
from datetime import datetime

from app.core.config import settings
from app.core.logging import logger
from app.models import approval  # noqa: F401  注册 approval_requests 表（QAPair.approval_request_id FK 依赖）
from app.models.knowledge import DocumentChunk, KnowledgeItem
from app.models.pipeline import PipelineRun
from app.rag.pipeline.cleaner import PipelineCleaner, load_rules
from app.rag.pipeline.conflict_detector import conflict_detector
from app.rag.pipeline.extractor import aextract_entities, extract_entities
from app.rag.pipeline.graph_builder import build_graph_semi_auto, persist_graph_confirms
from app.rag.pipeline.qa_gen import generate_qa, persist_qa_pairs
from app.rag.pipeline.run_state import (
    AWAITING_REVIEW,
    FAILED,
    PUBLISHING,
    RUNNING,
    SUCCESS,
    transition,
)
from app.rag.pipeline.types import CleanItem, Entities, ParsedDoc
from app.rag.pipeline.validate import validate
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope

# 链路模板（信息架构重构 3.1：3 种数据类型链路；节点 key 与 CleanTask.task_type 兼容，
# chunk / embed / import 为新增轻量节点）
PIPELINE_TEMPLATES: dict[str, list[str]] = {
    "document": ["parse", "clean", "chunk", "embed", "publish"],
    "qa_generate": ["parse", "clean", "extract", "generate_qa", "validate", "embed", "publish"],
    "qa_import": ["import", "validate", "embed", "publish"],
}

# 模板展示元数据（创建表单/链路图共用，前端唯一数据源由 API /governance/pipeline-templates 下发）
PIPELINE_TEMPLATE_META: dict[str, dict] = {
    "document": {"label": "文档全文切片向量化"},
    "qa_generate": {"label": "智能QA对生成"},
    "qa_import": {"label": "手动QA对导入"},
}

# 节点明细（key → (label, group)），见设计方案 3.1 节点明细表
PIPELINE_NODE_META: dict[str, tuple[str, str]] = {
    "parse": ("解析", "加工"),
    "clean": ("清洗", "加工"),
    "chunk": ("切片", "加工"),
    "extract": ("抽取", "加工"),
    "generate_qa": ("QA生成", "质检"),
    "validate": ("校验", "质检"),
    "import": ("导入", "加工"),
    "embed": ("向量化", "发布"),
    "publish": ("发布", "发布"),
}

# 旧 6 步固定序列（legacy）：旧批次（pipeline_template 为空）执行/续跑沿用，
# 保证行为不回归（向后兼容别名 PIPELINE_STEPS）
PIPELINE_STEPS = ["parse", "clean", "extract", "generate_qa", "validate", "build_graph"]
_LEGACY_STEPS = PIPELINE_STEPS
# legacy 特有步骤：其 CleanTask 成功记录可作为旧批次判定依据
_LEGACY_ONLY_STEPS = {"extract", "generate_qa", "build_graph"}


def _to_uuid(value) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _to_uuid_soft(value):
    """尽力转 UUID；无法转换（如测试用的 'a'/'b' 标识）返回 None，不抛异常"""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def _new_run_id() -> str:
    return f"pl-{uuid.uuid4().hex[:16]}"


def resolve_pipeline_template(source_type: str | None) -> str:
    """按 source_type 推导链路模板 key（创建批次回填 / API 读取侧兼容旧数据共用）

    - qa_generate / qa 等 → "qa_generate"
    - qa_import / import / manual 等 → "qa_import"
    - 其他（document / 空）→ "document"
    """
    s = (source_type or "").strip().lower()
    if s in ("qa_generate", "qa", "qa_gen", "qa_generation"):
        return "qa_generate"
    if s in ("qa_import", "import", "manual", "qa_manual", "excel_import"):
        return "qa_import"
    return "document"


def _resolve_steps_spec(run_id: str, source_type: str | None = None) -> tuple[str, list[str]]:
    """解析本次执行的模板 key + 步骤序列

    优先级：
    1. run.pipeline_template 已回填（新批次）→ 对应模板步骤
    2. 旧批次（字段为空）→ 沿用旧 6 步序列（legacy），保证执行/续跑行为不回归
    3. 读库失败/查无 run → 按 source_type 尽力推导（默认 legacy）
    """
    try:
        with sync_session_scope() as db:
            run = db.query(PipelineRun).filter(PipelineRun.run_id == run_id).first()
            if run is not None and run.pipeline_template in PIPELINE_TEMPLATES:
                return run.pipeline_template, PIPELINE_TEMPLATES[run.pipeline_template]
    except Exception as e:
        logger.warning(f"[pipeline] 读取 PipelineRun 模板失败 run_id={run_id}: {e}")
    key = resolve_pipeline_template(source_type)
    if key in PIPELINE_TEMPLATES:
        return key, PIPELINE_TEMPLATES[key]
    return "legacy", _LEGACY_STEPS


def _doc_chunks(doc: ParsedDoc | None):
    if doc is None:
        return None
    return doc.chunks or [doc.content]


def _doc_text(doc: ParsedDoc | None):
    if doc is None:
        return None
    return "\n".join(doc.chunks) if doc.chunks else doc.content


# ==================== PipelineRun 状态跟踪 ====================

def create_pipeline_run(source_id, source_type: str = "document", config: dict | None = None) -> str:
    """新建 PipelineRun，返回 run_id

    按 source_type 解析链路模板并回填 pipeline_template，total_steps 取模板长度。
    """
    template_key = resolve_pipeline_template(source_type)
    run_id = _new_run_id()
    with sync_session_scope() as db:
        db.add(PipelineRun(
            run_id=run_id,
            source_id=_to_uuid(source_id),
            source_type=source_type,
            pipeline_template=template_key,
            status="pending",
            current_step=None,
            total_steps=len(PIPELINE_TEMPLATES[template_key]),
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


def set_run_status(run_id: str, target: str, *, force: bool = False, **fields) -> None:
    """按状态机推进 PipelineRun.status（非法迁移抛 InvalidRunTransitionError）

    force=True 时跳过迁移校验（用于续跑等特殊恢复场景）。
    """
    with sync_session_scope() as db:
        run = db.query(PipelineRun).filter(PipelineRun.run_id == run_id).first()
        if run is None:
            logger.warning(f"[pipeline] PipelineRun 不存在: {run_id}")
            return
        current = run.status
        if current != target:
            if not force:
                transition(current, target)
            run.status = target
        for k, v in fields.items():
            setattr(run, k, v)


def mark_run_published(run_id: str) -> None:
    """发布动作完成后把批次状态置 success（publishing → success，幂等）"""
    try:
        set_run_status(run_id, SUCCESS, current_step="done", finished_at=datetime.utcnow())
    except Exception as e:
        logger.warning(f"[pipeline] 标记发布完成失败 run_id={run_id}: {e}")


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
    """轻量文件解析（txt/csv/log 直读；md 识别表格后直读；其余复用 parse_document_content）"""
    ext = (file_type or os.path.splitext(file_path)[1]).lower().lstrip(".")
    if ext in ("txt", "csv", "log"):
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    if ext == "md":
        # md 需识别 markdown 表格并包 [表格] 标记，否则下游 extract_chunk_meta
        # 无法判定 source_type='table'，导致表格行级索引/表格压缩在治理链路上失效。
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            md_text = f.read()
        from app.api.v1.knowledge import _markdown_tables_to_marked
        return _markdown_tables_to_marked(md_text)
    try:
        from app.api.v1.knowledge import parse_document_content
        with open(file_path, "rb") as f:
            content_bytes = f.read()
        return asyncio.run(parse_document_content(content_bytes, ext, file_path))
    except Exception as e:
        logger.warning(f"[pipeline] 文件解析失败，降级为空内容: {e}")
        return ""


def _step_clean(run_id: str, doc: ParsedDoc, config: dict):
    """clean：清洗 + 去重（config.semantic_dedup=True 时启用 embedding 语义去重）

    P1-13：config["rules"] 支持直接注入治理中台配置的规则（优先级最高）；
    否则按 rules_source（default / db / JSON 文件）加载，默认 "db"（与 services.governance
    默认一致，使规则页配置的清洗/术语规则生效，见 3.9.2 修复）；
    DB 规则不可用（表未建/异常）时静默回退内置默认规则，不阻断加工。
    """
    rules = config.get("rules")
    if rules is None:
        source = config.get("rules_source", "db")
        if source == "db":
            # 复用治理服务同一加载入口（governance_rules 表，含 DEFAULT_RULES 深合并）
            try:
                from app.services.governance import load_rules_from_db
                rules = load_rules_from_db()
            except Exception as e:
                logger.warning(f"[pipeline] 治理规则表加载失败，回退内置默认: {e}")
                rules = load_rules("default")
        else:
            rules = load_rules(source)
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


def _llm_relations_enabled() -> bool:
    """PIPELINE_LLM_RELATIONS_ENABLED 开关（默认关闭，关闭时保持同步规则路径）"""
    try:
        return bool(getattr(settings, "PIPELINE_LLM_RELATIONS_ENABLED", False))
    except Exception:
        return False


def _llm_conflict_annotation_enabled() -> bool:
    """PIPELINE_LLM_CONFLICT_ANNOTATION_ENABLED 开关（默认关闭）"""
    try:
        return bool(getattr(settings, "PIPELINE_LLM_CONFLICT_ANNOTATION_ENABLED", False))
    except Exception:
        return False


def _step_extract(run_id: str, doc: ParsedDoc, config: dict) -> tuple[Entities, list]:
    """extract：结构化抽取 + 顺带跨文档冲突检测

    开启 PIPELINE_LLM_RELATIONS_ENABLED 时走 aextract_entities（LLM 关系抽取），
    否则与改造前完全一致（同步 extract_entities）。
    """
    if _llm_relations_enabled():
        entities = asyncio.run(aextract_entities(doc, with_llm_relations=True))
    else:
        entities = extract_entities(doc)
    conflicts: list = []
    if config.get("conflict_check", True):
        conflicts = _detect_conflicts_for(doc, entities)
    return entities, conflicts


def _detect_conflicts_for(doc: ParsedDoc, entities: Entities) -> list:
    """对同主题（共享实体）文档做冲突检测

    开启 PIPELINE_LLM_CONFLICT_ANNOTATION_ENABLED 时走 adetect（LLM 结论标注），
    否则与改造前完全一致（同步 detect）。
    """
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
        if _llm_conflict_annotation_enabled():
            reports = asyncio.run(conflict_detector.adetect([doc] + siblings))
        else:
            reports = conflict_detector.detect([doc] + siblings)
        return [r.to_dict() for r in reports]
    except Exception as e:
        logger.warning(f"[pipeline] 冲突检测失败: {e}")
        return []


def _step_generate_qa(run_id: str, doc: ParsedDoc, config: dict) -> int:
    """generate_qa：批量生成 QA 并写 QAPair（pending_review，回填 source_run_id）"""
    chunks = doc.chunks or [doc.content]
    qa_rows = generate_qa(chunks, metadata={"title": doc.title})
    # 治理整改 Task 5：QA 生成后按启用的 qa_quality 规则重算 quality_score
    # 并决策 pending_review（不达标进待确认）。异常不阻断主流程。
    try:
        from app.services.qa_quality import apply_qa_quality_rules, load_qa_quality_rules
        qa_cfg = load_qa_quality_rules()
        if qa_cfg:
            apply_qa_quality_rules(qa_rows, config=qa_cfg, chunks=chunks)
    except Exception as e:
        logger.warning("[pipeline] QA 质量规则评估失败（跳过，不影响主流程）: {}", e)
    with sync_session_scope() as db:
        count = persist_qa_pairs(
            db, _to_uuid(doc.source_id), qa_rows, source_run_id=run_id
        )
    logger.info(f"[pipeline] QA 生成完成: {doc.source_id} 生成{len(qa_rows)} 新写{count}")
    return count


def _qa_texts_for(source_id, run_id: str | None = None) -> list:
    """该知识条目下、指定 run 产出的 QA 对文本（qa_import 模板 validate 用）"""
    texts: list = []
    try:
        from app.models.knowledge import QAPair
        with sync_session_scope() as db:
            q = db.query(QAPair).filter(QAPair.knowledge_id == _to_uuid_soft(str(source_id)))
            if run_id:
                q = q.filter(QAPair.source_run_id == run_id)
            rows = q.all()
        for r in rows:
            t = f"{r.question} {r.answer}".strip()
            if t:
                texts.append(t)
    except Exception as e:
        logger.warning(f"[pipeline] 读取 QA 文本失败 source_id={source_id}: {e}")
    return texts


def _step_validate(run_id: str, doc: ParsedDoc | None, config: dict):
    """validate：唯一性/完整性/规则校验与质量打分

    - document / qa_generate 模板：校验清洗后的切片文本
    - qa_import 模板（doc 为 None）：校验已导入的 QA 对文本（question + answer 拼接）
    P1-13：config.validate_rules 优先；缺省从治理规则表加载 validate 类型规则
    （复用 services.governance.load_validate_rules_from_db 同一入口，见 3.9.2 修复）；
    DB 规则不可用时静默回退内置默认规则。
    """
    if doc is not None:
        items = [CleanItem(text=t) for t in (doc.chunks or [doc.content])]
    else:
        items = [CleanItem(text=t) for t in _qa_texts_for(config.get("source_id"), run_id)]
    rules = config.get("validate_rules")
    if rules is None:
        try:
            from app.services.governance import load_validate_rules_from_db
            rules = load_validate_rules_from_db()
        except Exception as e:
            logger.warning(f"[pipeline] 校验规则表加载失败，回退内置默认: {e}")
            rules = None
    return validate(items, rules)


def _step_chunk(run_id: str, doc: ParsedDoc | None, config: dict) -> dict:
    """chunk：确认 DocumentChunk 切片产出（轻量节点）

    切片已在 parse 步骤从 document_chunks 读取（无切片时整篇作为单切片），
    此处仅校验非空并返回切片统计，供步骤轨道展示；不重复造轮子。
    """
    chunks = _doc_chunks(doc) or []
    return {"chunk_count": len(chunks), "source": "parse_产物"}


def _step_embed(run_id: str, doc: ParsedDoc | None, config: dict,
                template_key: str = "document") -> dict:
    """embed：QA 向量化 / 文档切片向量化（发布期轻量节点）

    - qa_generate / qa_import 模板：向量化该知识条目下的 QA 对（embed_qa_pairs_task，
      qa_ids 为空 = 向量全部已通过 QA）；复用确认队列的向量化入口
    - document 模板：向量化文档切片（embed_chunks_task）
    派发失败仅告警并返回 dispatched=False，不阻断流水线（与 publish 步骤既有容错一致）。
    """
    source_id = doc.source_id if doc is not None else config.get("source_id")
    if not source_id:
        return {"dispatched": False, "error": "缺少 source_id"}
    try:
        if template_key in ("qa_generate", "qa_import"):
            from app.workers.embedding_task import embed_qa_pairs_task
            embed_qa_pairs_task.delay(str(source_id), [])
            return {"dispatched": True, "target": "qa_pairs"}
        from app.workers.embedding_task import embed_chunks_task
        embed_chunks_task.delay(str(source_id))
        return {"dispatched": True, "target": "document_chunks"}
    except Exception as e:
        logger.warning(f"[pipeline] embed 派发失败 run_id={run_id}: {e}")
        return {"dispatched": False, "target": template_key, "error": str(e)[:500]}


def _step_import(run_id: str, doc: ParsedDoc | None, config: dict) -> int:
    """import：手动/Excel QA 对导入（qa_import 模板专用轻量节点）

    config["qa_pairs"]: [{"question", "answer", "qa_type", "quality_score"}]
    复用 persist_qa_pairs 幂等写库（同 question 跳过）；无待导入数据时返回 0（不报错）。
    """
    rows = config.get("qa_pairs") or []
    if not rows:
        return 0
    source_id = doc.source_id if doc is not None else config.get("source_id")
    if not source_id:
        return 0
    norm = []
    for r in rows:
        q = (r.get("question") or "").strip()
        a = (r.get("answer") or "").strip()
        if not q or not a:
            continue
        norm.append({
            "question": q,
            "answer": a,
            "qa_type": r.get("qa_type") or "manual",
            "confidence": r.get("quality_score") or r.get("confidence") or 0.8,
        })
    if not norm:
        return 0
    with sync_session_scope() as db:
        count = persist_qa_pairs(db, _to_uuid(source_id), norm, source_run_id=run_id)
    logger.info(f"[pipeline] QA 导入完成: {source_id} 导入{len(norm)} 新写{count}")
    return count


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


# ==================== 步骤级重试 / 记录 ====================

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


def step_retry_config() -> tuple[int, int]:
    """步骤级重试配置：(最大重试次数, 退避基数秒)；读取失败回退 (0, 0)"""
    try:
        max_retries = int(getattr(settings, "PIPELINE_STEP_MAX_RETRIES", 0) or 0)
        backoff = int(getattr(settings, "PIPELINE_STEP_RETRY_BACKOFF_SECONDS", 0) or 0)
    except Exception:
        max_retries, backoff = 0, 0
    return max(0, max_retries), max(0, backoff)


def run_step_with_retry(run_id: str, task_type: str, fn, *,
                        input_hash: str | None = None,
                        output_hash_fn=None,
                        durations: dict | None = None):
    """执行单个步骤并在失败后按指数退避重试

    - 成功：落 CleanTask(status=success) 并返回结果
    - 每次失败重试：落 CleanTask(status=retrying)（error 中标注重试次数）+ 退避等待
    - 重试耗尽仍失败：落 CleanTask(status=failed) 并抛出原异常（已完成步骤产物保留）
    """
    max_retries, backoff = step_retry_config()
    attempts = max_retries + 1
    for attempt in range(attempts):
        t0 = time.monotonic()
        try:
            result = fn()
        except Exception as e:
            dur = int((time.monotonic() - t0) * 1000)
            if attempt >= attempts - 1:
                _record_clean_task(run_id, task_type, input_hash=input_hash,
                                   status="failed", error=str(e)[:2000], duration_ms=dur)
                raise
            _record_clean_task(
                run_id, task_type, input_hash=input_hash, status="retrying",
                error=f"[重试 {attempt + 1}/{max_retries}] {str(e)[:1800]}", duration_ms=dur,
            )
            wait = backoff * (2 ** attempt)
            if wait > 0:
                logger.warning(
                    f"[pipeline] 步骤 {task_type} 第 {attempt + 1} 次失败，{wait}s 后重试: {e}"
                )
                time.sleep(wait)
            continue
        dur = int((time.monotonic() - t0) * 1000)
        _record_clean_task(
            run_id, task_type, input_hash=input_hash,
            output_hash=output_hash_fn(result) if output_hash_fn is not None else None,
            status="success", duration_ms=dur,
        )
        if durations is not None:
            durations[task_type] = dur
        return result
    raise RuntimeError(f"步骤 {task_type} 执行失败")


# ==================== 结果落库辅助 ====================

def _load_completed_steps(run_id: str) -> set[str]:
    """已成功步骤集合：该 run_id 下 CleanTask.status == success 的 task_type"""
    try:
        from app.models.governance import CleanTask
        with sync_session_scope() as db:
            rows = db.query(CleanTask).filter(
                CleanTask.run_id == run_id, CleanTask.status == "success"
            ).all()
        return {r.task_type for r in rows if getattr(r, "task_type", None)}
    except Exception as e:
        logger.warning(f"[pipeline] 读取已完成步骤失败 run_id={run_id}: {e}")
        return set()


def _count_pending_confirms(knowledge_id) -> int:
    """该 run 关联的待确认项数量（QAPair.status == pending_review）"""
    try:
        from app.models.knowledge import QAPair
        with sync_session_scope() as db:
            rows = db.query(QAPair).filter(
                QAPair.knowledge_id == _to_uuid_soft(str(knowledge_id)),
                QAPair.status == "pending_review",
            ).all()
        return len(rows)
    except Exception as e:
        logger.warning(f"[pipeline] 统计待确认项失败 knowledge_id={knowledge_id}: {e}")
        return 0


def _count_qa(knowledge_id) -> int:
    """该知识条目已写入的 QA 总数（续跑跳过 generate_qa 时复用）"""
    try:
        from app.models.knowledge import QAPair
        with sync_session_scope() as db:
            rows = db.query(QAPair).filter(
                QAPair.knowledge_id == _to_uuid_soft(str(knowledge_id))
            ).all()
        return len(rows)
    except Exception as e:
        logger.warning(f"[pipeline] 统计 QA 失败 knowledge_id={knowledge_id}: {e}")
        return 0


def _persist_conflict_records(run_id: str, conflicts: list) -> int:
    """冲突结果落库 ConflictRecord（幂等：run_id + 文档对 + 主题 不重复插入）

    字段映射：run_id / doc_a_id(item_a) / doc_b_id(item_b) / topic /
    detail(报告 to_dict) / confidence / severity / status=pending（待处置）。
    """
    if not conflicts:
        return 0
    try:
        from app.models.governance import ConflictRecord
        with sync_session_scope() as db:
            existing: set[tuple[str, str, str]] = set()
            try:
                rows = db.query(ConflictRecord).filter(
                    ConflictRecord.run_id == run_id
                ).all()
                for r in rows:
                    existing.add((str(r.doc_a_id), str(r.doc_b_id), r.topic))
            except Exception:
                existing = set()
            added = 0
            for c in conflicts:
                d = c if isinstance(c, dict) else {}
                doc_a = _to_uuid_soft(d.get("item_a"))
                doc_b = _to_uuid_soft(d.get("item_b"))
                topic = (d.get("topic") or "").strip()
                if not topic:
                    topic = (d.get("conclusion_diff") or "").strip() or "未知冲突主题"
                topic = topic[:500]
                key = (str(doc_a), str(doc_b), topic)
                if key in existing:
                    continue
                existing.add(key)
                db.add(ConflictRecord(
                    run_id=run_id,
                    doc_a_id=doc_a,
                    doc_b_id=doc_b,
                    topic=topic,
                    detail=d,
                    confidence=d.get("confidence"),
                    severity=d.get("severity") or "medium",
                    status="pending",
                ))
                added += 1
        return added
    except Exception as e:
        logger.warning(f"[pipeline] 冲突落库失败 run_id={run_id}: {e}")
        return 0


def _evaluate_doc_quality(knowledge_id, run_id: str) -> None:
    """文档级质量评估钩子（防御性调用）

    模块可能未安装或内部抛错，绝不允许影响流水线主流程：失败仅记录 warning。
    """
    try:
        from app.services.doc_quality import evaluate_document_quality_sync
        evaluate_document_quality_sync(knowledge_id=knowledge_id, run_id=run_id)
    except Exception as e:
        logger.warning(f"[pipeline] 文档质量评估跳过 run_id={run_id}: {e}")


def _maybe_create_risk_approval(run_id: str, source_id, conflicts: list) -> None:
    """审批兜底接线：产出待确认项并进入 awaiting_review 时，命中的高风险项自动转审批

    - 高风险条件：高密级（confidential/secret）/ 低置信（< 统一低置信阈值）/ 跨文档高严重级冲突；
    - 常规项（内部密级、置信度达标、无高冲突）不创建审批；
    - 开关 GOVERNANCE_RISK_FALLBACK_ENABLED 关闭时不创建（由 approval_fallback 内部判断）；
    - 任何异常仅告警，绝不影响流水线主流程。
    """
    try:
        from app.services.approval_fallback import (
            create_approval_for_risk_items,
            high_conflict_present,
        )
        from app.services.thresholds import get_thresholds_sync

        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, _to_uuid_soft(str(source_id)))
            if item is None:
                return
            from app.models.knowledge import KnowledgeBase, QAPair
            qa_rows = db.query(QAPair).filter(
                QAPair.knowledge_id == item.id,
                QAPair.status == "pending_review",
            ).all()
            if not qa_rows:
                return
            kb = db.get(KnowledgeBase, item.kb_id) if item.kb_id else None
            tenant_id = kb.tenant_id if kb is not None else None
            threshold = float(get_thresholds_sync(tenant_id)["low_confidence_threshold"])
            create_approval_for_risk_items(
                db, item.id, run_id, qa_rows,
                item.classification, threshold,
                has_high_conflict=high_conflict_present(conflicts),
                actor_id=None, tenant_id=tenant_id,
            )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[pipeline] 高风险转审批兜底跳过 run_id={run_id}: {e}")


def _build_summary(qa_count, pending, quality_total, entities, conflicts,
                   durations: dict, total_ms: int) -> dict:
    """构造 result_summary（成功 / 等待确认 / 失败三条结束路径共用）"""
    return {
        "qa_count": int(qa_count or 0),
        "pending_confirm_count": int(pending or 0),
        "pending_review_count": int(pending or 0),
        "quality_score": quality_total,
        "entity_count": len(entities.entities) if entities is not None else 0,
        "relation_count": len(entities.relations) if entities is not None else 0,
        "conflict_count": len(conflicts or []),
        "step_durations": dict(durations or {}),
        "total_ms": total_ms,
    }


def _build_result(status, run_id, source_id, qa_count, clean_result, entities,
                  conflicts, quality_total, graph_result, summary) -> dict:
    return {
        "status": status,
        "run_id": run_id,
        "source_id": source_id,
        "qa_count": int(qa_count or 0),
        "clean": {
            "original_count": getattr(clean_result, "original_count", 0),
            "final_count": getattr(clean_result, "final_count", 0),
            "dedup_count": len(getattr(clean_result, "dedup_trace", None) or []),
            "unified_terms": getattr(clean_result, "unified_terms", 0),
        } if clean_result is not None else {},
        "entities": len(entities.entities) if entities is not None else 0,
        "relations": len(entities.relations) if entities is not None else 0,
        "conflicts": len(conflicts or []),
        "quality_score": quality_total,
        "graph": graph_result or {},
        "result_summary": summary,
    }


# ==================== 流水线执行核心（run / resume 共用） ====================

def _run_pipeline_core(run_id: str, source_id: str, config: dict, *,
                       completed: set[str], prior: dict,
                       source_type: str | None = None) -> dict:
    """按链路模板步骤顺序执行；已完成步骤仅重建下游所需产物（不重复落记录/副作用）

    - 模板来源：run.pipeline_template（新批次）；旧批次（字段为空）沿用旧 6 步序列
      （legacy，含 build_graph），保证执行/续跑行为不回归（见 _resolve_steps_spec）
    - publish 为派生节点：不参与步骤循环，收尾统一置 publishing / awaiting_review
    - 轻量节点：chunk（校验切片产出，纯计算）、embed（派发向量化，失败仅告警）、
      import（批量写入导入 QA 对，qa_import 模板；无 parse 产物时读取 config.source_id）
    """
    config = dict(config or {})
    # 轻量节点（import/embed/validate）在无 parse 产物时读取 source_id，统一注入避免逐 handler 传参
    config.setdefault("source_id", str(source_id))
    completed = set(completed or ())
    prior = dict(prior or {})
    template_key, steps = _resolve_steps_spec(run_id, source_type)
    durations: dict[str, int] = dict(prior.get("step_durations") or {})
    t0 = time.monotonic()

    doc: ParsedDoc | None = None
    entities: Entities | None = None
    conflicts: list = []
    clean_result = None
    quality = None
    graph_result: dict = {}
    qa_count = prior.get("qa_count")
    quality_total = prior.get("quality_score")

    try:
        for step in steps:
            if step == "publish":
                # 派生节点：由收尾逻辑统一处理（待确认 → awaiting_review；否则 → publishing）
                continue
            if step in completed:
                # 续跑：已完成步骤跳过执行与落记录，仅重建下游产物（纯计算/读库）
                if step == "parse":
                    doc = _step_parse(source_id)
                elif step == "clean":
                    clean_result = _step_clean(run_id, doc, config)
                elif step == "extract":
                    entities, conflicts = _step_extract(run_id, doc, config)
                elif step == "generate_qa":
                    if qa_count is None:
                        qa_count = _count_qa(source_id)
                elif step == "validate":
                    quality = _step_validate(run_id, doc, config)
                    _q = getattr(quality, "total", None)
                    if _q is not None:
                        quality_total = _q
                # chunk / embed / import：轻量节点，续跑跳过（embed 不重复派发向量化）
                continue

            update_pipeline_run(run_id, current_step=step)
            if step == "parse":
                doc = run_step_with_retry(
                    run_id, "parse", lambda: _step_parse(source_id),
                    output_hash_fn=lambda r: _h(getattr(r, "content", "")),
                    durations=durations,
                )
            elif step == "clean":
                clean_result = run_step_with_retry(
                    run_id, "clean", lambda: _step_clean(run_id, doc, config),
                    input_hash=_h(_doc_text(doc)),
                    output_hash_fn=lambda r: _h(json_dump(r.items)),
                    durations=durations,
                )
            elif step == "chunk":
                run_step_with_retry(
                    run_id, "chunk", lambda: _step_chunk(run_id, doc, config),
                    input_hash=_h(_doc_text(doc)),
                    output_hash_fn=lambda r: _h(r),
                    durations=durations,
                )
            elif step == "extract":
                entities, conflicts = run_step_with_retry(
                    run_id, "extract", lambda: _step_extract(run_id, doc, config),
                    input_hash=_h(_doc_text(doc)),
                    output_hash_fn=lambda r: _h(r[0].entities) if r and r[0] is not None else None,
                    durations=durations,
                )
                _persist_conflict_records(run_id, conflicts)
            elif step == "generate_qa":
                qa_count = run_step_with_retry(
                    run_id, "generate_qa", lambda: _step_generate_qa(run_id, doc, config),
                    input_hash=_h(_doc_chunks(doc)),
                    output_hash_fn=lambda r: _h({"qa_count": r}),
                    durations=durations,
                )
            elif step == "validate":
                quality = run_step_with_retry(
                    run_id, "validate", lambda: _step_validate(run_id, doc, config),
                    input_hash=_h(_doc_chunks(doc)),
                    output_hash_fn=lambda r: _h(getattr(r, "total", r)),
                    durations=durations,
                )
                _q = getattr(quality, "total", None)
                if _q is not None:
                    quality_total = _q
                # validate 之后紧邻：文档级质量评估钩子（防御性，失败不影响主流程）
                _evaluate_doc_quality(source_id, run_id)
            elif step == "import":
                qa_count = run_step_with_retry(
                    run_id, "import", lambda: _step_import(run_id, doc, config),
                    output_hash_fn=lambda r: _h({"qa_count": r}),
                    durations=durations,
                )
            elif step == "embed":
                run_step_with_retry(
                    run_id, "embed",
                    lambda: _step_embed(run_id, doc, config, template_key),
                    output_hash_fn=lambda r: _h(r),
                    durations=durations,
                )
            elif step == "build_graph":
                graph_result = run_step_with_retry(
                    run_id, "build_graph", lambda: _step_build_graph(run_id, doc, entities, config),
                    input_hash=_h(entities.entities) if entities is not None else None,
                    output_hash_fn=lambda r: _h(r),
                    durations=durations,
                )

        pending = _count_pending_confirms(source_id)
        total_ms = int((time.monotonic() - t0) * 1000)
        summary = _build_summary(qa_count, pending, quality_total, entities, conflicts, durations, total_ms)
        if pending > 0:
            # 有低置信/待确认项：置 awaiting_review，不自动发布（由 review_queue 清空后推进 publishing）
            # 审批兜底接线：高风险待确认项自动转审批（开关关闭/异常均不影响主流程）
            _maybe_create_risk_approval(run_id, source_id, conflicts)
            # 治理整改：在批次步骤明细中落一条「人工确认」待办节点，使展开批次能看到
            # manual_confirm 步骤并可点击跳转加工确认（前端按 task_type=manual_confirm 渲染+跳转）。
            _record_clean_task(run_id, "manual_confirm", status="pending")
            set_run_status(run_id, AWAITING_REVIEW, current_step="awaiting_review",
                           result_summary=summary)
            logger.info(f"[pipeline] 产出待确认项 {pending} 项，转 awaiting_review run_id={run_id}")
            return _build_result("awaiting_review", run_id, source_id, qa_count, clean_result,
                                 entities, conflicts, quality_total, graph_result, summary)
        # 无待确认项：置 publishing（沿用既有发布路径，发布完成后 mark_run_published → success）
        set_run_status(run_id, PUBLISHING, current_step="publish", result_summary=summary)
        logger.info(f"[pipeline] 流水线完成，进入发布 run_id={run_id}（总耗时 {total_ms}ms）")
        return _build_result("success", run_id, source_id, qa_count, clean_result,
                             entities, conflicts, quality_total, graph_result, summary)
    except Exception as e:
        logger.error("[pipeline] 流水线失败 run_id={} source_id={} : {}", run_id, source_id, e, exc_info=True)
        _record_clean_task(run_id, "pipeline", status="failed", error=str(e)[:2000])
        pending = _count_pending_confirms(source_id)
        total_ms = int((time.monotonic() - t0) * 1000)
        summary = _build_summary(qa_count, pending, quality_total, entities, conflicts, durations, total_ms)
        try:
            set_run_status(run_id, FAILED, force=True, error=str(e)[:2000],
                           result_summary=summary, finished_at=datetime.utcnow())
        except Exception as se:
            logger.warning(f"[pipeline] 置 failed 失败 run_id={run_id}: {se}")
        return {"status": "error", "run_id": run_id, "source_id": source_id,
                "error": str(e), "result_summary": summary}


# ==================== 流水线编排任务 ====================

@celery_app.task(name="pipeline.run")
def run_pipeline_task(source_id: str, source_type: str = "document", config: dict | None = None,
                      run_id: str | None = None):
    """知识加工流水线（按链路模板执行，见 PIPELINE_TEMPLATES；旧批次沿用 legacy 6 步）

    Args:
        source_id: 知识条目 ID（KnowledgeItem.id）
        source_type: 来源类型（document / qa_generate / qa_import）
        config: 流水线配置（rules_source / rules / semantic_dedup / conflict_check / validate_rules / qa_pairs）
        run_id: 可选，外部预建的 PipelineRun.run_id（P1-13 治理中台在 API 层预建以便
                立即返回 run_id）；为空时内部新建（向后兼容 Task 8 行为）
    """
    config = config or {}
    run_id = run_id or create_pipeline_run(source_id, source_type, config)
    logger.info(f"[pipeline] 开始流水线 run_id={run_id} source_id={source_id}")
    update_pipeline_run(run_id, status=RUNNING, current_step="parse")
    return _run_pipeline_core(run_id, source_id, config, completed=set(), prior={},
                              source_type=source_type)


@celery_app.task(name="pipeline.resume")
def resume_pipeline_task(run_id: str, actor_id: str | None = None):
    """Celery 任务：从失败步骤续跑流水线（pipeline.resume）"""
    return resume_pipeline_run(run_id, actor_id=actor_id)


def resume_pipeline_run(run_id: str, actor_id: str | None = None) -> dict:
    """断点续跑（模块级函数，供 API 层直接调用）

    语义：
    - 依据该 run_id 下 CleanTask.status=success 的 task_type 判定已完成步骤，跳过已成功步骤
    - 从失败步骤继续，保持同一 run_id，步骤轨迹连续（不删除旧记录）
    - failed 非终态：failed/pending/running → running 后续跑；
      success 直接返回；awaiting_review/publishing 不支持步骤续跑

    Args:
        run_id: PipelineRun.run_id
        actor_id: 操作人（预留，用于审计扩展）

    Returns:
        run_pipeline_task 同构结果 dict（含 status / run_id / result_summary 等）
    """
    with sync_session_scope() as db:
        run = db.query(PipelineRun).filter(PipelineRun.run_id == run_id).first()
        if run is None:
            return {"status": "error", "run_id": run_id, "error": f"PipelineRun 不存在: {run_id}"}
        source_id = str(run.source_id)
        source_type = run.source_type
        current = run.status
        prior = dict(run.result_summary or {})

    if current == SUCCESS:
        return {"status": "success", "run_id": run_id, "source_id": source_id,
                "resumed": False, "message": "批次已完成，无需续跑"}
    if current in (AWAITING_REVIEW, PUBLISHING):
        return {"status": current, "run_id": run_id, "source_id": source_id,
                "resumed": False, "message": "批次处于待确认/发布阶段，不支持步骤续跑"}

    completed = _load_completed_steps(run_id)
    # failed/pending/running → running（failed 非终态，续跑恢复）
    try:
        set_run_status(run_id, RUNNING, force=True, error=None, current_step=None)
    except Exception as e:
        logger.warning(f"[pipeline] 续跑前置状态更新失败 run_id={run_id}: {e}")
    logger.info(f"[pipeline] 续跑 run_id={run_id} source_id={source_id} "
                f"已完成步骤={sorted(completed)} actor={actor_id}")
    return _run_pipeline_core(run_id, source_id, {}, completed=completed, prior=prior,
                              source_type=source_type)


__all__ = [
    "PIPELINE_STEPS",
    "PIPELINE_TEMPLATES",
    "PIPELINE_TEMPLATE_META",
    "PIPELINE_NODE_META",
    "create_pipeline_run",
    "resolve_pipeline_template",
    "update_pipeline_run",
    "set_run_status",
    "mark_run_published",
    "run_step_with_retry",
    "run_pipeline_task",
    "resume_pipeline_run",
    "resume_pipeline_task",
]
