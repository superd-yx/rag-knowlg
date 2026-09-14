"""
数据治理中台内部服务（P1-13 / 方案 4.13，方案 A 表）

包装 Task 8 知识加工流水线模块（app.rag.pipeline.*），提供可调用函数：
    parse / parse_cad / clean / extract_entities / generate_qa /
    validate / build_graph / run_pipeline / publish / run_and_publish

publish(asset) 按 4.13.6 顺序执行：
    先版本 → 再向量/图谱 → 后审批
    1. 版本：KnowledgeVersion 快照 + version +1（上传覆盖流程已快照的版本不重复 +1）
    2. 内容落库：DocumentChunk + item.content + content_hash（与 P0 parse→embed 链路一致）
    3. 效期/密级写入（knowledge.updateItem 语义）
    4. 向量：embedding_task.embed_chunks_task（异步）
    5. 图谱：graph_client.upsert（title+tags 实体，幂等 MERGE）
    6. 审批：高密级（confidential/secret）或低质量 → approval 自动提交审批
    7. 血缘：LineageRecord + 审计 AuditLog

run_pipeline 复用 pipeline_tasks.run_pipeline_task（兼容外部预建 run_id）。
"""
import asyncio
import hashlib
import json
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from app.core.logging import logger
from app.rag.pipeline.types import ParsedDoc
from app.workers.db import sync_session_scope


def _to_uuid(value) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def _normalize_utc_naive(v):
    """ISO/datetime → UTC naive（与库内 datetime.utcnow() 风格一致）"""
    if v is None or isinstance(v, str) and not v.strip():
        return None
    if isinstance(v, str):
        s = v.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            v = datetime.fromisoformat(s)
        except ValueError:
            raise ValueError(f"无效的时间格式: {v}")
    if getattr(v, "tzinfo", None) is not None:
        v = v.astimezone(timezone.utc).replace(tzinfo=None)
    return v


def governance_enabled() -> bool:
    """上传/建库入口是否走治理中台链路（GOVERNANCE_ENABLE 开关，默认开）"""
    from app.core.config import settings
    return bool(settings.GOVERNANCE_ENABLE)


# ==================== 可调用函数（方案 A 表） ====================

def parse(source_id, source_type: str = "document") -> ParsedDoc:
    """解析：复用流水线 parse 步骤（内容只读，不重写 document_chunks）"""
    from app.workers.pipeline_tasks import _step_parse
    return _step_parse(str(source_id))


def parse_cad(file_path: str) -> ParsedDoc:
    """CAD 图纸解析（占位实现）：P1-13 预留 CAD/DWG 解析接口

    TODO(P1-13): 接入 CAD 解析引擎（ezdxf/ODA/达梦空间等），
    当前返回占位 ParsedDoc（source_type=cad），不阻塞治理中台上线。
    """
    logger.warning("[governance] parse_cad 为占位实现，未接入 CAD 解析引擎")
    return ParsedDoc(
        source_id=file_path or "",
        title=file_path.rsplit("/", 1)[-1] if file_path else "CAD占位",
        content="",
        source_type="cad",
        meta={"placeholder": True, "file_path": file_path or ""},
    )


def clean(doc: ParsedDoc, config: dict | None = None):
    """清洗：复用 pipeline.cleaner（config 可传 rules / semantic_dedup）"""
    from app.rag.pipeline.cleaner import PipelineCleaner, load_rules
    cfg = config or {}
    rules = cfg.get("rules") or load_rules(cfg.get("rules_source", "db"))
    if cfg.get("semantic_dedup"):
        from app.rag.embedding import embedding_manager
        return asyncio.run(PipelineCleaner(embed_fn=embedding_manager.embed_texts, rules=rules).aclean(doc, rules))
    return PipelineCleaner(rules=rules).clean(doc, rules)


def extract_entities(doc: ParsedDoc):
    """结构化抽取：复用 pipeline.extractor（表格/键值对/实体/关系）"""
    from app.rag.pipeline.extractor import extract_entities as _ext
    return _ext(doc)


def generate_qa(doc: ParsedDoc, metadata: dict | None = None) -> list[dict]:
    """QA 生成（不入库，返回 QA 行）：复用 pipeline.qa_gen"""
    from app.rag.pipeline.qa_gen import generate_qa as _gen
    return _gen(doc.chunks or [doc.content], metadata or {"title": doc.title})


