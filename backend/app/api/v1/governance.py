"""
数据治理中台 REST API（P1-13 / 方案 4.13，方案 B 表）

REST 接口（prefix /api/v1/governance）：
- POST   /pipelines                       创建治理管线任务（调 run_pipeline_task）
- GET    /pipelines/{run_id}              管线状态/进度
- PUT    /rules                           清洗/校验规则配置（可版本化）
- GET    /rules                           规则列表
- GET    /jobs/{run_id}/low-confidence    低置信度项（QAPair pending_review + graph_confirm）
- POST   /jobs/{run_id}/confirm           批量确认 → 触发向量化/图谱写入
- POST   /connectors                      连接器注册（postgres|mysql|http_api）
- PUT    /connectors/{id}/schedule        cron/轮询调度策略
- POST   /connectors/{id}/sync            手动触发同步（建 PipelineRun 跑离线入库）
- GET    /connectors/{id}/syncs           同步历史/状态/健康度
- GET    /connectors                      连接器列表
- GET    /lineage?asset_id=               血缘（文件/同步记录→版本→段落→质量分）
- GET    /quality                         质量分看板聚合

图谱探查（graph_router，prefix /api/v1/knowledge/graph，供前端图谱探查页）：
- GET    /graph/explore?entity=           邻域/一跳
- GET    /graph/paths?from=&to=           多跳路径

鉴权：admin/治理角色（super_admin/admin/tenant_admin）+ 租户隔离。
"""
import asyncio
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.logging import logger
from app.core.security import get_current_user
from app.models.governance import (
    ConnectorSync,
    DataSourceConnector,
    GovernanceRule,
    LineageRecord,
)
from app.models.knowledge import KnowledgeItem, QAPair
from app.models.pipeline import PipelineRun
from app.rag.retriever import HybridRetriever

router = APIRouter()
graph_router = APIRouter()

_GOVERNANCE_ROLES = {"super_admin", "admin", "tenant_admin"}
_RULE_TYPES = {"clean", "dedup", "term", "validate"}


def _to_uuid(value) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def _require_governance_role(current_user: dict) -> None:
    """治理角色校验（admin / 治理角色）"""
    role = current_user.get("role")
    if role not in _GOVERNANCE_ROLES:
        raise HTTPException(status_code=403, detail="需要管理员或治理角色权限")


def _tenant_scope(current_user: dict) -> uuid.UUID | None:
    """当前生效的租户 UUID：显式切换 > super_admin(None=全量) > 自身租户"""
    switched = current_user.get("switched_tenant_id")
    if switched:
        return uuid.UUID(switched)
    if current_user.get("role") == "super_admin":
        return None
    t = current_user.get("tenant_id")
    return uuid.UUID(t) if t else None


def _scope_filter(tenant_id_col, scope: uuid.UUID | None):
    """租户隔离过滤：super_admin(scope=None) 全量；其他角色 = 全局(None) + 本租户"""
    if scope is None:
        return None
    return or_(tenant_id_col.is_(None), tenant_id_col == scope)


# ==================== 派发辅助（供测试 monkeypatch，保持端点可测） ====================

def _enqueue_run_pipeline(source_id: str, source_type: str, config: dict, run_id: str) -> None:
    from app.workers.pipeline_tasks import run_pipeline_task
    run_pipeline_task.delay(source_id, source_type, config, run_id)


def _enqueue_qa_embed(knowledge_id, qa_ids: list[str]) -> None:
    from app.workers.embedding_task import embed_qa_pairs_task
    embed_qa_pairs_task.delay(str(knowledge_id), qa_ids)


def _enqueue_connector_sync(sync_id: str) -> None:
    from app.workers.governance_tasks import connector_sync_task
    connector_sync_task.delay(sync_id)


# ==================== 请求模型 ====================

class PipelineCreateRequest(BaseModel):
    source_id: str = Field(..., description="知识条目 ID（KnowledgeItem.id）")
    source_type: str = Field("document", description="来源类型")
    config: dict = Field(default_factory=dict, description="流水线配置（rules_source/rules/semantic_dedup/conflict_check/validate_rules）")


class RuleUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    rule_type: str = Field(..., pattern="^(clean|dedup|term|validate)$")
    config: dict = Field(default_factory=dict)
    enabled: bool = True


class ConfirmRequest(BaseModel):
    qa_ids: list[str] = Field(..., description="QAPair.id 列表")
    action: str = Field("approve", pattern="^(approve|reject)$", description="批量确认动作")
    write_graph: bool = Field(True, description="确认通过后是否写入知识图谱")


class ConnectorCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    connector_type: str = Field(..., pattern="^(postgres|mysql|http_api)$")
    config: dict = Field(default_factory=dict, description="连接器配置（含 target_kb_id）")
    owner_id: str | None = None


class ConnectorScheduleRequest(BaseModel):
    cron: str | None = Field(None, description="5 字段 cron，如 */5 * * * *")
    polling_seconds: int | None = Field(None, ge=60, description="轮询间隔秒数")
    enabled: bool | None = None


# ==================== 管线任务 ====================

