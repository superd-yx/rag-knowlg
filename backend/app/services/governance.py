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


def _approval_required(classification: str, quality: float | None) -> bool:
    """是否需走审批（高密级 confidential/secret 或低质量）——与 _ensure_approval 判定一致

    治理整改：需审批的条目「审批通过后才向量化/发布」，故 publish 在审批未通过时
    延迟派发向量化（由审批通过分支通过 embed_chunks_task 触发）。
    """
    from app.core.config import settings
    if classification in ("confidential", "secret"):
        return True
    return quality is not None and quality < settings.GOVERNANCE_LOW_QUALITY_THRESHOLD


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
            # 复用回滚路径（document_parser）的元数据推导：source_type / section_path /
            # table_headers 等，保证治理链路与 P0 parse→embed 链路产出的切片元数据一致
            from app.api.v1.knowledge import extract_chunk_meta
            db.query(DocumentChunk).filter(DocumentChunk.knowledge_id == item.id).delete()
            for idx, ct in enumerate(chunks):
                chunk_meta = extract_chunk_meta(ct, idx, text)
                # 保留治理发布来源标记（额外键，供消费方区分入库链路）
                chunk_meta["source"] = "governance_publish"
                db.add(DocumentChunk(
                    knowledge_id=item.id, chunk_index=idx, content=ct,
                    token_count=len(ct),
                    chunk_meta=chunk_meta,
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

        # 阶段推进：发布完成 → published（防御性，失败仅 warning 不阻断发布）
        try:
            from app.services.document_lifecycle import advance_lifecycle_to, STAGE_PUBLISHED
            advance_lifecycle_to(item, STAGE_PUBLISHED, actor_id=actor_uuid, db=db)
        except Exception as e:  # noqa: BLE001
            logger.warning("[governance.publish] 阶段置 published 失败（继续）: {}", e)

        final_meta = {
            "asset_id": str(item.id),
            "version": item.version,
            "title": item.title,
            "tags": list(item.tags) if item.tags else [],
            "classification": item.classification or "internal",
            "content_hash": content_hash_v,
        }

        # 权威质量快照：切片/内容落库后立即重算文档质量（防 validate 阶段 0 切片导致的
        # 「无切片/切片数过低」陈旧误报；失败仅告警，不阻断发布）
        try:
            from app.services.doc_quality import evaluate_document_quality_sync
            evaluate_document_quality_sync(str(asset_uuid), run_id=run_id, db=db)
        except Exception as e:  # noqa: BLE001
            logger.warning("[governance.publish] 发布后质量评估失败（不阻断发布） : {}", e)

    # 治理整改（审批后发布）：需审批的条目在审批通过前不派发向量化，
    # 由「审批通过」分支（approval._trigger_chunks_vectorization）触发 embed_chunks_task。
    needs_approval = _approval_required(final_meta["classification"], quality)

    # ---- 4. 向量（异步） ----
    steps["embed"] = {"dispatched": False}
    if dispatch and not needs_approval:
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
    approval = _ensure_approval(asset_uuid, final_meta["classification"], quality, actor_id,
                                needs_approval=needs_approval)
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


def _ensure_approval(asset_id, classification: str, quality: float | None, actor_id,
                     needs_approval: bool | None = None) -> dict:
    """高密级（confidential/secret）或低质量（< GOVERNANCE_LOW_QUALITY_THRESHOLD）→ 自动提交审批

    needs_approval 可显式传入（由 publish 已计算）；为空时据此再判一次（向后兼容）。
    """
    from app.core.config import settings
    from app.models.approval import ApprovalRequest, ApprovalWorkflow

    low_quality = quality is not None and quality < settings.GOVERNANCE_LOW_QUALITY_THRESHOLD
    high_class = classification in ("confidential", "secret")
    if needs_approval is None:
        needs_approval = bool(high_class or low_quality)
    if not needs_approval:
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

# .delay() 首次失败后退避重试的等待时长（秒）；测试可临时置 0 加速
DISPATCH_RETRY_DELAY = 1.0


async def _dispatch_publish_task_with_retry(
    source_id, source_type, config, run_id, classification, effective_at, expire_at, actor_id
) -> str | None:
    """触发 pipeline_publish_task.delay；首次失败退避重试一次。

    成功返回 None；重试仍失败返回错误消息（非空即投递失败）。
    """
    from app.workers.governance_tasks import pipeline_publish_task

    def _send():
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

    try:
        _send()
        return None
    except Exception as e:  # noqa: BLE001
        first_err = e
    # 首次失败：小退避后重发一次，仍失败才落错
    try:
        await asyncio.sleep(DISPATCH_RETRY_DELAY)
        _send()
        return None
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance] 触发 pipeline.publish 重试仍失败 run_id={} : {}", run_id, e)
        return str(first_err) or str(e)


def _mark_dispatch_failed(run_id: str, error: str) -> None:
    """投递彻底失败：把停滞的 PipelineRun 置 failed 并回填 error（跳过状态机校验）。"""
    try:
        from app.workers.pipeline_tasks import set_run_status
        set_run_status(run_id, "failed", force=True, error=str(error)[:2000], failed_at=datetime.utcnow())
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance] 置 run failed 失败 run_id={} : {}", run_id, e)


def _write_dispatch_error_meta(item, error: str) -> None:
    """给来源条目 extra_meta 写入投递失败标记 dispatch_error（JSON 结构）。"""
    meta = dict(item.extra_meta or {})
    meta["dispatch_error"] = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "error": str(error)[:500],
    }
    item.extra_meta = meta