def validate(items: list, rules: dict | None = None):
    """质量校验：复用 pipeline.validate"""
    from app.rag.pipeline.validate import validate as _validate
    return _validate(items, rules)


def build_graph(source_id, title: str, entities, kb_id: str = "") -> dict:
    """半自动建图：高置信直写 + 低置信入确认队列（复用 pipeline.graph_builder）"""
    from app.rag.pipeline.graph_builder import build_graph_semi_auto
    return asyncio.run(build_graph_semi_auto(str(source_id), title, entities, kb_id))


# ==================== 治理规则（DB 加载） ====================

def load_rules_from_db(db=None, tenant_id=None) -> dict:
    """从 governance_rules 加载启用的清洗/去重/术语规则，与内置默认深合并"""
    from app.rag.pipeline.cleaner import DEFAULT_RULES, _deep_merge
    rules = deepcopy(DEFAULT_RULES)
    rows = _query_rules(db, ("clean", "dedup", "term"), tenant_id)
    for r in rows:
        try:
            _deep_merge(rules, r.config_json or {})
        except Exception:
            continue
    if rows:
        logger.info(f"[governance] 从治理规则表加载 {len(rows)} 条清洗规则")
    return rules


def load_validate_rules_from_db(db=None, tenant_id=None) -> dict:
    """从 governance_rules 加载启用的校验规则"""
    from app.rag.pipeline.validate import DEFAULT_VALIDATE_RULES
    rules = deepcopy(DEFAULT_VALIDATE_RULES)
    rows = _query_rules(db, ("validate",), tenant_id)
    for r in rows:
        try:
            rules.update(r.config_json or {})
        except Exception:
            continue
    return rules


def _query_rules(db, rule_types: tuple, tenant_id=None):
    from app.models.governance import GovernanceRule

    def _run(session):
        q = session.query(GovernanceRule).filter(
            GovernanceRule.enabled.is_(True),
            GovernanceRule.rule_type.in_(rule_types),
        )
        if tenant_id is not None:
            q = q.filter((GovernanceRule.tenant_id.is_(None)) | (GovernanceRule.tenant_id == _to_uuid(tenant_id)))
        return q.order_by(GovernanceRule.version.desc()).all()

    if db is not None:
        return _run(db)
    with sync_session_scope() as s:
        return _run(s)


# ==================== 流水线运行 ====================

def run_pipeline(source_id, source_type: str = "document", config: dict | None = None,
                 run_id: str | None = None) -> dict:
    """运行知识加工流水线（同步执行，返回 run_pipeline_task 结果）

    config 为空时自动注入 DB 治理规则（rules_source=db + validate_rules）。
    """
    cfg = dict(config or {})
    if "rules" not in cfg and "rules_source" not in cfg:
        cfg["rules_source"] = "db"
    if "validate_rules" not in cfg:
        try:
            cfg["validate_rules"] = load_validate_rules_from_db()
        except Exception:
            pass
    from app.workers.pipeline_tasks import run_pipeline_task
    return run_pipeline_task(str(source_id), source_type, cfg, run_id)


# ==================== publish（4.13.6：先版本 → 再向量/图谱 → 后审批） ====================

def _extract_item_content(item) -> tuple[str, list[str]]:
    """解析条目内容：文件存在时解析文件；否则取已录入 content"""
    text: str = ""
    chunks: list[str] = []
    if item.file_path:
        try:
            from app.workers.pipeline_tasks import _parse_file
            ext = (item.file_type or "").lower()
            text = _parse_file(item.file_path, ext)
        except Exception as e:
            logger.warning("[governance.publish] 文件解析失败 : {}", e)
    if not text and item.content:
        text = item.content
    return text, chunks


def _chunk_text(item, text: str, db) -> list[str]:
    """按知识库切片策略切片（与 P0 parse 链路 chunk_document 一致）"""
    if not text:
        return []
    try:
        from app.api.v1.knowledge import chunk_document
        from app.models.knowledge import KnowledgeBase
        kb = db.get(KnowledgeBase, item.kb_id) if item.kb_id else None
        strategy = kb.chunk_strategy if kb and kb.chunk_strategy else "default"
        return chunk_document(text, strategy=strategy)
    except Exception as e:
        logger.warning("[governance.publish] 切片失败，整篇作为单切片 : {}", e)
        return [text]