@router.post("/pipelines", response_model=dict)
async def create_pipeline(
    data: PipelineCreateRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建治理管线任务：预建 PipelineRun → 派发 run_pipeline_task，立即返回 run_id"""
    _require_governance_role(current_user)
    source_uuid = _to_uuid(data.source_id)
    if source_uuid is None:
        raise HTTPException(status_code=400, detail="无效的 source_id")
    # S-5: 校验知识条目租户归属
    item = (await db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == source_uuid)
    )).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    from app.models.knowledge import KnowledgeBase
    kb = (await db.execute(
        select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id)
    )).scalar_one_or_none()
    if kb is not None:
        scope = _tenant_scope(current_user)
        if scope is not None and kb.tenant_id != scope:
            raise HTTPException(status_code=404, detail="知识条目不存在")

    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    db.add(PipelineRun(
        run_id=run_id,
        source_id=source_uuid,
        source_type=data.source_type,
        status="pending",
        total_steps=6,
    ))
    await db.flush()
    try:
        _enqueue_run_pipeline(str(source_uuid), data.source_type, data.config or {}, run_id)
    except Exception as e:
        logger.warning("[governance] 派发管线任务失败 run_id={} : {}", run_id, e)
        raise HTTPException(status_code=502, detail=f"派发管线任务失败: {e}")
    return {"success": True, "message": "治理管线任务已创建", "data": {"run_id": run_id, "status": "pending"}}


def _serialize_pipeline_run(run, source_title: str | None = None,
                            steps: list | None = None,
                            step_summary: dict | None = None,
                            published: bool = False) -> dict:
    """PipelineRun → API dict（列表/详情共用，保持字段稳定）"""
    return {
        "run_id": run.run_id,
        "source_id": str(run.source_id),
        "source_type": run.source_type,
        "source_title": source_title,
        "status": run.status,
        "current_step": run.current_step,
        "total_steps": run.total_steps,
        "error": run.error,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "steps": steps or [],
        "step_summary": step_summary or {"success": 0, "failed": 0, "skipped": 0, "pending": 0, "total_ms": 0},
        "published": published,
    }


def _run_step_summary(steps: list) -> dict:
    """CleanTask 步骤汇总：成功/失败/跳过/进行中 + 总耗时"""
    summary = {"success": 0, "failed": 0, "skipped": 0, "pending": 0, "total_ms": 0}
    for s in steps:
        st = s.get("status") or "pending"
        if st in summary:
            summary[st] += 1
        summary["total_ms"] += s.get("duration_ms") or 0
    return summary


async def _load_run_steps(db: AsyncSession, run_id: str) -> list[dict]:
    """读取 CleanTask 逐步骤明细（按创建时间升序）"""
    from app.models.governance import CleanTask
    rows = (await db.execute(
        select(CleanTask)
        .where(CleanTask.run_id == run_id)
        .order_by(CleanTask.created_at.asc())
    )).scalars().all()
    return [{
        "task_type": r.task_type,
        "status": r.status,
        "error": r.error,
        "duration_ms": r.duration_ms,
        "input_hash": r.input_hash,
        "output_hash": r.output_hash,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
    } for r in rows]


@router.get("/pipelines", response_model=dict)
async def list_pipelines(
    status: str | None = Query(None, description="按状态筛选: pending/running/success/failed"),
    source_id: uuid.UUID | None = Query(None, description="按源知识条目过滤"),
    keyword: str | None = Query(None, description="按标题/run_id 关键词过滤"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """PipelineRun 列表（治理三视图共用底层数据；含来源标题 + 步骤汇总 + 发布标记）"""
    _require_governance_role(current_user)
    from app.models.governance import LineageRecord
    from app.models.knowledge import KnowledgeBase, KnowledgeItem

    scope = _tenant_scope(current_user)
    base_q = (
        select(PipelineRun, KnowledgeItem.title)
        .join(KnowledgeItem, PipelineRun.source_id == KnowledgeItem.id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    count_q = (
        select(func.count())
        .select_from(PipelineRun)
        .join(KnowledgeItem, PipelineRun.source_id == KnowledgeItem.id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    if status:
        base_q = base_q.where(PipelineRun.status == status)
        count_q = count_q.where(PipelineRun.status == status)
    if source_id:
        base_q = base_q.where(PipelineRun.source_id == source_id)
        count_q = count_q.where(PipelineRun.source_id == source_id)
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        base_q = base_q.where(or_(KnowledgeItem.title.ilike(like), PipelineRun.run_id.ilike(like)))
        count_q = count_q.where(or_(KnowledgeItem.title.ilike(like), PipelineRun.run_id.ilike(like)))
    if scope is not None:
        base_q = base_q.where(KnowledgeBase.tenant_id == scope)
        count_q = count_q.where(KnowledgeBase.tenant_id == scope)

    total = (await db.execute(count_q)).scalar_one() or 0
    rows = (await db.execute(
        base_q.order_by(PipelineRun.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).all()

    # 批量取步骤汇总 + 发布标记（避免 N+1 独立查询）
    run_ids = [r.run_id for r, _ in rows]
    step_rows = []
    if run_ids:
        from app.models.governance import CleanTask
        step_rows = (await db.execute(
            select(CleanTask.run_id, CleanTask.status, CleanTask.duration_ms)
            .where(CleanTask.run_id.in_(run_ids))
        )).all()
    steps_by_run: dict[str, list] = {rid: [] for rid in run_ids}
    for rid, st, dur in step_rows:
        steps_by_run.setdefault(rid, []).append({"status": st, "duration_ms": dur})
    pub_run_ids = set()
    if run_ids:
        pub_run_ids = set((await db.execute(
            select(LineageRecord.run_id).where(LineageRecord.run_id.in_(run_ids))
        )).scalars().all())

    return {
        "success": True,
        "data": {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": [
                _serialize_pipeline_run(
                    run,
                    source_title=title,
                    step_summary=_run_step_summary(steps_by_run.get(run.run_id, [])),
                    published=run.run_id in pub_run_ids,
                )
                for run, title in rows
            ],
        },
    }


@router.get("/pipelines/{run_id}", response_model=dict)
async def get_pipeline(
    run_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询管线任务状态/进度（含 CleanTask 逐步骤明细 + 来源标题 + 发布标记）"""
    _require_governance_role(current_user)
    from app.models.governance import LineageRecord
    from app.models.knowledge import KnowledgeItem
    run = (await db.execute(
        select(PipelineRun).where(PipelineRun.run_id == run_id)
    )).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="管线任务不存在")
    item = (await db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == run.source_id)
    )).scalar_one_or_none()
    steps = await _load_run_steps(db, run_id)
    published = (await db.execute(
        select(LineageRecord.id).where(LineageRecord.run_id == run_id).limit(1)
    )).scalar_one_or_none() is not None
    return {
        "success": True,
        "data": _serialize_pipeline_run(
            run,
            source_title=item.title if item else None,
            steps=steps,
            step_summary=_run_step_summary(steps),
            published=published,
        ),
    }