async def dispatch_pipeline_publish(db, source_id, source_type: str = "document",
                                    config: dict | None = None, classification: str | None = None,
                                    effective_at=None, expire_at=None, actor_id=None) -> dict:
    """创建 PipelineRun 并触发 pipeline.publish 任务，返回 dict

    返回: {"run_id": str, "status": "pending"|"failed", "error": str|None}
    - 投递失败自动退避重试一次；仍失败 → run 置 failed + 来源条目 extra_meta['dispatch_error']
      标记 + 返回 dict 携带 error（不再静默吞掉，杜绝「解析中卡住」）。

    供 knowledge.py 上传/建库入口（GOVERNANCE_ENABLE=true）使用。
    """
    # 阶段推进：派发流水线 → 加工中（生命周期多跳推进，异常仅 warning）
    item = None
    try:
        from app.models.knowledge import KnowledgeItem
        from app.services.document_lifecycle import advance_lifecycle_to
        kid_uuid = _to_uuid(source_id)
        item = await db.get(KnowledgeItem, kid_uuid) if kid_uuid is not None else None
        if item is not None:
            advance_lifecycle_to(item, "processing", actor_id=actor_id, db=db)
            await db.flush()
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance] 派发阶段置 processing 失败（继续）: {}", e)

    from app.models.pipeline import PipelineRun
    from app.workers.pipeline_tasks import PIPELINE_TEMPLATES, resolve_pipeline_template
    template_key = resolve_pipeline_template(source_type)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    db.add(PipelineRun(
        run_id=run_id,
        source_id=_to_uuid(source_id),
        source_type=source_type,
        pipeline_template=template_key,
        status="pending",
        total_steps=len(PIPELINE_TEMPLATES[template_key]),  # 模板步骤（含 publish 派生节点）
    ))
    await db.flush()
    # 先提交再入队：Celery worker 是独立连接，若在调用方事务提交前消费该任务，
    # 会出现「KnowledgeItem 不存在 / PipelineRun 不存在」→ 流水线失败且 run 永远停在
    # pending、条目 content 永远为空（表现为审批预览无正文）。此处提交使 worker 可见。
    try:
        await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance] 提交 PipelineRun 失败 run_id={} : {}", run_id, e)

    error = await _dispatch_publish_task_with_retry(
        source_id, source_type, config, run_id, classification, effective_at, expire_at, actor_id
    )
    if error:
        # 投递彻底失败：run 置 failed + 错误回填 + 来源条目标记 + 返回携带 error
        _mark_dispatch_failed(run_id, error)
        if item is not None:
            try:
                _write_dispatch_error_meta(item, error)
                await db.merge(item)
                try:
                    await db.commit()
                except Exception:  # noqa: BLE001
                    pass
            except Exception as e:  # noqa: BLE001
                logger.warning("[governance] 回填 dispatch_error 标记失败 run_id={} : {}", run_id, e)
        return {"run_id": run_id, "status": "failed", "error": error}
    return {"run_id": run_id, "status": "pending", "error": None}


async def force_re_dispatch(item_id, current_user=None, db=None, via_api=False) -> dict:
    """对停滞（或需强制重派）的 KnowledgeItem 重新派发 pipeline.publish。

    优先惰性复用 knowledge.py 的 _dispatch_governance_or_legacy（reprocess 派发逻辑），
    避免循环依赖；无法复用或复用失败时回退为自包含重派（直接 .delay）。
    返回其 dict 结构（{"mode","run_id","task_id", 可带 "error"}）。
    """
    from sqlalchemy import select
    from app.models.knowledge import KnowledgeItem

    async def _run(db_session) -> dict:
        try:
            item_result = await db_session.execute(
                select(KnowledgeItem).where(KnowledgeItem.id == item_id)
            )
            item = item_result.scalar_one_or_none()
        except Exception:  # noqa: BLE001
            item = await db_session.get(KnowledgeItem, item_id)
        if item is None:
            return {"mode": "error", "run_id": None, "task_id": None, "error": "知识条目不存在"}
        if not item.file_path:
            return {"mode": "error", "run_id": None, "task_id": None, "error": "该条目无原文件路径，无法重新派发"}
        ext = item.file_type or (item.file_path.rsplit(".", 1)[-1].lower() if "." in item.file_path else "")
        actor_id = None
        if current_user and isinstance(current_user, dict):
            actor_id = str(current_user.get("user_id") or current_user.get("id") or "")
        try:
            from app.api.v1.knowledge import _dispatch_governance_or_legacy
            return await _dispatch_governance_or_legacy(
                db_session, item.id, item.file_path, ext,
                classification=getattr(item, "classification", None),
                actor_id=actor_id,
            )
        except Exception:  # noqa: BLE001
            return await _dispatch_publish_self_contained(
                db_session, item, ext, actor_id
            )

    if db is not None:
        return await _run(db)
    from app.workers.db import sync_session_scope
    with sync_session_scope() as s:
        return await _run(s)


async def _dispatch_publish_self_contained(db, item, ext: str, actor_id: str | None) -> dict:
    """回退自包含重派：复用 dispatch_pipeline_publish 的投递+重试+失败落错逻辑。"""
    try:
        return await dispatch_pipeline_publish(
            db, item.id, source_type="document",
            config={"rules_source": "db"},
            classification=getattr(item, "classification", None),
            actor_id=actor_id,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance] 自包含重派失败 item_id={} : {}", item.id, e)
        return {"mode": "error", "run_id": None, "task_id": None, "error": str(e)[:500]}