def publish(asset_id, run_id: str | None = None, classification: str | None = None,
            effective_at=None, expire_at=None, quality: float | None = None,
            actor_id=None, source_id=None, source_type: str = "document",
            dispatch: bool = True) -> dict:
    """发布资产（4.13.6）：先版本 → 再向量/图谱 → 后审批；每次 run 落血缘 + 审计

    Args:
        asset_id: KnowledgeItem.id
        run_id: 关联的 PipelineRun.run_id（可为空，此时自动生成 pub- 前缀）
        classification / effective_at / expire_at: 密级/效期写入（updateItem 语义）
        quality: 流水线质量分（validate 输出），低质量自动进入审批复核
        actor_id: 操作人
        source_id / source_type: 血缘来源（文件/连接器同步）
        dispatch: 是否派发向量/图谱异步任务（测试可置 False 避免外部依赖）
    """
    from app.models.knowledge import (
        DocumentChunk,
        KnowledgeItem,
        KnowledgeVersion,
    )

    asset_uuid = _to_uuid(asset_id)
    if asset_uuid is None:
        raise ValueError(f"无效的 asset_id: {asset_id}")
    steps: dict[str, Any] = {}
    final_meta: dict[str, Any] = {}
    actor_uuid = _to_uuid(actor_id)

    with sync_session_scope() as db:
        item = db.get(KnowledgeItem, asset_uuid)
        if item is None:
            raise ValueError(f"KnowledgeItem 不存在: {asset_id}")

        # 操作人存在性校验（knowledge_versions.changed_by FK 约束；不存在的操作人置 None）
        from app.models.user import User
        changed_by = db.get(User, actor_uuid) if actor_uuid is not None else None

        # ---- 1. 版本（先版本）：上传覆盖流程已在落盘前快照，此处补版本避免双 +1 ----
        snap = db.query(KnowledgeVersion).filter(
            KnowledgeVersion.item_id == item.id,
            KnowledgeVersion.version >= item.version - 1,
        ).first()
        if snap is None:
            db.add(KnowledgeVersion(
                item_id=item.id,
                version=item.version,
                title=item.title,
                content=item.content,
                tags=list(item.tags) if item.tags else [],
                changed_by=changed_by.id if changed_by else None,
                change_reason="数据治理中台发布：自动版本化",
            ))
            item.version += 1
        steps["version"] = {"version": item.version}

        # ---- 2. 内容落库：解析 → 切片 → content_hash（与 P0 parse→embed 一致） ----
        text, _ = _extract_item_content(item)
        chunks = _chunk_text(item, text, db) if text else []
        if chunks:
            db.query(DocumentChunk).filter(DocumentChunk.knowledge_id == item.id).delete()
            for idx, ct in enumerate(chunks):
                db.add(DocumentChunk(
                    knowledge_id=item.id, chunk_index=idx, content=ct,
                    token_count=len(ct),
                    chunk_meta={"source": "governance_publish"},
                ))
        if text:
            item.content = text
        content_hash_v = None
        if chunks:
            content_hash_v = hashlib.sha256("\n".join(chunks).encode("utf-8")).hexdigest()
            item.content_hash = content_hash_v
            item.vector_hash = None  # 内容变化，需重新向量化
        steps["content"] = {"chunk_count": len(chunks), "content_hash": content_hash_v}

        # ---- 3. 效期/密级写入 ----
        if classification is not None:
            item.classification = classification
        if effective_at is not None:
            item.effective_at = _normalize_utc_naive(effective_at)
        if expire_at is not None:
            item.expire_at = _normalize_utc_naive(expire_at)

        # 状态推进：pending → parsed（供 embed 链路线索）
        if item.status == "pending":
            try:
                from app.core.item_status_machine import transition_status
                item.status = transition_status(item.status, "parsed")
            except Exception as e:
                logger.warning("[governance.publish] 状态推进跳过 : {}", e)

        final_meta = {
            "asset_id": str(item.id),
            "version": item.version,
            "title": item.title,
            "tags": list(item.tags) if item.tags else [],
            "classification": item.classification or "internal",
            "content_hash": content_hash_v,
        }

    # ---- 4. 向量（异步） ----
    steps["embed"] = {"dispatched": False}
    if dispatch:
        try:
            from app.workers.embedding_task import embed_chunks_task
            embed_chunks_task.delay(str(asset_uuid))
            steps["embed"] = {"dispatched": True}
        except Exception as e:
            logger.warning("[governance.publish] 触发向量化失败（不阻塞发布） : {}", e)
            steps["embed"]["error"] = str(e)

    # ---- 5. 图谱（异步，幂等 MERGE） ----
    steps["graph"] = {"dispatched": False}
    if dispatch:
        try:
            from app.workers.graph_builder import trigger_graph_build
            trigger_graph_build(str(asset_uuid), final_meta["title"], final_meta["tags"])
            steps["graph"] = {"dispatched": True}
        except Exception as e:
            logger.warning("[governance.publish] 触发图谱写入失败（不阻塞发布） : {}", e)
            steps["graph"]["error"] = str(e)

    # ---- 6. 审批（后审批：高密级/低质量自动提交） ----
    approval = _ensure_approval(asset_uuid, final_meta["classification"], quality, actor_id)
    steps["approval"] = approval

    # ---- 7. 血缘 + 审计 ----
    record_lineage(
        run_id=run_id or f"pub-{uuid.uuid4().hex[:16]}",
        asset_id=asset_uuid,
        version=final_meta["version"],
        paragraph_hash=final_meta["content_hash"],
        quality_score=quality,
        source_id=_to_uuid(source_id) if source_id else asset_uuid,
        source_type=source_type,
    )
    _record_audit(
        asset_id=asset_uuid,
        action="governance.publish",
        actor_id=actor_id,
        detail={
            "run_id": run_id,
            "version": final_meta["version"],
            "classification": final_meta["classification"],
            "quality_score": quality,
            "steps": {k: v for k, v in steps.items() if k != "approval"},
        },
    )

    logger.info(f"[governance.publish] 发布完成 asset_id={asset_id} version={final_meta['version']} steps={steps}")
    return {
        "status": "success",
        "asset_id": str(asset_uuid),
        "version": final_meta["version"],
        "classification": final_meta["classification"],
        "steps": steps,
    }