# ==================== 治理规则 ====================

@router.put("/rules", response_model=dict)
async def upsert_rule(
    data: RuleUpsertRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """清洗/校验规则配置（可版本化）：同名+同类型+同租户规则配置变化时 version +1"""
    _require_governance_role(current_user)
    scope = _tenant_scope(current_user)
    existing = (await db.execute(
        select(GovernanceRule).where(
            GovernanceRule.name == data.name,
            GovernanceRule.rule_type == data.rule_type,
            GovernanceRule.tenant_id.is_(scope),
        ).order_by(GovernanceRule.version.desc()).limit(1)
    )).scalar_one_or_none()
    if existing is not None:
        # 配置未变化则仅刷新 enabled；变化则版本 +1
        if (existing.config_json or {}) != data.config:
            existing.version += 1
            existing.config_json = data.config
        existing.enabled = data.enabled
        existing.updated_at = datetime.utcnow()
        rule = existing
    else:
        rule = GovernanceRule(
            name=data.name,
            rule_type=data.rule_type,
            config_json=data.config,
            enabled=data.enabled,
            version=1,
            tenant_id=scope,
            created_by=_to_uuid(current_user.get("user_id")),
        )
        db.add(rule)
    await db.flush()
    return {
        "success": True,
        "message": "治理规则已保存",
        "data": {
            "id": str(rule.id),
            "name": rule.name,
            "rule_type": rule.rule_type,
            "version": rule.version,
            "enabled": rule.enabled,
            "tenant_id": str(rule.tenant_id) if rule.tenant_id else None,
        },
    }


@router.get("/rules", response_model=dict)
async def list_rules(
    rule_type: str | None = Query(None),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """规则列表（租户隔离：全局规则 + 本租户规则）"""
    _require_governance_role(current_user)
    scope = _tenant_scope(current_user)
    q = select(GovernanceRule)
    scope_f = _scope_filter(GovernanceRule.tenant_id, scope)
    if scope_f is not None:
        q = q.where(scope_f)
    if rule_type:
        q = q.where(GovernanceRule.rule_type == rule_type)
    rows = (await db.execute(q.order_by(GovernanceRule.rule_type, GovernanceRule.name))).scalars().all()
    return {
        "success": True,
        "data": [{
            "id": str(r.id),
            "name": r.name,
            "rule_type": r.rule_type,
            "config": r.config_json,
            "enabled": r.enabled,
            "version": r.version,
            "tenant_id": str(r.tenant_id) if r.tenant_id else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        } for r in rows],
    }


# ==================== 低置信度确认 ====================

@router.get("/jobs/{run_id}/low-confidence", response_model=dict)
async def list_low_confidence(
    run_id: str,
    qa_type: str | None = Query(None, description="过滤 qa_type（graph_confirm 等）"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """低置信度项列表：该 run 对应知识条目的 QAPair pending_review（含 graph_confirm）"""
    _require_governance_role(current_user)
    run = (await db.execute(
        select(PipelineRun).where(PipelineRun.run_id == run_id)
    )).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="管线任务不存在")
    q = select(QAPair).where(
        QAPair.knowledge_id == run.source_id,
        QAPair.status == "pending_review",
    )
    if qa_type:
        q = q.where(QAPair.qa_type == qa_type)
    pairs = (await db.execute(q.order_by(QAPair.qa_type, QAPair.created_at))).scalars().all()
    return {
        "success": True,
        "data": {
            "run_id": run_id,
            "knowledge_id": str(run.source_id),
            "total": len(pairs),
            "items": [{
                "qa_id": str(p.id),
                "question": p.question,
                "answer": p.answer,
                "qa_type": p.qa_type,
                "quality_score": p.quality_score,
            } for p in pairs],
        },
    }


@router.post("/jobs/{run_id}/confirm", response_model=dict)
async def confirm_jobs(
    run_id: str,
    data: ConfirmRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量确认低置信项：approve → 图谱写入 + QA 向量化；reject → 状态 rejected"""
    _require_governance_role(current_user)
    run = (await db.execute(
        select(PipelineRun).where(PipelineRun.run_id == run_id)
    )).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="管线任务不存在")

    ids = []
    for qid in data.qa_ids:
        u = _to_uuid(qid)
        if u:
            ids.append(u)
    if not ids:
        raise HTTPException(status_code=400, detail="qa_ids 无效")

    pairs = (await db.execute(
        select(QAPair).where(
            QAPair.id.in_(ids),
            QAPair.knowledge_id == run.source_id,
        )
    )).scalars().all()
    if not pairs:
        raise HTTPException(status_code=404, detail="未找到可确认的 QA 项")

    graph_written = 0
    confirmed_ids: list[str] = []
    for p in pairs:
        if data.action == "approve":
            p.status = "approved"
            confirmed_ids.append(str(p.id))
            if data.write_graph and p.qa_type == "graph_confirm":
                ok = await _write_graph_confirm(db, p, run.source_id)
                if ok:
                    graph_written += 1
        else:
            p.status = "rejected"
    await db.flush()

    # 确认通过 → 触发 QA 向量化（默认开；失败不阻塞）
    if data.action == "approve" and confirmed_ids:
        try:
            from app.core.config import settings
            if settings.GOVERNANCE_CONFIRM_TRIGGER_QA_EMBED:
                _enqueue_qa_embed(run.source_id, confirmed_ids)
        except Exception as e:
            logger.warning("[governance] 触发 QA 向量化失败 : {}", e)

    return {
        "success": True,
        "message": f"已{'确认' if data.action == 'approve' else '驳回'} {len(pairs)} 项",
        "data": {
            "run_id": run_id,
            "action": data.action,
            "processed": len(pairs),
            "graph_written": graph_written,
            "qa_ids": confirmed_ids if data.action == "approve" else [],
        },
    }


async def _write_graph_confirm(db: AsyncSession, pair: QAPair, knowledge_id) -> bool:
    """将确认通过的 graph_confirm QA 项写入 Neo4j（实体/关系）"""
    import re
    try:
        from app.rag.entity_extractor import entity_extractor
        from app.rag.graph_client import graph_client
        question = pair.question or ""
        answer = pair.answer or ""
        # 实体：图谱确认：实体『X』（类型 Y）是否入库？ / 待确认实体：X（类型：Y）。
        em = re.search(r"实体[『『\"']([^『』\"']+)[』』\"']|待确认实体：([^（(]+)", question + "\n" + answer)
        # 关系：待确认三元组：(sub, pred, obj)。
        rm = re.search(r"待确认三元组：\(([^,]+),\s*([^,]+),\s*([^)]+)\)", answer)
        if rm:
            triples = [{"subject": rm.group(1).strip(), "predicate": rm.group(2).strip(), "object": rm.group(3).strip()}]
            from app.models.knowledge import KnowledgeBase, KnowledgeItem
            item = (await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == knowledge_id))).scalar_one_or_none()
            kb_id = str(item.kb_id) if item else ""
            await entity_extractor.write_relations_to_neo4j(triples, kb_id=kb_id)
            return True
        if em:
            name = (em.group(1) or em.group(2) or "").strip()
            tm = re.search(r"类型[：:]\s*([^）)\"']+)", answer)
            ent_type = tm.group(1).strip() if tm else "entity"
            if name:
                from app.models.knowledge import KnowledgeItem
                item = (await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == knowledge_id))).scalar_one_or_none()
                title = item.title if item else name
                await graph_client.upsert_knowledge_item(
                    str(knowledge_id), title, [{"name": name, "type": ent_type}]
                )
                return True
        return False
    except Exception as e:
        logger.warning("[governance] 图谱确认写入失败 qa_id={} : {}", pair.id, e)
        return False


# ==================== 连接器 ====================

@router.post("/connectors", response_model=dict)
async def create_connector(
    data: ConnectorCreateRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """连接器注册（postgres|mysql|http_api）"""
    _require_governance_role(current_user)
    from app.governance.connectors import CONNECTOR_REGISTRY
    if data.connector_type not in CONNECTOR_REGISTRY:
        raise HTTPException(status_code=400, detail=f"不支持的连接器类型: {data.connector_type}")
    scope = _tenant_scope(current_user)
    connector = DataSourceConnector(
        name=data.name,
        connector_type=data.connector_type,
        config=data.config,
        schedule={},
        owner_id=_to_uuid(data.owner_id or current_user.get("user_id")),
        tenant_id=scope,
        enabled=True,
    )
    db.add(connector)
    await db.flush()
    return {
        "success": True,
        "message": "连接器注册成功",
        "data": {
            "id": str(connector.id),
            "name": connector.name,
            "connector_type": connector.connector_type,
            "tenant_id": str(connector.tenant_id) if connector.tenant_id else None,
        },
    }


async def _get_connector(db: AsyncSession, connector_id, current_user: dict) -> DataSourceConnector:
    connector = (await db.execute(
        select(DataSourceConnector).where(DataSourceConnector.id == _to_uuid(connector_id))
    )).scalar_one_or_none()
    if connector is None:
        raise HTTPException(status_code=404, detail="连接器不存在")
    scope = _tenant_scope(current_user)
    if scope is not None and connector.tenant_id != scope:
        raise HTTPException(status_code=404, detail="连接器不存在")
    return connector


@router.put("/connectors/{connector_id}/schedule", response_model=dict)
async def update_connector_schedule(
    connector_id: uuid.UUID,
    data: ConnectorScheduleRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """连接器调度策略（cron / 轮询）"""
    _require_governance_role(current_user)
    connector = await _get_connector(db, connector_id, current_user)
    schedule = dict(connector.schedule or {})
    if data.cron is not None:
        schedule["cron"] = data.cron
    if data.polling_seconds is not None:
        schedule["polling_seconds"] = data.polling_seconds
    if data.enabled is not None:
        connector.enabled = data.enabled
    connector.schedule = schedule
    await db.flush()
    return {
        "success": True,
        "message": "连接器调度策略已更新",
        "data": {"id": str(connector.id), "schedule": schedule, "enabled": connector.enabled},
    }


@router.post("/connectors/{connector_id}/sync", response_model=dict)
async def trigger_connector_sync(
    connector_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动触发同步：建 ConnectorSync（running）→ 派发 connector.sync 跑离线入库"""
    _require_governance_role(current_user)
    connector = await _get_connector(db, connector_id, current_user)
    if not connector.enabled:
        raise HTTPException(status_code=400, detail="连接器已禁用")
    if not (connector.config or {}).get("target_kb_id"):
        raise HTTPException(status_code=400, detail="连接器 config 缺少 target_kb_id")
    sync_rec = ConnectorSync(connector_id=connector.id, status="running")
    db.add(sync_rec)
    await db.flush()
    try:
        _enqueue_connector_sync(str(sync_rec.id))
    except Exception as e:
        logger.warning("[governance] 派发连接器同步失败 sync_id={} : {}", sync_rec.id, e)
        raise HTTPException(status_code=502, detail=f"派发同步失败: {e}")
    return {
        "success": True,
        "message": "连接器同步已触发",
        "data": {"sync_id": str(sync_rec.id), "connector_id": str(connector.id), "status": "running"},
    }


@router.get("/connectors/{connector_id}/syncs", response_model=dict)
async def list_connector_syncs(
    connector_id: uuid.UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """同步历史/状态/健康度（心跳）"""
    _require_governance_role(current_user)
    connector = await _get_connector(db, connector_id, current_user)
    q = select(ConnectorSync).where(ConnectorSync.connector_id == connector.id)
    total = (await db.execute(select(func.count()).select_from(ConnectorSync).where(
        ConnectorSync.connector_id == connector.id
    ))).scalar_one() or 0
    rows = (await db.execute(
        q.order_by(ConnectorSync.started_at.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    return {
        "success": True,
        "data": {
            "connector_id": str(connector.id),
            "name": connector.name,
            "total": total,
            "items": [{
                "sync_id": str(s.id),
                "run_id": s.run_id,
                "status": s.status,
                "error": s.error,
                "rows_synced": s.rows_synced,
                "asset_id": str(s.asset_id) if s.asset_id else None,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "finished_at": s.finished_at.isoformat() if s.finished_at else None,
                "heartbeat_at": s.heartbeat_at.isoformat() if s.heartbeat_at else None,
            } for s in rows],
        },
    }


@router.get("/connectors", response_model=dict)
async def list_connectors(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """连接器列表（租户隔离）"""
    _require_governance_role(current_user)
    scope = _tenant_scope(current_user)
    q = select(DataSourceConnector)
    scope_f = _scope_filter(DataSourceConnector.tenant_id, scope)
    if scope_f is not None:
        q = q.where(scope_f)
    rows = (await db.execute(q.order_by(DataSourceConnector.created_at.desc()))).scalars().all()
    return {
        "success": True,
        "data": [{
            "id": str(c.id),
            "name": c.name,
            "connector_type": c.connector_type,
            "schedule": c.schedule,
            "enabled": c.enabled,
            "last_sync_at": c.last_sync_at.isoformat() if c.last_sync_at else None,
            "tenant_id": str(c.tenant_id) if c.tenant_id else None,
        } for c in rows],
    }


# ==================== 血缘 / 质量看板 ====================

@router.get("/lineage", response_model=dict)
async def get_lineage(
    asset_id: uuid.UUID = Query(...),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """血缘追溯：文件/同步记录 → 版本 → 段落哈希 → 质量分（按 run 回溯链）"""
    _require_governance_role(current_user)
    item = (await db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == asset_id)
    )).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="资产不存在")
    records = (await db.execute(
        select(LineageRecord)
        .where(LineageRecord.asset_id == asset_id)
        .order_by(LineageRecord.created_at.desc())
    )).scalars().all()
    return {
        "success": True,
        "data": {
            "asset_id": str(asset_id),
            "title": item.title,
            "version": item.version,
            "status": item.status,
            "chain": [{
                "run_id": r.run_id,
                "source_id": str(r.source_id) if r.source_id else None,
                "source_type": r.source_type,
                "version": r.version,
                "paragraph_hash": r.paragraph_hash,
                "quality_score": r.quality_score,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            } for r in records],
        },
    }


@router.get("/quality", response_model=dict)
async def quality_dashboard(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量分看板聚合：总量/平均分/分布/分来源统计/各资产最新质量"""
    _require_governance_role(current_user)
    total = (await db.execute(select(func.count()).select_from(LineageRecord))).scalar_one() or 0
    avg = (await db.execute(select(func.avg(LineageRecord.quality_score)))).scalar_one()
    by_type = (await db.execute(
        select(LineageRecord.source_type, func.count(), func.avg(LineageRecord.quality_score))
        .group_by(LineageRecord.source_type)
    )).all()
    # 质量分桶分布
    buckets = {
        "high_ge_0_9": 0, "medium_0_6_0_9": 0, "low_lt_0_6": 0, "none": 0,
    }
    scores = (await db.execute(select(LineageRecord.quality_score))).scalars().all()
    for s in scores:
        if s is None:
            buckets["none"] += 1
        elif s >= 0.9:
            buckets["high_ge_0_9"] += 1
        elif s >= 0.6:
            buckets["medium_0_6_0_9"] += 1
        else:
            buckets["low_lt_0_6"] += 1
    return {
        "success": True,
        "data": {
            "total_runs": total,
            "avg_quality_score": round(float(avg), 4) if avg is not None else None,
            "buckets": buckets,
            "by_source_type": [{
                "source_type": t,
                "count": c,
                "avg_quality_score": round(float(a), 4) if a is not None else None,
            } for t, c, a in by_type],
        },
    }


# ==================== v12 C-3: 量化运营指标（真实数据聚合） ====================

@router.get("/health", response_model=dict)
async def governance_health(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识库健康度指标：覆盖率/过期率/反馈聚合/召回质量/平均耗时（与 qa_records/chat_feedback 同源）。"""
    from datetime import datetime as _dt

    _require_governance_role(current_user)

    # 与 KnowledgeItem.expire_at 存储口径一致（naive UTC），避免 vs timezone-aware 比较报错
    now = _dt.utcnow()
    total_items = (await db.execute(select(func.count()).select_from(KnowledgeItem))).scalar_one() or 0
    expire_items = (await db.execute(
        select(func.count()).select_from(KnowledgeItem).where(
            KnowledgeItem.expire_at.isnot(None), KnowledgeItem.expire_at <= now
        )
    )).scalar_one() or 0

    from app.models.analytics import QARecord

    total_qa = (await db.execute(select(func.count()).select_from(QARecord))).scalar_one() or 0
    qa_with_feedback = (await db.execute(
        select(func.count()).select_from(QARecord).where(QARecord.feedback.isnot(None))
    )).scalar_one() or 0

    # 召回质量：QARecord 中 citations 非空即视为有可回溯证据
    qa_with_citation = (await db.execute(
        select(func.count()).select_from(QARecord).where(
            func.json_array_length(QARecord.citations) > 0
        )
    )).scalar_one() or 0

    health = {
        "total_items": total_items,
        "expire_rate": round(expire_items / total_items, 4) if total_items else None,
        "total_qa": total_qa,
        "feedback_rate": round(qa_with_feedback / total_qa, 4) if total_qa else None,
        "recall_quality": round(qa_with_citation / total_qa, 4) if total_qa else None,
        "coverage_rate": round(qa_with_citation / (total_qa or 1), 4) if total_qa else None,
    }
    return {"success": True, "data": health}


@router.get("/roi", response_model=dict)
async def governance_roi(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """ROI 基准报告：检索平均耗时 / 人工干预（反馈未归类率）/ 反馈闭环率。"""
    _require_governance_role(current_user)

    from app.models.analytics import QARecord

    total_qa = (await db.execute(select(func.count()).select_from(QARecord))).scalar_one() or 0
    # 平均检索耗时（检索链路含向量/关键词/图/重排的估算：用 QARecord hit_chunks 量做代理）
    avg_result_count = (await db.execute(
        select(func.avg(func.json_array_length(QARecord.hit_chunks)))
    )).scalar_one()

    # 反馈闭环：feedback 非空即闭环；未归类的按 raw feedback 视为待人工干预
    qa_with_feedback = (await db.execute(
        select(func.count()).select_from(QARecord).where(QARecord.feedback.isnot(None))
    )).scalar_one() or 0

    roi = {
        "period": {"start": None, "end": None},
        "retrieval": {
            "avg_recall_count": round(float(avg_result_count), 2) if avg_result_count is not None else None,
            "target_latency_ms": 3000,  # 目标基准（行业通常 < 3s）
        },
        "feedback_closed_loop_rate": round(qa_with_feedback / total_qa, 4) if total_qa else None,
        "intervention_rate": round((total_qa - qa_with_feedback) / total_qa, 4) if total_qa else None,
        "total_qa": total_qa,
    }
    return {"success": True, "data": roi}


# ==================== 图谱探查（前端图谱探查页） ====================

@graph_router.get("/explore", response_model=dict)
async def graph_explore(
    entity: str = Query(..., description="实体名"),
    depth: int = Query(1, ge=1, le=3, description="跳数（1=一跳邻域）"),
    current_user: dict = Depends(get_current_user),
):
    """实体邻域探查（一跳）：Entity 关联实体 + 关联知识项"""
    from app.rag.graph_client import graph_client
    try:
        cypher = """
        MATCH (e:Entity {name: $entity})
        OPTIONAL MATCH (e)-[r]-(n)
        WHERE (n:Entity OR n:KnowledgeItem)
        RETURN n.id AS nid, n.name AS nname, n.title AS ntitle,
               labels(n) AS nlabels, type(r) AS rtype, r.kb_id AS rkb
        LIMIT 100
        """
        params = {"entity": entity}
        if not graph_client._ensure_driver():
            return {"success": True, "data": {"available": False, "entity": entity, "error": "知识图谱未启用/不可用"}}
        records = []
        async with graph_client._driver.session() as session:
            result = await session.run(cypher, params)
            async for rec in result:
                records.append({
                    "id": str(rec.get("nid") or rec.get("nname") or ""),
                    "name": rec.get("nname") or rec.get("ntitle") or str(rec.get("nid") or ""),
                    "labels": list(rec.get("nlabels") or []),
                    "relation_type": rec.get("rtype"),
                    "kb_id": rec.get("rkb"),
                })
        # 补充 Entity 自身的 MENTIONS 知识项
        mentions = await graph_client.search_by_entities([entity], top_k=10)
        return {
            "success": True,
            "data": {
                "available": True,
                "entity": entity,
                "neighbors": records,
                "mentions": mentions,
            },
        }
    except Exception as e:
        logger.warning("[governance] 图谱探查失败 entity={} : {}", entity, e)
        return {"success": True, "data": {"available": False, "entity": entity, "error": str(e)}}


@graph_router.get("/paths", response_model=dict)
async def graph_paths(
    from_entity: str = Query(..., alias="from", description="起点实体"),
    to_entity: str = Query(..., alias="to", description="终点实体"),
    max_hops: int = Query(5, ge=1, le=10, description="最大跳数"),
    current_user: dict = Depends(get_current_user),
):
    """多跳路径探查：shortestPath 返回节点/关系序列"""
    from app.rag.graph_client import graph_client
    try:
        if not graph_client._ensure_driver():
            return {"success": True, "data": {"available": False, "from": from_entity, "to": to_entity, "error": "知识图谱未启用/不可用"}}
        # 变长关系上下界不支持参数绑定，需字面量插值（max_hops 已由 Query 校验为 1-10 的 int）
        hops = int(max_hops)
        cypher = f"""
        MATCH p = shortestPath((a:Entity {{name: $from}})-[*1..{hops}]-(b:Entity {{name: $to}}))
        RETURN [n IN nodes(p) | {{id: coalesce(n.id, n.name), name: coalesce(n.name, n.title), labels: labels(n)}}] AS nodes,
               [r IN relationships(p) | type(r)] AS relationships
        LIMIT 5
        """
        params = {"from": from_entity, "to": to_entity}
        paths = []
        async with graph_client._driver.session() as session:
            result = await session.run(cypher, params)
            async for rec in result:
                paths.append({
                    "nodes": rec.get("nodes") or [],
                    "relationships": rec.get("relationships") or [],
                })
        return {
            "success": True,
            "data": {
                "available": True,
                "from": from_entity,
                "to": to_entity,
                "path_count": len(paths),
                "paths": paths,
            },
        }
    except Exception as e:
        logger.warning("[governance] 图谱路径探查失败 {}->{} : {}", from_entity, to_entity, e)
        return {"success": True, "data": {"available": False, "from": from_entity, "to": to_entity, "error": str(e)}}


# ==================== 权限/合规沙盘 preview-search（P1-17 Task 13） ====================

class PreviewSearchRequest(BaseModel):
    """权限沙盘对比检索：同一问题在管理员/受限用户双视角下的隔离对比"""
    query: str
    as_role: str = "user"                 # 仅允许 user；admin 等越权角色回退 user
    kb_memberships: list[str] = Field(default_factory=list)
    kb_role: str = "kb_viewer"            # 阶段 A：受限用户在该库的成员角色（kb_admin/kb_editor/kb_viewer）
    top_k: int = Field(10, ge=1, le=50)
    tenant_id: str | None = None          # 被忽略（强制使用调用者自身租户，防跨租户越权）


def _simplify_docs(docs) -> list[dict]:
    """按标题去重 + 精简字段，供沙盘对比展示"""
    seen: set[str] = set()
    out: list[dict] = []
    for d in docs or []:
        if not isinstance(d, dict):
            continue
        title = str(d.get("title") or "未命名文档")
        if title in seen:
            continue
        seen.add(title)
        out.append({
            "title": title,
            "classification": d.get("classification"),
            "kb_name": d.get("kb_name"),
            "source": d.get("source"),
            "relevance_score": d.get("relevance_score"),
        })
    return out


async def _safe_preview_retrieve(query: str, top_k: int, ctx: dict) -> list:
    """检索失败降级为空结果，不抛异常（沙盘演示不因后端抖动中断）"""
    try:
        retriever = HybridRetriever()
        return await retriever.retrieve(query, top_k=top_k, user_context=ctx)
    except Exception as e:
        logger.warning(f"[preview-search] 检索降级（空结果）: {e}")
        return []


@router.post("/preview-search", response_model=dict)
async def preview_search(
    body: PreviewSearchRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """权限/合规沙盘：同一问题在管理员 vs 受限用户视角下的检索隔离对比（仅管理端）

    - 管理员视角：调用者自身上下文（全可见）
    - 受限用户视角：模拟受限角色（kb_role 默认 kb_viewer）+ 请求传入的 KB 成员资格，
      密级直访策略从 DB 实时加载（阶段 A：kb_editor/kb_viewer 仅当 KB allow_*_preview 开启
      才可见 confidential/secret，与智能对话检索同口径）
    - blocked_docs：管理员可见但受限用户不可见的密级文档聚合（供沙盘展示"被隔离"）
    """
    _require_governance_role(current_user)
    tenant_id = current_user.get("tenant_id")

    # 受限视角角色（展示用）：仅允许受限角色；admin 等越权角色回退 user（防模拟管理员视角）
    restricted_role = body.as_role if body.as_role in ("user", "viewer", "editor", "approver") else "user"

    # 阶段 A：加载受限用户所选库的密级直访策略（与 _build_user_context 同口径）
    kb_policies: dict[str, dict] = {}
    if body.kb_memberships:
        try:
            from app.models.knowledge import KnowledgeBase
            kb_rows = (await db.execute(
                select(
                    KnowledgeBase.id,
                    KnowledgeBase.allow_confidential_preview,
                    KnowledgeBase.allow_secret_preview,
                ).where(KnowledgeBase.id.in_([uuid.UUID(k) for k in body.kb_memberships]))
            )).all()
            kb_policies = {
                str(r[0]): {
                    "allow_confidential_preview": bool(r[1]),
                    "allow_secret_preview": bool(r[2]),
                }
                for r in kb_rows
            }
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[preview-search] KB 密级策略加载失败: {e}")

    kb_role = body.kb_role if body.kb_role in ("kb_admin", "kb_editor", "kb_viewer") else "kb_viewer"
    admin_ctx = {
        "user_id": current_user.get("user_id"),
        "role": current_user.get("role"),
        "tenant_id": tenant_id,
        "kb_memberships": "*",
    }
    restricted_ctx = {
        "user_id": "preview-restricted-user",
        "role": "user",
        "tenant_id": tenant_id,
        "kb_memberships": {k: kb_role for k in body.kb_memberships},
        "kb_policies": kb_policies,
    }
    admin_res = await _safe_preview_retrieve(body.query, body.top_k, admin_ctx)
    restricted_res = await _safe_preview_retrieve(body.query, body.top_k, restricted_ctx)

    admin_src = _simplify_docs(admin_res)
    restricted_src = _simplify_docs(restricted_res)
    restricted_titles = {s["title"] for s in restricted_src}
    blocked_docs = [
        s for s in admin_src
        if s["title"] not in restricted_titles
        and s.get("classification") in ("confidential", "secret")
    ]

    return {
        "success": True,
        "data": {
            "tenant_id": tenant_id,
            "restricted": {
                "role": restricted_role,
                "kb_role": kb_role,
                "tenant_id": tenant_id,
                "kb_memberships": body.kb_memberships,
            },
            "views": {
                "admin": {
                    "total": len(admin_src),
                    "sources": admin_src,
                    "summary": f"管理员视角：共检索到 {len(admin_src)} 条相关文档（含密级文档，全部可见）。",
                },
                "restricted": {
                    "total": len(restricted_src),
                    "sources": restricted_src,
                    "summary": f"受限用户视角：共检索到 {len(restricted_src)} 条相关文档（仅公开/内部及有权限的密级文档）。",
                },
            },
            "blocked_docs": blocked_docs,
        },
    }