def run_and_publish(source_id, source_type: str = "document", config: dict | None = None,
                    classification: str | None = None, effective_at=None, expire_at=None,
                    actor_id=None, run_id: str | None = None) -> dict:
    """治理中台全链路：run_pipeline → publish（连接器同步/手动触发使用）"""
    result = run_pipeline(source_id, source_type, config, run_id)
    if result.get("status") != "success":
        return result
    try:
        pub = publish(
            source_id, run_id=result.get("run_id"), classification=classification,
            effective_at=effective_at, expire_at=expire_at,
            quality=result.get("quality_score"), actor_id=actor_id,
            source_id=source_id, source_type=source_type,
        )
        result["publish"] = pub
        # 发布动作完成 → 批次 publishing → success（可恢复化的收尾）
        if pub.get("status") == "success" and result.get("run_id"):
            from app.workers.pipeline_tasks import mark_run_published
            mark_run_published(result.get("run_id"))
    except Exception as e:
        logger.error("[governance] publish 失败 source_id={} : {}", source_id, e)
        result["publish"] = {"status": "error", "error": str(e)}
    return result


# ==================== 血缘 / 审计 / 审批 ====================

def record_lineage(run_id: str, asset_id, version: int, paragraph_hash: str | None = None,
                   quality_score: float | None = None, source_id=None,
                   source_type: str = "document") -> None:
    """写入血缘记录（失败仅告警，不阻塞主流程）"""
    try:
        from app.models.governance import LineageRecord
        with sync_session_scope() as db:
            db.add(LineageRecord(
                run_id=run_id,
                source_id=_to_uuid(source_id),
                source_type=source_type,
                asset_id=_to_uuid(asset_id),
                version=version,
                paragraph_hash=paragraph_hash,
                quality_score=quality_score,
            ))
    except Exception as e:
        logger.warning("[governance] 记录血缘失败 : {}", e)


def _record_audit(asset_id, action: str, detail: dict | None = None, actor_id=None) -> None:
    """审计落库（worker 侧内部操作；API 侧由 AuditMiddleware 兜底）"""
    try:
        from app.models.analytics import AuditLog
        with sync_session_scope() as db:
            db.add(AuditLog(
                user_id=_to_uuid(actor_id),
                action=action,
                resource_type="knowledge_item",
                resource_id=_to_uuid(asset_id),
                detail=detail or {},
            ))
    except Exception as e:
        logger.warning("[governance] 审计落库失败 : {}", e)


def _ensure_approval(asset_id, classification: str, quality: float | None, actor_id) -> dict:
    """高密级（confidential/secret）或低质量（< GOVERNANCE_LOW_QUALITY_THRESHOLD）→ 自动提交审批"""
    from app.core.config import settings
    from app.models.approval import ApprovalRequest, ApprovalWorkflow

    low_quality = quality is not None and quality < settings.GOVERNANCE_LOW_QUALITY_THRESHOLD
    high_class = classification in ("confidential", "secret")
    if not high_class and not low_quality:
        return {"submitted": False, "reason": "无需审批"}
    try:
        with sync_session_scope() as db:
            req = db.query(ApprovalRequest).filter(
                ApprovalRequest.knowledge_id == _to_uuid(asset_id),
                ApprovalRequest.status == "pending",
            ).order_by(ApprovalRequest.created_at.desc()).first()
            if req is None:
                if actor_id is None:
                    return {"submitted": False, "reason": "无操作人，跳过自动建审批"}
                from app.models.user import User
                actor = db.get(User, _to_uuid(actor_id))
                if actor is None:
                    return {"submitted": False, "reason": "操作人不存在，跳过自动建审批"}
                workflow = (
                    db.query(ApprovalWorkflow)
                    .filter(ApprovalWorkflow.status == "active")
                    .first()
                ) or db.query(ApprovalWorkflow).first()
                if workflow is None:
                    return {"submitted": False, "reason": "无审批流配置"}
                req = ApprovalRequest(
                    workflow_id=workflow.id,
                    knowledge_id=_to_uuid(asset_id),
                    submitter_id=actor.id,
                    status="pending",
                    current_step=1,
                    request_type="knowledge_item",
                    auto_check_result={"passed": True, "issues": []},
                )
                db.add(req)
            acr = dict(req.auto_check_result or {})
            if high_class:
                acr["requires_security_review"] = True
                acr["classification"] = classification
            if low_quality:
                acr["requires_quality_review"] = True
                acr["quality_score"] = quality
            req.auto_check_result = acr
            req.current_step = max(req.current_step or 0, 1)
            return {
                "submitted": True,
                "request_id": str(req.id),
                "high_classification": high_class,
                "low_quality": low_quality,
            }
    except Exception as e:
        logger.warning("[governance] 自动提交审批失败（不阻塞发布） : {}", e)
        return {"submitted": False, "error": str(e)}


# ==================== API 派发（异步入口） ====================

async def dispatch_pipeline_publish(db, source_id, source_type: str = "document",
                                    config: dict | None = None, classification: str | None = None,
                                    effective_at=None, expire_at=None, actor_id=None) -> str:
    """创建 PipelineRun 并触发 pipeline.publish 任务，返回 run_id

    供 knowledge.py 上传/建库入口（GOVERNANCE_ENABLE=true）使用。
    """
    from app.models.pipeline import PipelineRun
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    db.add(PipelineRun(
        run_id=run_id,
        source_id=_to_uuid(source_id),
        source_type=source_type,
        status="pending",
        total_steps=7,  # 6 流水线步骤 + publish
    ))
    await db.flush()
    # 先提交再入队：Celery worker 是独立连接，若在调用方事务提交前消费该任务，
    # 会出现「KnowledgeItem 不存在 / PipelineRun 不存在」→ 流水线失败且 run 永远停在
    # pending、条目 content 永远为空（表现为审批预览无正文）。此处提交使 worker 可见。
    try:
        await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance] 提交 PipelineRun 失败 run_id={} : {}", run_id, e)
    try:
        from app.workers.governance_tasks import pipeline_publish_task
        pipeline_publish_task.delay(
            str(source_id),
            source_type=source_type,
            config=config or {},
            run_id=run_id,
            classification=classification,
            effective_at=effective_at.isoformat() if effective_at else None,
            expire_at=expire_at.isoformat() if expire_at else None,
            actor_id=str(actor_id) if actor_id else None,
        )
    except Exception as e:
        logger.warning("[governance] 触发 pipeline.publish 失败 run_id={} : {}", run_id, e)
    return run_id
