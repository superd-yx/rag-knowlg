"""
数据治理中台 REST API（P1-13 / 方案 4.13，方案 B 表）

REST 接口（prefix /api/v1/governance）：
- POST   /pipelines                       创建治理管线任务（调 run_pipeline_task）
- GET    /pipeline-templates              链路模板定义（document/qa_generate/qa_import，前端唯一数据源）
- POST   /pipelines/{run_id}/resume        从失败步骤续跑（调 pipeline.resume）
- GET    /pipelines/{run_id}              管线状态/进度
- GET    /review-queue                    统一加工确认队列（QA/图谱/文档问题项聚合）
- POST   /review-queue/actions            批量处置确认队列（逐条返回成败）
- GET    /review-actions                  处置留痕读取（审计追溯）
- GET    /documents                       文档治理列表（质量分档/生命周期/复核）
- GET    /documents/stats                 文档治理统计（分布/逾期/过期/合格率）
- POST   /documents/actions               文档批量处置（重新加工/退回修订/复核完成/归档）
- GET    /documents/{knowledge_id}        文档治理详情（五维度/问题项/血缘/处置历史）
- GET    /metrics                         治理成效 8 项指标（口径/目标/环比）
- PUT    /rules                           清洗/校验规则配置（可版本化）
- GET    /rules                           规则列表
- GET    /jobs/{run_id}/low-confidence    低置信度项（QAPair pending_review + graph_confirm）
- POST   /jobs/{run_id}/confirm           批量确认 → 触发向量化/图谱写入
- POST   /connectors                      连接器注册（postgres|mysql|http_api）
- PUT    /connectors/{id}/schedule        cron/轮询调度策略
- POST   /connectors/{id}/sync            手动触发同步（建 PipelineRun 跑离线入库）
- GET    /connectors/{id}/syncs           同步历史/状态/健康度
- GET    /connectors                      连接器列表
- GET    /qa/stats                        QA 治理统计（总数/待确认/低置信/已通过/来源分布）
- GET    /lineage?asset_id=               血缘（文件/同步记录→版本→段落→质量分；支持 run_id/title 查询键）
- GET    /quality                         质量分看板聚合

图谱探查（graph_router，prefix /api/v1/knowledge/graph，供前端图谱探查页）：
- GET    /graph/explore?entity=&depth=&relation_type=   邻域（支持 depth 1-3 跳 + 关系过滤）
- GET    /graph/entity?entity=             实体详情（属性/关系/来源知识项）
- GET    /graph/health                     图谱健康度（孤立实体/低置信关系/待确认项）
- POST   /graph/relations/enqueue-review   低置信关系批量转入确认队列
- GET    /graph/paths?from=&to=            多跳路径

鉴权：admin/治理角色（super_admin/admin/tenant_admin）+ 租户隔离。
"""
import asyncio
import uuid
from copy import deepcopy
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.logging import logger
from app.core.redaction import scrub_secrets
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
_RULE_TYPES = {"clean", "dedup", "term", "validate", "doc_lifecycle", "doc_quality", "qa_quality"}


# 明确必需的键（缺省会拒绝）。宽容策略：仅校验「真正必需」的键；其余有默认值可缺省。
_RULE_REQUIRED_KEYS: dict[str, list[str]] = {
    # qa_quality 兜底接受阈值（决定是否进入待确认）——本规则的核心阈值，视为必需
    "qa_quality": ["accept_threshold"],
}
# 至少提供其一的上限键（每组为「可替代」的键集合；任给一个即算满足）
_RULE_AT_LEAST_ONE: dict[str, list[list[str]]] = {
    # doc_lifecycle 复核周期/效期上限键（均可为 None=不限制）
    "doc_lifecycle": [["max_review_interval_days", "max_valid_days"]],
}
_RULE_TYPE_NAME: dict[str, str] = {
    "clean": "清洗", "dedup": "去重", "term": "术语统一", "validate": "校验",
    "doc_lifecycle": "文档生命周期", "doc_quality": "文档质量", "qa_quality": "QA质量",
}


def _validate_rule_config(rule_type: str, config: dict) -> None:
    """对规则 config 做最小 schema 校验，缺必需键抛 ValueError（含缺失键名）。

    - 仅校验「明确必需的键」结构存在；数值/布尔等容错校验留给消费方（有默认覆盖）。
    - doc_quality.weights 须为维度权重对象；doc_lifecycle / qa_quality 校验必须键存在。
    """
    if not isinstance(config, dict):
        raise ValueError(_RULE_TYPE_NAME.get(rule_type, rule_type) + " 规则的 config 必须为对象")
    for required in _RULE_REQUIRED_KEYS.get(rule_type, []):
        if required not in config:
            raise ValueError(
                f"{_RULE_TYPE_NAME.get(rule_type, rule_type)} 规则缺少必需键: {required}"
            )
    for group in _RULE_AT_LEAST_ONE.get(rule_type, []):
        if not any(k in config for k in group):
            raise ValueError(
                f"{_RULE_TYPE_NAME.get(rule_type, rule_type)} 规则需至少提供 {group} 之一"
            )
    if rule_type == "doc_quality" and config.get("weights") is not None:
        if not isinstance(config["weights"], dict):
            raise ValueError("文档质量规则的 weights 必须为维度权重对象")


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


def _tenant_visible(owner_tenant, scope: uuid.UUID | None) -> bool:
    """租户可见性判定：与 _scope_filter 严格同语义，用于详情/操作类端点的严格相等校验。

    - scope 为空（super_admin 未切换租户）= 全量可见；
    - 全局资源（owner_tenant 为 None，即 tenant_id IS NULL）= 所有租户可见；
    - 否则要求 owner_tenant == scope。

    安全说明：本函数沿用「可见即可操作」策略——全局资源对租户级角色同样可操作，
    与列表查询（_scope_filter 放行全局行）保持一致，修复的是「列表可见但操作报不存在」
    的不一致。若后续需限制为仅超管可修改全局资源，应单独引入更严格的授权规则（本次不做）。
    """
    if scope is None:
        return True
    return owner_tenant is None or owner_tenant == scope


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


def _enqueue_resume_pipeline(run_id: str, actor_id: str | None = None) -> None:
    """派发流水线续跑任务（pipeline.resume），与 POST /pipelines 的派发风格一致"""
    from app.workers.pipeline_tasks import resume_pipeline_task
    resume_pipeline_task.delay(run_id, actor_id)


def _enqueue_publish(source_id: str, run_id: str) -> None:
    """确认队列清空后派发发布：复用 services/governance 的发布入口（先版本→向量/图谱→审批→血缘）"""
    from app.services.governance import publish
    publish(source_id, run_id=run_id, dispatch=True)


# ==================== 请求模型 ====================

class PipelineCreateRequest(BaseModel):
    source_id: str = Field(..., description="知识条目 ID（KnowledgeItem.id）")
    source_type: str = Field("document", description="来源类型")
    config: dict = Field(default_factory=dict, description="流水线配置（rules_source/rules/semantic_dedup/conflict_check/validate_rules）")


class RuleUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    rule_type: str = Field(..., pattern="^(clean|dedup|term|validate|doc_lifecycle|doc_quality|qa_quality)$")
    config: dict = Field(default_factory=dict)
    enabled: bool = True


class ConfirmRequest(BaseModel):
    qa_ids: list[str] = Field(..., description="QAPair.id 列表")
    action: str = Field("approve", pattern="^(approve|reject)$", description="批量确认动作")
    write_graph: bool = Field(True, description="确认通过后是否写入知识图谱")


class ConnectorCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    connector_type: str = Field(..., description="postgres/mysql/http_api/object_storage/vector_db/kafka/dw_http")
    config: dict = Field(default_factory=dict, description="连接器配置（含 target_kb_id；敏感字段可存 vault://cred/<id> 引用）")
    capabilities: list[str] | None = Field(None, description="能力标签 query|ingest|event|auth；缺省按类型推导")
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
        if not _tenant_visible(kb.tenant_id, scope):
            raise HTTPException(status_code=404, detail="知识条目不存在")
    # 审批门禁：仅已审批（approved）知识条目可触发加工/QA 生成
    if item.status != "approved":
        raise HTTPException(status_code=400, detail="仅已审批（approved）知识条目可触发加工/QA 生成")

    from app.workers.pipeline_tasks import PIPELINE_TEMPLATES, resolve_pipeline_template
    template_key = resolve_pipeline_template(data.source_type)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    db.add(PipelineRun(
        run_id=run_id,
        source_id=source_uuid,
        source_type=data.source_type,
        pipeline_template=template_key,
        status="pending",
        total_steps=len(PIPELINE_TEMPLATES[template_key]),
    ))
    await db.flush()
    try:
        _enqueue_run_pipeline(str(source_uuid), data.source_type, data.config or {}, run_id)
    except Exception as e:
        # L1：内部异常原文不回显（可能含凭证），日志留详情、响应给「固定文案 + 擦洗摘要」
        logger.warning("[governance] 派发管线任务失败 run_id={} : {}", run_id, scrub_secrets(e))
        raise HTTPException(status_code=502, detail=f"派发管线任务失败: {scrub_secrets(e)[:200]}")
    return {"success": True, "message": "治理管线任务已创建", "data": {"run_id": run_id, "status": "pending"}}


@router.get("/pipeline-templates", response_model=dict)
async def list_pipeline_templates(
    current_user: dict = Depends(get_current_user),
):
    """链路模板定义（信息架构重构 3.1）：前端链路图 / 演示中心 / 创建表单唯一数据源

    返回 3 种数据类型模板：key / label / steps[{key,label,group}]；
    接口不可用时前端回退内置常量。
    """
    _require_governance_role(current_user)
    from app.workers.pipeline_tasks import (
        PIPELINE_NODE_META,
        PIPELINE_TEMPLATES,
        PIPELINE_TEMPLATE_META,
    )

    templates = []
    for key, steps in PIPELINE_TEMPLATES.items():
        meta = PIPELINE_TEMPLATE_META.get(key, {})
        templates.append({
            "key": key,
            "label": meta.get("label", key),
            "steps": [{
                "key": s,
                "label": PIPELINE_NODE_META.get(s, (s, "加工"))[0],
                "group": PIPELINE_NODE_META.get(s, (s, "加工"))[1],
            } for s in steps],
        })
    return {"success": True, "data": {"templates": templates}}


def _serialize_pipeline_run(run, source_title: str | None = None,
                            steps: list | None = None,
                            step_summary: dict | None = None,
                            published: bool = False) -> dict:
    """PipelineRun → API dict（列表/详情共用，保持字段稳定）

    pipeline_template：新批次已回填；旧数据（NULL）在读取侧按 source_type 推导
    （resolve_pipeline_template），保证前端链路图/创建表单拿到一致模板。
    """
    from app.workers.pipeline_tasks import resolve_pipeline_template
    return {
        "run_id": run.run_id,
        "source_id": str(run.source_id),
        "source_type": run.source_type,
        "source_title": source_title,
        "pipeline_template": run.pipeline_template or resolve_pipeline_template(run.source_type),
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
    # Task 3：按 rule_type 做最小 schema 校验，缺必需键返回可读 4xx（detail 含缺失键）
    try:
        _validate_rule_config(data.rule_type, data.config or {})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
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


# ==================== 治理阈值配置 ====================

class ThresholdUpdateRequest(BaseModel):
    """阈值更新（全字段可选，仅更新传入项；空体等于只读当前值）"""
    low_confidence_threshold: float | None = Field(None, ge=0.05, le=0.99, description="低置信阈值（默认 0.70）")
    graph_confirm_threshold: float | None = Field(None, ge=0.05, le=0.99, description="图谱确认阈值（默认 0.80）")
    quality_high_threshold: float | None = Field(None, ge=0.50, le=1.0, description="质量分档-高边界（默认 0.90）")
    quality_medium_threshold: float | None = Field(None, ge=0.05, le=0.90, description="质量分档-中边界（默认 0.60）")
    doc_quality_pass_threshold: float | None = Field(None, ge=0.05, le=1.0, description="文档质量合格阈值（默认 0.75）")
    review_remind_days: int | None = Field(None, ge=1, le=365, description="复核提前提醒天数（默认 7）")
    manual_review_minutes_per_item: int | None = Field(None, ge=1, le=1440, description="人工确认节省工时基线（分钟/条，默认 15）")


@router.get("/thresholds", response_model=dict)
async def get_thresholds(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """治理阈值读取（登录即可读；非治理角色返回只读标记，前端不提供保存操作）"""
    from app.services.thresholds import DEFAULT_THRESHOLDS, get_thresholds_async
    scope = _tenant_scope(current_user)
    values = await get_thresholds_async(db, scope)
    readonly = current_user.get("role") not in _GOVERNANCE_ROLES
    return {
        "success": True,
        "data": {
            "readonly": readonly,
            "tenant_id": str(scope) if scope else None,
            "values": values,
            "defaults": dict(DEFAULT_THRESHOLDS),
        },
    }


@router.put("/thresholds", response_model=dict)
async def update_thresholds(
    data: ThresholdUpdateRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """治理阈值更新（治理角色）：租户行覆盖全局行；历史处置记录不受影响"""
    from app.models.governance import GovernanceThreshold
    from app.services.thresholds import get_thresholds_async, invalidate_cache, sanitize_thresholds

    _require_governance_role(current_user)
    scope = _tenant_scope(current_user)
    updates = sanitize_thresholds(data.model_dump(exclude_none=True))
    if not updates:
        raise HTTPException(status_code=400, detail="无可更新的阈值字段")

    from app.services.thresholds import DEFAULT_THRESHOLDS
    row = (await db.execute(select(GovernanceThreshold).where(
        GovernanceThreshold.tenant_id.is_(scope)
    ))).scalar_one_or_none()
    if row is None:
        row = GovernanceThreshold(
            tenant_id=scope,
            updated_by=_to_uuid(current_user.get("user_id")),
            **dict(DEFAULT_THRESHOLDS),
        )
        db.add(row)
    for k, v in updates.items():
        setattr(row, k, v)
    row.updated_by = _to_uuid(current_user.get("user_id"))
    # flush 后读取合并值（租户行/全局行/默认值），保证校验基于真实生效口径
    await db.flush()
    merged = await get_thresholds_async(db, scope)
    if merged["quality_high_threshold"] <= merged["quality_medium_threshold"]:
        raise HTTPException(status_code=400, detail="质量分档边界需满足 高边界 > 中边界")
    invalidate_cache()
    return {
        "success": True,
        "message": "治理阈值已更新",
        "data": {"tenant_id": str(scope) if scope else None, "values": merged, "updated": sorted(updates.keys())},
    }


# ==================== 低置信度确认 ====================

@router.get("/jobs/{run_id}/low-confidence", response_model=dict)
async def list_low_confidence(
    run_id: str,
    qa_type: str | None = Query(None, description="过滤 qa_type（graph_confirm 等）"),
    include_all: bool = Query(False, description="true 时返回全部 pending_review（旧行为）；默认按统一阈值过滤"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """低置信度项列表：该 run 对应知识条目的 QAPair pending_review（含 graph_confirm）

    默认按租户统一低置信阈值过滤（quality_score < 阈值 或无分数）；
    include_all=true 保留旧的「返回全部待确认」行为。
    """
    _require_governance_role(current_user)
    from app.services.thresholds import get_thresholds_async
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
    if not include_all:
        threshold = (await get_thresholds_async(db, _tenant_scope(current_user)))["low_confidence_threshold"]
        q = q.where(or_(QAPair.quality_score.is_(None), QAPair.quality_score < threshold))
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


# ==================== 统一加工确认队列（Task 1.1） ====================

def _unresolved_doc_issues(dimensions: dict | None) -> list[dict]:
    """DocumentQuality.dimensions → 未处置问题项列表（对齐 review_queue 读取口径）"""
    out: list[dict] = []
    for dim_key, dim in (dimensions or {}).items():
        if not isinstance(dim, dict):
            continue
        for issue in dim.get("issues") or []:
            if not isinstance(issue, dict) or issue.get("status"):
                continue
            out.append({
                "dimension": issue.get("dimension") or dim_key,
                "severity": issue.get("severity"),
                "description": issue.get("description") or issue.get("message") or "",
                "location": issue.get("location"),
            })
    return out


def _merge_preserved_issue_status(old_dimensions: dict | None, new_dimensions: dict | None) -> dict:
    """重算后合并保留旧问题项的已处置状态（按 (dim, rule, description) 匹配）

    旧结果中已处置（status 非空）的问题项状态（status/resolved_at/resolved_by）带到
    新结果对应 issue；新结果里该 issue 匹配消失则忽略；新结果不可变则原样返回。
    返回的是深拷贝的新 dimensions，不修改入参。
    """
    new_dims = deepcopy(new_dimensions or {})
    for dim_key, old_dim in (old_dimensions or {}).items():
        if not isinstance(old_dim, dict):
            continue
        new_dim = new_dims.get(dim_key)
        if not isinstance(new_dim, dict):
            continue
        for old_issue in old_dim.get("issues") or []:
            if not isinstance(old_issue, dict) or not old_issue.get("status"):
                continue
            key_rule = old_issue.get("rule")
            key_desc = old_issue.get("description")
            for new_issue in new_dim.get("issues") or []:
                if not isinstance(new_issue, dict) or new_issue.get("status"):
                    continue
                if new_issue.get("rule") == key_rule and new_issue.get("description") == key_desc:
                    new_issue["status"] = old_issue.get("status")
                    new_issue["resolved_at"] = old_issue.get("resolved_at")
                    new_issue["resolved_by"] = old_issue.get("resolved_by")
    return new_dims


class ReviewQueueActionItem(BaseModel):
    """队列项处置入参（id 为复合 ID：qa:{id} / graph:{id} / docissue:{kid}:{dim}:{idx}）"""
    id: str
    question: str | None = Field(None, description="edit_approve 时的就地编辑问题")
    answer: str | None = Field(None, description="edit_approve 时的就地编辑答案")


class ReviewQueueActionsRequest(BaseModel):
    action: str = Field(..., pattern="^(approve|reject|edit_approve|mark_document_issue)$", description="批量处置动作")
    items: list[ReviewQueueActionItem] = Field(..., min_length=1, description="待处置队列项")
    note: str | None = Field(None, description="处置备注（写入留痕）")


@router.get("/review-queue", response_model=dict)
async def get_review_queue(
    source_type: str | None = Query(None, description="来源类型：qa/graph/docissue（document 等价 docissue），缺省全部"),
    kb_id: uuid.UUID | None = Query(None),
    knowledge_id: uuid.UUID | None = Query(None),
    conf_min: float | None = Query(None, ge=0.0, le=1.0),
    conf_max: float | None = Query(None, ge=0.0, le=1.0),
    start: datetime | None = Query(None, description="入队时间下界"),
    end: datetime | None = Query(None, description="入队时间上界"),
    to_approval: bool | None = Query(None, description="是否已转审批：true 仅已转审批 / false 仅未转审批 / 缺省不过滤"),
    review_tag: str | None = Query(None, description="按用户标记过滤：needs_review/qa_error/doc_issue"),
    lifecycle_stage: str | None = Query(None, description="按生命周期权威阶段过滤（含 expired/retired/reviewing 等）"),
    order: str = Query("enqueued_desc", pattern="^(enqueued_desc|confidence_asc)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """统一加工确认队列：聚合 QA 待确认 / 图谱确认 / 文档问题项，含五维置信拆解与生效阈值"""
    _require_governance_role(current_user)
    from app.services.review_queue import list_review_queue
    from app.services.thresholds import get_thresholds_async

    scope = _tenant_scope(current_user)
    thresholds = await get_thresholds_async(db, scope)
    # 兼容前端 source_type=document 语义（文档级问题项）
    normalized_type = "docissue" if source_type in ("document", "docissue") else source_type
    data = await list_review_queue(
        db, scope, thresholds,
        source_type=normalized_type, kb_id=kb_id, knowledge_id=knowledge_id,
        conf_min=conf_min, conf_max=conf_max, start=start, end=end,
        to_approval=to_approval, review_tag=review_tag, lifecycle_stage=lifecycle_stage,
        order=order, page=page, page_size=page_size,
    )
    return {"success": True, "data": data}


@router.post("/review-queue/actions", response_model=dict)
async def apply_review_queue_actions(
    data: ReviewQueueActionsRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量处置确认队列：逐条返回成败（部分失败不整体报错）

    回调注入：图谱确认写入复用 _write_graph_confirm；QA 确认触发 QA 向量化任务；
    文档问题项写回 dimensions；来源批次待确认清空后派发发布（services.governance）。
    """
    _require_governance_role(current_user)
    from app.services.review_queue import apply_queue_actions

    scope = _tenant_scope(current_user)
    actor_id = _to_uuid(current_user.get("user_id"))
    try:
        result = await apply_queue_actions(
            db, scope,
            action=data.action,
            items=[it.model_dump() for it in data.items],
            actor_id=actor_id,
            note=data.note,
            write_graph_fn=_write_graph_confirm,
            enqueue_qa_embed_fn=_enqueue_qa_embed,
            enqueue_publish_fn=_enqueue_publish,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # 收尾：队列清空推进 publishing 的批次，在本会话内标记发布完成（与 mark_run_published 语义一致）
    for rid in result.get("publishing_runs") or []:
        run = (await db.execute(
            select(PipelineRun).where(PipelineRun.run_id == rid)
        )).scalar_one_or_none()
        if run is not None:
            run.status = "success"
            run.current_step = "done"
            run.finished_at = datetime.utcnow()
    await db.flush()
    return {
        "success": True,
        "message": f"已处置 {result['processed']} 项，失败 {len(result['failed'])} 项",
        "data": result,
    }


# ==================== 处置留痕读取（Task 0.3.2） ====================

@router.get("/review-actions", response_model=dict)
async def list_review_actions(
    source_type: str | None = Query(None, description="按来源类型过滤：qa/graph/document_issue/conflict"),
    action: str | None = Query(None, description="按动作过滤"),
    object_id: uuid.UUID | None = Query(None, description="按处置对象 ID 过滤"),
    start: datetime | None = Query(None, description="处置时间下界"),
    end: datetime | None = Query(None, description="处置时间上界"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """处置留痕读取（审计追溯）：租户隔离 + 分页 + 多维筛选"""
    _require_governance_role(current_user)
    from app.models.governance import ReviewActionRecord

    scope = _tenant_scope(current_user)
    q = select(ReviewActionRecord)
    cq = select(func.count()).select_from(ReviewActionRecord)
    scope_f = _scope_filter(ReviewActionRecord.tenant_id, scope)
    if scope_f is not None:
        q = q.where(scope_f)
        cq = cq.where(scope_f)
    if source_type:
        q = q.where(ReviewActionRecord.item_type == source_type)
        cq = cq.where(ReviewActionRecord.item_type == source_type)
    if action:
        q = q.where(ReviewActionRecord.action == action)
        cq = cq.where(ReviewActionRecord.action == action)
    if object_id:
        q = q.where(ReviewActionRecord.item_id == object_id)
        cq = cq.where(ReviewActionRecord.item_id == object_id)
    if start:
        q = q.where(ReviewActionRecord.created_at >= start)
        cq = cq.where(ReviewActionRecord.created_at >= start)
    if end:
        q = q.where(ReviewActionRecord.created_at <= end)
        cq = cq.where(ReviewActionRecord.created_at <= end)

    total = (await db.execute(cq)).scalar_one() or 0
    rows = (await db.execute(
        q.order_by(ReviewActionRecord.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    return {
        "success": True,
        "data": {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": [{
                "id": str(r.id),
                "tenant_id": str(r.tenant_id) if r.tenant_id else None,
                "item_type": r.item_type,
                "item_id": str(r.item_id),
                "run_id": r.run_id,
                "action": r.action,
                "actor_id": str(r.actor_id) if r.actor_id else None,
                "duration_ms": r.duration_ms,
                "edit_diff": r.edit_diff,
                "note": r.note,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            } for r in rows],
        },
    }


# ==================== 流水线续跑（Task 1.3） ====================

@router.post("/pipelines/{run_id}/resume", response_model=dict)
async def resume_pipeline(
    run_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """从失败步骤续跑流水线（保持同一 run_id）：success 明确「无需续跑」；未确认/发布阶段不支持步骤续跑"""
    _require_governance_role(current_user)
    run = (await db.execute(
        select(PipelineRun).where(PipelineRun.run_id == run_id)
    )).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail="管线任务不存在")
    if run.status == "success":
        return {"success": True, "message": "批次已完成，无需续跑",
                "data": {"run_id": run_id, "status": run.status, "resumed": False, "dispatched": False}}
    if run.status in ("awaiting_review", "publishing"):
        return {"success": True, "message": "批次处于待确认/发布阶段，不支持步骤续跑",
                "data": {"run_id": run_id, "status": run.status, "resumed": False, "dispatched": False}}
    actor_id = current_user.get("user_id")
    try:
        _enqueue_resume_pipeline(run_id, str(actor_id) if actor_id else None)
    except Exception as e:
        # L1：内部异常原文不回显（可能含凭证），日志留详情、响应给「固定文案 + 擦洗摘要」
        logger.warning("[governance] 派发续跑任务失败 run_id={} : {}", run_id, scrub_secrets(e))
        raise HTTPException(status_code=502, detail=f"派发续跑任务失败: {scrub_secrets(e)[:200]}")
    return {
        "success": True,
        "message": "已派发续跑任务",
        "data": {"run_id": run_id, "status": run.status, "resumed": True, "dispatched": True},
    }


# ==================== 文档质量与生命周期（Task 1.4 / 1.5） ====================

def _record_document_action(db: AsyncSession, item_id, action: str, actor_id, tenant_id, note) -> None:
    """文档级批量处置留痕（动作超出统一留痕枚举，直接落 ReviewActionRecord；失败仅告警）"""
    try:
        from app.models.governance import ReviewActionRecord
        db.add(ReviewActionRecord(
            tenant_id=_to_uuid(tenant_id),
            item_type="document_issue",
            item_id=_to_uuid(item_id),
            action=action,
            actor_id=_to_uuid(actor_id),
            note=note,
        ))
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance] 文档处置留痕写入失败 item={} action={} : {}", item_id, action, e)


@router.get("/documents", response_model=dict)
async def list_governance_documents(
    lifecycle_stage: str | None = Query(None, description="生命周期阶段（含历史别名归一）"),
    review_status: str | None = Query(
        None, description="复核状态：ok/due/overdue（筛选时已按历史值 none/pending 归一）"
    ),
    grade: str | None = Query(None, description="质量分档：high/medium/low/pending"),
    kb_id: uuid.UUID | None = Query(None),
    item_id: uuid.UUID | None = Query(None, description="按知识条目 ID 精确过滤（两级筛选）"),
    item_keyword: str | None = Query(None, description="按知识条目标题关键词过滤"),
    only_failed: bool = Query(False, description="仅不合格（总分 < 合格阈值）"),
    keyword: str | None = Query(None, description="标题关键词"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文档治理列表：质量总分/分档 + 生命周期阶段/复核状态 + 问题标签 + doc_lifecycle 违规标记"""
    _require_governance_role(current_user)
    from app.models.governance import DocumentQuality
    from app.models.knowledge import KnowledgeBase, KnowledgeItem
    from app.services.document_lifecycle import (
        check_lifecycle_rule_violations,
        load_doc_lifecycle_rules,
        normalize_review_status,
        normalize_stage,
        review_status_filter_values,
        review_status_label,
        stage_filter_values,
        stage_label,
    )
    from app.services.thresholds import get_thresholds_async

    scope = _tenant_scope(current_user)
    th = await get_thresholds_async(db, scope)
    pass_th = float(th["doc_quality_pass_threshold"])

    base = (
        select(KnowledgeItem, KnowledgeBase.name, DocumentQuality)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
        .outerjoin(DocumentQuality, DocumentQuality.knowledge_id == KnowledgeItem.id)
    )
    count_q = (
        select(func.count())
        .select_from(KnowledgeItem)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
        .outerjoin(DocumentQuality, DocumentQuality.knowledge_id == KnowledgeItem.id)
    )
    conditions = []
    if scope is not None:
        conditions.append(KnowledgeBase.tenant_id == scope)
    # P0 软删条目不进入文档治理列表
    conditions.append(KnowledgeItem.deleted_at.is_(None))
    if kb_id is not None:
        conditions.append(KnowledgeItem.kb_id == kb_id)
    if item_id is not None:
        conditions.append(KnowledgeItem.id == item_id)
    if item_keyword and item_keyword.strip():
        conditions.append(KnowledgeItem.title.ilike(f"%{item_keyword.strip()}%"))
    if lifecycle_stage:
        conditions.append(KnowledgeItem.lifecycle_stage.in_(stage_filter_values(lifecycle_stage)))
    if review_status:
        conditions.append(KnowledgeItem.review_status.in_(review_status_filter_values(review_status)))
    if grade == "pending":
        conditions.append(or_(DocumentQuality.id.is_(None), DocumentQuality.grade == "pending"))
    elif grade:
        conditions.append(DocumentQuality.grade == grade)
    if only_failed:
        conditions.append(and_(
            DocumentQuality.total_score.isnot(None),
            DocumentQuality.total_score < pass_th,
        ))
    if keyword and keyword.strip():
        conditions.append(KnowledgeItem.title.ilike(f"%{keyword.strip()}%"))
    for c in conditions:
        base = base.where(c)
        count_q = count_q.where(c)

    total = (await db.execute(count_q)).scalar_one() or 0
    rows = (await db.execute(
        base.order_by(KnowledgeItem.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size)
    )).all()

    rules = load_doc_lifecycle_rules(db, scope)
    items = []
    for item, kb_name, dq in rows:
        dimensions = (dq.dimensions if dq is not None else {}) or {}
        issues = _unresolved_doc_issues(dimensions)
        stage = normalize_stage(item.lifecycle_stage)
        total_score = dq.total_score if dq is not None else None
        violations = check_lifecycle_rule_violations([item], rules)
        _meta = item.extra_meta if isinstance(item.extra_meta, dict) else {}
        items.append({
            "knowledge_id": str(item.id),
            "title": item.title,
            "kb_id": str(item.kb_id),
            "kb_name": kb_name,
            "total_score": total_score,
            "grade": dq.grade if dq is not None and dq.grade else "pending",
            "lifecycle_stage": stage,
            "lifecycle_stage_label": stage_label(stage),
            "review_status": item.review_status,
            "review_status_label": review_status_label(normalize_review_status(item.review_status)),
            "review_tag": _meta.get("review_tag"),
            "negative_count": _meta.get("negative_count") or 0,
            "negative_feedback_suggestions": _meta.get("negative_feedback_suggestions") or [],
            "issue_count": dq.issue_count if dq is not None else 0,
            "issue_tags": [
                {"dimension": i["dimension"], "severity": i["severity"], "description": i["description"]}
                for i in issues[:5]
            ],
            "passed": bool(total_score is not None and float(total_score) >= pass_th),
            "is_violation": bool(violations),
            "violations": violations,
        })
    return {
        "success": True,
        "data": {
            "total": total, "page": page, "page_size": page_size,
            "pass_threshold": pass_th, "items": items,
        },
    }


@router.get("/documents/stats", response_model=dict)
async def governance_document_stats(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文档治理统计：质量分布 / 阶段分布 / 逾期数 / 过期数 / 合格率（分母排除 pending）"""
    _require_governance_role(current_user)
    from app.models.governance import DocumentQuality
    from app.models.knowledge import KnowledgeBase, KnowledgeItem
    from app.services.doc_quality import document_quality_pass_rate
    from app.services.document_lifecycle import document_lifecycle_stats
    from app.services.thresholds import get_thresholds_async

    scope = _tenant_scope(current_user)
    th = await get_thresholds_async(db, scope)
    base = await document_lifecycle_stats(db, scope)

    dq_q = (
        select(DocumentQuality)
        .join(KnowledgeItem, DocumentQuality.knowledge_id == KnowledgeItem.id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    if scope is not None:
        dq_q = dq_q.where(KnowledgeBase.tenant_id == scope)
    dq_rows = (await db.execute(dq_q)).scalars().all()
    pass_info = document_quality_pass_rate(dq_rows, th)

    quality = {"high": 0, "medium": 0, "low": 0, "pending": 0}
    for r in dq_rows:
        key = str(r.grade or "pending")
        quality[key] = quality.get(key, 0) + 1
    quality["pending"] = max(0, int(base["total"]) - int(pass_info["evaluated"]))

    return {
        "success": True,
        "data": {
            "total": base["total"],
            "quality_distribution": quality,
            "stage_distribution": base["stage_distribution"],
            "review_distribution": base["review_distribution"],
            "review_due": base["review_due"],
            "review_overdue": base["review_overdue"],
            "expired": base["expired"],
            "archived": base["archived"],
            "pass_rate": pass_info["pass_rate"],
            "pass_threshold": pass_info["pass_threshold"],
            "pass_evaluated": pass_info["evaluated"],
            "pass_passed": pass_info["passed"],
            "pass_pending": pass_info["pending"],
        },
    }


class DocumentActionsRequest(BaseModel):
    """文档级批量处置：reprocess（重新加工）/ return_revision（退回修订）/ mark_reviewed（复核完成）/ archive（归档淘汰）"""
    action: str = Field(..., pattern="^(reprocess|return_revision|mark_reviewed|archive)$")
    knowledge_ids: list[str] = Field(..., min_length=1)
    note: str | None = None


@router.post("/documents/actions", response_model=dict)
async def governance_document_actions(
    data: DocumentActionsRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文档批量处置：逐条返回成败，写处置留痕"""
    _require_governance_role(current_user)
    from app.models.knowledge import KnowledgeBase, KnowledgeItem
    from app.services.document_lifecycle import (
        REVIEW_OK,
        STAGE_PROCESSING,
        STAGE_PUBLISHED,
        STAGE_RETIRED,
        STAGE_REVIEWING,
        normalize_stage,
    )

    scope = _tenant_scope(current_user)
    actor_id = current_user.get("user_id")
    results: list[dict] = []
    for raw in data.knowledge_ids:
        kid = _to_uuid(raw)
        if kid is None:
            results.append({"knowledge_id": raw, "success": False, "error": "无效的知识条目 ID"})
            continue
        row = (await db.execute(
            select(KnowledgeItem, KnowledgeBase.tenant_id)
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
            .where(KnowledgeItem.id == kid)
        )).first()
        if row is None or not _tenant_visible(row[1], scope):
            results.append({"knowledge_id": raw, "success": False, "error": "知识条目不存在或无权操作"})
            continue
        item = row[0]
        try:
            if data.action == "reprocess":
                from app.workers.pipeline_tasks import PIPELINE_TEMPLATES, resolve_pipeline_template
                template_key = resolve_pipeline_template("document")
                run_id = f"pl-{uuid.uuid4().hex[:16]}"
                db.add(PipelineRun(
                    run_id=run_id, source_id=item.id, source_type="document",
                    pipeline_template=template_key, status="pending",
                    total_steps=len(PIPELINE_TEMPLATES[template_key]),
                ))
                item.lifecycle_stage = STAGE_PROCESSING
                await db.flush()
                _enqueue_run_pipeline(str(item.id), "document", {}, run_id)
                detail = {"run_id": run_id, "lifecycle_stage": STAGE_PROCESSING}
            elif data.action == "return_revision":
                item.lifecycle_stage = STAGE_PROCESSING
                detail = {"lifecycle_stage": STAGE_PROCESSING}
            elif data.action == "mark_reviewed":
                item.review_status = REVIEW_OK
                if normalize_stage(item.lifecycle_stage) == STAGE_REVIEWING:
                    item.lifecycle_stage = STAGE_PUBLISHED
                detail = {"review_status": REVIEW_OK, "lifecycle_stage": normalize_stage(item.lifecycle_stage)}
            else:  # archive
                item.lifecycle_stage = STAGE_RETIRED
                detail = {"lifecycle_stage": STAGE_RETIRED}
            _record_document_action(db, item.id, data.action, actor_id, row[1], data.note)
            results.append({"knowledge_id": str(item.id), "success": True, **detail})
        except Exception as e:  # noqa: BLE001
            logger.warning("[governance] 文档处置失败 kid={} action={} : {}", item.id, data.action, e)
            results.append({"knowledge_id": str(item.id), "success": False, "error": str(e)})

    await db.flush()
    processed = sum(1 for r in results if r["success"])
    return {
        "success": True,
        "message": f"已处置 {processed} 项，失败 {len(results) - processed} 项",
        "data": {"action": data.action, "processed": processed, "results": results},
    }


@router.get("/documents/{knowledge_id}", response_model=dict)
async def governance_document_detail(
    knowledge_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文档治理详情：五维度明细 + 问题项 + 血缘（复用血缘链路）+ 处置历史"""
    _require_governance_role(current_user)
    from app.models.governance import DocumentQuality, LineageRecord, ReviewActionRecord
    from app.models.knowledge import KnowledgeBase, KnowledgeItem
    from app.services.document_lifecycle import (
        check_lifecycle_rule_violations,
        is_vectorized,
        load_doc_lifecycle_rules,
        normalize_review_status,
        normalize_stage,
        review_status_label,
        stage_label,
    )

    scope = _tenant_scope(current_user)
    row = (await db.execute(
        select(KnowledgeItem, KnowledgeBase.name, KnowledgeBase.tenant_id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
        .where(KnowledgeItem.id == knowledge_id)
    )).first()
    if row is None or not _tenant_visible(row[2], scope):
        raise HTTPException(status_code=404, detail="文档不存在")
    item, kb_name, tenant_id = row

    dq = (await db.execute(
        select(DocumentQuality).where(DocumentQuality.knowledge_id == knowledge_id)
    )).scalar_one_or_none()

    # 陈旧数据自愈：存量 issue 判定「未向量化 / 无切片 / 切片数过低」，但条目当前
    # 已向量化或已有切片 → 重算（写回前合并保留旧已处置 issue 的状态，不丢失历史处置记录）。
    _STALE_RULES = ("vectorized", "chunk_count", "min_chunk_count")
    _STALE_KEYWORDS = ("未向量化", "无切片", "切片数过低")
    if dq is not None:
        _stale_dirty = False
        for _dim_key, _dim in (dq.dimensions or {}).items():
            if not isinstance(_dim, dict):
                continue
            for _iss in _dim.get("issues") or []:
                if not isinstance(_iss, dict):
                    continue
                if str(_iss.get("rule") or "") in _STALE_RULES or any(
                    kw in str(_iss.get("description") or "") for kw in _STALE_KEYWORDS
                ):
                    _stale_dirty = True
                    break
            if _stale_dirty:
                break
        if _stale_dirty:
            from app.models.knowledge import DocumentChunk
            _chunk_cnt = (await db.execute(
                select(func.count()).select_from(DocumentChunk).where(
                    DocumentChunk.knowledge_id == knowledge_id
                )
            )).scalar() or 0
            if is_vectorized(item) or _chunk_cnt > 0:
                _old_dims = dq.dimensions or {}
                from app.services.doc_quality import evaluate_document_quality_async
                await evaluate_document_quality_async(knowledge_id, db=db)
                dq = (await db.execute(
                    select(DocumentQuality).where(DocumentQuality.knowledge_id == knowledge_id)
                )).scalar_one_or_none()
                if dq is not None:
                    dq.dimensions = _merge_preserved_issue_status(_old_dims, dq.dimensions or {})

    dimensions = {}
    for dim_key, dim in ((dq.dimensions if dq is not None else {}) or {}).items():
        if not isinstance(dim, dict):
            continue
        dimensions[dim_key] = {
            "label": dim.get("label"),
            "score": dim.get("score"),
            "weight": dim.get("weight"),
            "issues": dim.get("issues") or [],
        }
    issues = _unresolved_doc_issues(dq.dimensions if dq is not None else {})

    lineage = (await db.execute(
        select(LineageRecord)
        .where(LineageRecord.asset_id == knowledge_id)
        .order_by(LineageRecord.created_at.desc())
    )).scalars().all()
    actions = (await db.execute(
        select(ReviewActionRecord)
        .where(ReviewActionRecord.item_id == knowledge_id)
        .order_by(ReviewActionRecord.created_at.desc())
    )).scalars().all()

    # 加工方式：普通切片数（source_type!='qa'）+ QA 对数（轻量 count 查询）
    from app.models.knowledge import DocumentChunk
    chunk_count = (await db.execute(
        select(func.count()).select_from(DocumentChunk).where(
            DocumentChunk.knowledge_id == knowledge_id,
            DocumentChunk.chunk_meta.op('->>')('source_type') != 'qa',
        )
    )).scalar() or 0
    qa_pair_count = (await db.execute(
        select(func.count()).select_from(QAPair).where(
            QAPair.knowledge_id == knowledge_id,
        )
    )).scalar() or 0
    process_methods = []
    if chunk_count > 0:
        process_methods.append("fulltext_chunking")
    if qa_pair_count > 0:
        process_methods.append("qa_generation")

    stage = normalize_stage(item.lifecycle_stage)
    rules = load_doc_lifecycle_rules(db, scope)
    return {
        "success": True,
        "data": {
            "knowledge_id": str(item.id),
            "title": item.title,
            "kb_id": str(item.kb_id),
            "kb_name": kb_name,
            "version": item.version,
            "status": item.status,
            "classification": item.classification,
            "lifecycle_stage": stage,
            "lifecycle_stage_label": stage_label(stage),
            "review_status": item.review_status,
            "review_status_label": review_status_label(normalize_review_status(item.review_status)),
            "review_tag": (item.extra_meta or {}).get("review_tag"),
            "negative_count": (item.extra_meta or {}).get("negative_count") or 0,
            "negative_feedback_suggestions": (item.extra_meta or {}).get("negative_feedback_suggestions") or [],
            "total_score": dq.total_score if dq is not None else None,
            "grade": dq.grade if dq is not None and dq.grade else "pending",
            "issue_count": dq.issue_count if dq is not None else 0,
            "process_methods": process_methods,
            "chunk_count": chunk_count,
            "qa_pair_count": qa_pair_count,
            "dimensions": dimensions,
            "issues": issues,
            "violations": check_lifecycle_rule_violations([item], rules),
            "lineage": [{
                "run_id": r.run_id,
                "source_id": str(r.source_id) if r.source_id else None,
                "source_type": r.source_type,
                "version": r.version,
                "paragraph_hash": r.paragraph_hash,
                "quality_score": r.quality_score,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            } for r in lineage],
            "actions": [{
                "id": str(a.id),
                "action": a.action,
                "item_type": a.item_type,
                "actor_id": str(a.actor_id) if a.actor_id else None,
                "duration_ms": a.duration_ms,
                "edit_diff": a.edit_diff,
                "note": a.note,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            } for a in actions],
        },
    }


# ==================== 治理成效度量（Task 1.6） ====================

@router.get("/metrics", response_model=dict)
async def governance_metrics(
    start: datetime | None = Query(None, description="统计周期起（缺省=全量）"),
    end: datetime | None = Query(None, description="统计周期止（缺省=全量）"),
    targets: str | None = Query(None, description="目标值 JSON，如 {\"automation_rate\": 0.8}；缺省不返回对比"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """治理成效 8 项指标：含口径说明、目标对比与环比趋势"""
    _require_governance_role(current_user)
    from app.services.governance_metrics import compute_governance_metrics, parse_targets

    scope = _tenant_scope(current_user)
    data = await compute_governance_metrics(
        db, scope, start=start, end=end, targets=parse_targets(targets),
    )
    return {"success": True, "data": data}


# ==================== 连接器 ====================

@router.post("/connectors", response_model=dict)
async def create_connector(
    data: ConnectorCreateRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """连接器注册（含扩展类型 object_storage/vector_db/kafka/dw_http）

    config 中的敏感字段（密码/token/access_key/secret_key/DSN 等）提交明文即可：
    落库前经 vault.store_sensitive_fields 加密写入凭证保险库，config 仅保存 vault://cred/<id> 引用。
    """
    _require_governance_role(current_user)
    from app.governance.connectors import CONNECTOR_REGISTRY, default_capabilities
    from app.services.vault import mask_sensitive_fields, store_sensitive_fields
    if data.connector_type not in CONNECTOR_REGISTRY:
        raise HTTPException(status_code=400, detail=f"不支持的连接器类型: {data.connector_type}")
    scope = _tenant_scope(current_user)
    # 能力标签：显式声明或按类型推导；校验合法值
    caps = list(data.capabilities or default_capabilities(data.connector_type))
    unknown = [c for c in caps if c not in ("query", "ingest", "event", "auth")]
    if unknown:
        raise HTTPException(status_code=400, detail=f"非法能力标签: {unknown}")
    # 敏感字段加密落库（明文 → vault://cred/<id> 引用；已是引用的值保持不变）
    # M1 fail-closed：绑定他租户凭证引用时 store_sensitive_fields 抛 ValueError → 400
    try:
        secure_config = store_sensitive_fields(data.config or {}, tenant_id=scope, name_prefix=data.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    connector = DataSourceConnector(
        name=data.name,
        connector_type=data.connector_type,
        config=secure_config,
        capabilities=caps,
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
            "capabilities": connector.capabilities,
            "tenant_id": str(connector.tenant_id) if connector.tenant_id else None,
            # 不回显明文：仅返回按 key 脱敏后的 config
            "config": mask_sensitive_fields(secure_config),
        },
    }


@router.get("/connectors/samples", response_model=dict)
async def list_connector_samples(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """连接器配置样例（7 类）：必填字段 / 样例 config / 注意事项，供前端填充与文档使用。

    路由须声明在任何 /connectors/{connector_id} 形式的 GET 路由之前，避免 "samples" 被当作路径参数。
    """
    _require_governance_role(current_user)
    from app.governance.connectors import connector_samples
    return {"success": True, "data": {"types": connector_samples()}}


@router.post("/connectors/{connector_id}/test", response_model=dict)
async def test_connector(
    connector_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """统一连通性检测：复用 data_source_engine.test()，落 last_test_at/status"""
    _require_governance_role(current_user)
    connector = await _get_connector(db, connector_id, current_user)
    from app.rag.data_source_engine import data_source_engine
    from app.services.vault import resolve_credentials
    raw = dict(connector.config or {})
    # M1：解析引用时透传 connector.tenant_id，拒绝跨租户凭证
    cfg = resolve_credentials(raw, tenant_id=connector.tenant_id)
    result = await data_source_engine.test(connector.connector_type, cfg)
    connector.last_test_at = datetime.utcnow()
    connector.last_test_status = result.get("status")
    await db.flush()
    detail = result.get("detail")
    return {
        "success": True,
        "data": {
            "id": str(connector.id),
            "connector_type": connector.connector_type,
            "status": result.get("status"),
            # H1 双保险：即便引擎层已擦洗，这里再擦一遍，确保 detail 不含明文凭证
            "detail": scrub_secrets(detail) if detail is not None else None,
            "elapsed_ms": result.get("elapsed_ms"),
            "last_test_at": connector.last_test_at.isoformat() if connector.last_test_at else None,
        },
    }


async def _get_connector(db: AsyncSession, connector_id, current_user: dict) -> DataSourceConnector:
    connector = (await db.execute(
        select(DataSourceConnector).where(DataSourceConnector.id == _to_uuid(connector_id))
    )).scalar_one_or_none()
    if connector is None:
        raise HTTPException(status_code=404, detail="连接器不存在")
    scope = _tenant_scope(current_user)
    if not _tenant_visible(connector.tenant_id, scope):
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
        # L1：内部异常原文不回显（可能含凭证），日志留详情、响应给「固定文案 + 擦洗摘要」
        logger.warning("[governance] 派发连接器同步失败 sync_id={} : {}", sync_rec.id, scrub_secrets(e))
        raise HTTPException(status_code=502, detail=f"派发同步失败: {scrub_secrets(e)[:200]}")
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
                # M2：error 可能残留内部异常原文（含 DSN），回显前擦洗
                "error": scrub_secrets(s.error) if s.error else s.error,
                "rows_synced": s.rows_synced,
                "asset_id": str(s.asset_id) if s.asset_id else None,
                "cursor": s.cursor,
                "consecutive_failures": s.consecutive_failures,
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
    """连接器列表（租户隔离，config 按 key 脱敏后返回：敏感字段为引用/掩码，非敏感字段可读）"""
    _require_governance_role(current_user)
    from app.services.vault import mask_sensitive_fields, mask_value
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
            "capabilities": c.capabilities,
            # M3：credential_ref 掩码化，不暴露完整 UUID
            "credential_ref": mask_value(c.credential_ref) if c.credential_ref else None,
            "config": mask_sensitive_fields(c.config or {}),
            "last_test_at": c.last_test_at.isoformat() if c.last_test_at else None,
            "last_test_status": c.last_test_status,
            "schedule": c.schedule,
            "enabled": c.enabled,
            "last_sync_at": c.last_sync_at.isoformat() if c.last_sync_at else None,
            "tenant_id": str(c.tenant_id) if c.tenant_id else None,
        } for c in rows],
    }


# ==================== P3: 统一 Connector 管理入口 ====================

@router.get("/registry", response_model=dict)
async def connector_registry(
    capability: str | None = Query(None, description="按能力过滤 query|ingest|event|auth"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """统一连接器能力分类视图（P3）：跨三载体按 capabilities 归并与过滤。

    开关 CONNECTOR_UNIFIED_ENTRY_ENABLE=true 时可用；否则返回 404 提示未启用。
    """
    _require_governance_role(current_user)
    from app.core.config import settings
    if not settings.CONNECTOR_UNIFIED_ENTRY_ENABLE:
        raise HTTPException(status_code=404, detail="统一连接管理入口未启用（CONNECTOR_UNIFIED_ENTRY_ENABLE）")
    scope = _tenant_scope(current_user)
    from app.governance.registry import query_registry
    caps = [capability] if capability else None
    items = await query_registry(db, caps, scope)
    return {
        "success": True,
        "data": {
            "total": len(items),
            "capability": capability,
            "items": items,
        },
    }


# ==================== QA 治理统计 ====================

@router.get("/qa/stats", response_model=dict)
async def qa_stats(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """QA 治理统计（信息架构重构 3.4 统计条）：总数 / 待确认 / 低置信 / 已通过 / 来源分布

    - 低置信：status=pending_review 且 quality_score < 租户 low_confidence_threshold（或无分数）
    - 来源分布按 qa_type 归类：智能生成(factual/reasoning/procedural/auto) /
      手动导入(manual) / 图谱(graph_confirm)；qa_type 为空不入分布
    - 租户隔离：super_admin(scope=None) 全量；其他角色按知识库租户过滤
    """
    _require_governance_role(current_user)
    from app.models.knowledge import KnowledgeBase
    from app.services.thresholds import get_thresholds_async

    scope = _tenant_scope(current_user)
    th = await get_thresholds_async(db, scope)
    low_th = float(th["low_confidence_threshold"])

    count_base = (
        select(func.count())
        .select_from(QAPair)
        .join(KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    if scope is not None:
        count_base = count_base.where(KnowledgeBase.tenant_id == scope)

    async def _count(*conds) -> int:
        q = count_base
        if conds:
            q = q.where(*conds)
        return (await db.execute(q)).scalar_one() or 0

    total = await _count()
    pending = await _count(QAPair.status == "pending_review")
    approved = await _count(QAPair.status == "approved")
    low_confidence = await _count(
        QAPair.status == "pending_review",
        or_(QAPair.quality_score.is_(None), QAPair.quality_score < low_th),
    )
    by_source = {
        "auto": await _count(QAPair.qa_type.in_(("auto", "factual", "reasoning", "procedural"))),
        "manual": await _count(QAPair.qa_type == "manual"),
        "graph": await _count(QAPair.qa_type == "graph_confirm"),
    }
    return {
        "success": True,
        "data": {
            "total": total,
            "pending_review": pending,
            "low_confidence": low_confidence,
            "approved": approved,
            "low_confidence_threshold": low_th,
            "by_source": by_source,
        },
    }


# ==================== 血缘 / 质量看板 ====================

@router.get("/lineage", response_model=dict)
async def get_lineage(
    asset_id: uuid.UUID | None = Query(None, description="资产 ID（KnowledgeItem.id）"),
    run_id: str | None = Query(None, description="按血缘 run_id 反查该批次产出的资产血缘链"),
    title: str | None = Query(None, description="按资产标题 ILIKE 模糊检索（返回候选列表）"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """血缘追溯：文件/同步记录 → 版本 → 段落哈希 → 质量分（按 run 回溯链）

    信息架构重构 3.10 查询键扩展（三者至少提供一个、互斥）：
    - asset_id：按资产精确查询（原行为）
    - run_id：按 LineageRecord.run_id 反查该批次产出的资产，返回其血缘链（附 matched_run_id）
    - title：按 KnowledgeItem.title 模糊检索；命中唯一时直接返回血缘链，
      多条命中返回 candidates 候选列表（asset_id/title/version/status）
    """
    _require_governance_role(current_user)
    provided = sum(1 for v in (asset_id, run_id, title) if v)
    if provided == 0:
        raise HTTPException(status_code=400, detail="asset_id / run_id / title 至少提供一个")
    if provided > 1:
        raise HTTPException(status_code=400, detail="asset_id / run_id / title 仅可提供一个查询键")

    # title 模糊检索：命中唯一 → 降级为按资产查询；多条 → 返回候选列表
    if title:
        keyword = title.strip()
        if not keyword:
            raise HTTPException(status_code=400, detail="title 不能为空")
        candidates = (await db.execute(
            select(KnowledgeItem)
            .where(KnowledgeItem.title.ilike(f"%{keyword}%"))
            .order_by(KnowledgeItem.updated_at.desc())
            .limit(20)
        )).scalars().all()
        if len(candidates) != 1:
            return {
                "success": True,
                "data": {
                    "search": "title",
                    "keyword": keyword,
                    "candidates": [{
                        "asset_id": str(c.id),
                        "title": c.title,
                        "version": c.version,
                        "status": c.status,
                    } for c in candidates],
                },
            }
        asset_id = candidates[0].id

    # run_id 反查：批次 → 资产 → 血缘链
    if run_id:
        rec = (await db.execute(
            select(LineageRecord)
            .where(LineageRecord.run_id == run_id)
            .order_by(LineageRecord.created_at.desc())
        )).scalars().first()
        if rec is None:
            raise HTTPException(status_code=404, detail=f"未找到 run_id={run_id} 的血缘记录")
        asset_id = rec.asset_id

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
    data = {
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
    }
    if run_id:
        data["matched_run_id"] = run_id
    return {
        "success": True,
        "data": data,
    }


@router.get("/quality", response_model=dict)
async def quality_dashboard(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量分看板聚合：总量/平均分/分布/分来源统计/各资产最新质量（分档边界取租户阈值）"""
    _require_governance_role(current_user)
    from app.services.thresholds import get_thresholds_async
    th = await get_thresholds_async(db, _tenant_scope(current_user))
    high_edge, medium_edge = th["quality_high_threshold"], th["quality_medium_threshold"]
    total = (await db.execute(select(func.count()).select_from(LineageRecord))).scalar_one() or 0
    avg = (await db.execute(select(func.avg(LineageRecord.quality_score)))).scalar_one()
    by_type = (await db.execute(
        select(LineageRecord.source_type, func.count(), func.avg(LineageRecord.quality_score))
        .group_by(LineageRecord.source_type)
    )).all()
    # 质量分桶分布（边界来自治理阈值配置；保留旧键别名兼容既有前端/测试）
    buckets = {
        "high": 0, "medium": 0, "low": 0, "none": 0,
        "high_threshold": high_edge, "medium_threshold": medium_edge,
        "high_ge_0_9": 0, "medium_0_6_0_9": 0, "low_lt_0_6": 0,
    }
    scores = (await db.execute(select(LineageRecord.quality_score))).scalars().all()
    for s in scores:
        if s is None:
            buckets["none"] += 1
        elif s >= high_edge:
            buckets["high"] += 1
            buckets["high_ge_0_9"] += 1
        elif s >= medium_edge:
            buckets["medium"] += 1
            buckets["medium_0_6_0_9"] += 1
        else:
            buckets["low"] += 1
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
    # 复用治理成效度量实现（原响应字段保持不变，新增 metrics/values 供前端复用统一口径）
    from app.services.governance_metrics import compute_governance_metrics
    metrics = await compute_governance_metrics(db, _tenant_scope(current_user))
    health["metrics"] = metrics["metrics"]
    health["metrics_values"] = metrics["values"]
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
    # 复用治理成效度量实现（原响应字段保持不变，新增 metrics/values 供前端复用统一口径）
    from app.services.governance_metrics import compute_governance_metrics
    metrics = await compute_governance_metrics(db, _tenant_scope(current_user))
    roi["metrics"] = metrics["metrics"]
    roi["metrics_values"] = metrics["values"]
    return {"success": True, "data": roi}


# ==================== 图谱探查（前端图谱探查页） ====================

def _build_graph_explore_cypher(hops: int, with_rel_filter: bool) -> str:
    """构造 /graph/explore 的多跳邻域 Cypher（纯函数，便于单测）。

    - `hops` 必须是调用方已按 1..3 校验过的整数：变长关系的上下界不支持参数绑定，
      只能以整数字面量插值，因此严禁直接拼接用户原始输入。
    - `relation_type` 过滤通过 `$rel_types` 参数绑定（逗号分隔多值 → 列表），避免注入。
    - 每个邻居取最短路径（ORDER BY length(p) 后 head(collect(p))），返回最小跳距 `hop`，
      并以最短路径的末跳关系作为 `relation_type`/置信度/kb_id。
    - 必带 `LIMIT $limit`，沿用既有上限，不放大到无界。
    """
    rel_filter = " AND all(r IN relationships(p) WHERE type(r) IN $rel_types)" if with_rel_filter else ""
    return (
        f"MATCH p = (e:Entity {{name: $entity}})-[*1..{hops}]-(n) "
        f"WHERE (n:Entity OR n:KnowledgeItem){rel_filter} "
        "WITH n, p ORDER BY length(p) "
        "WITH n, head(collect(p)) AS p "
        "RETURN n.id AS nid, n.name AS nname, n.title AS ntitle, labels(n) AS nlabels, "
        "length(p) AS hop, type(last(relationships(p))) AS rtype, "
        "last(relationships(p)).confidence AS rconf, last(relationships(p)).kb_id AS rkb "
        "ORDER BY hop, nname LIMIT $limit"
    )


@graph_router.get("/explore", response_model=dict)
async def graph_explore(
    entity: str = Query(..., description="实体名"),
    depth: int = Query(1, ge=1, le=3, description="跳数（1-3，真正生效）"),
    relation_type: str | None = Query(None, description="关系类型过滤（逗号分隔）"),
    limit: int = Query(100, ge=1, le=300, description="返回邻域节点上限"),
    current_user: dict = Depends(get_current_user),
):
    """实体邻域探查：支持 depth 1-3 跳 + 关系类型过滤，返回每邻居最小跳距与节点/边统计"""
    from app.rag.graph_client import graph_client
    try:
        if not graph_client._ensure_driver():
            return {"success": True, "data": {"available": False, "entity": entity, "error": "知识图谱未启用/不可用"}}
        # depth 已由 Query 校验为 1-3 的 int；hops 以整数字面量插入，relation_type 走参数绑定
        hops = int(depth)
        rel_types = [t.strip() for t in (relation_type or "").split(",") if t.strip()]
        cypher = _build_graph_explore_cypher(hops, bool(rel_types))
        params: dict = {"entity": entity, "limit": int(limit)}
        if rel_types:
            params["rel_types"] = rel_types
        records: list[dict] = []
        node_ids: set[str] = set()
        edges: set[tuple] = set()
        async with graph_client._driver.session() as session:
            result = await session.run(cypher, params)
            async for rec in result:
                rtype = rec.get("rtype")
                nid = str(rec.get("nid") or rec.get("nname") or "")
                hop = rec.get("hop")
                records.append({
                    "id": nid,
                    "name": rec.get("nname") or rec.get("ntitle") or nid,
                    "labels": list(rec.get("nlabels") or []),
                    "relation_type": rtype,
                    "confidence": rec.get("rconf"),
                    "kb_id": rec.get("rkb"),
                    "hop": int(hop) if hop is not None else None,
                })
                node_ids.add(nid)
                if rtype:
                    edges.add((nid, rtype))
        # 补充 Entity 自身的 MENTIONS 知识项
        mentions = await graph_client.search_by_entities([entity], top_k=10)
        max_hop = max((r["hop"] for r in records if isinstance(r.get("hop"), int)), default=0)
        return {
            "success": True,
            "data": {
                "available": True,
                "entity": entity,
                "depth": hops,
                "relation_types": rel_types,
                "neighbors": records,
                "mentions": mentions,
                "stats": {"node_count": len(node_ids) + 1, "edge_count": len(edges), "max_hop": max_hop},
            },
        }
    except Exception as e:
        logger.warning("[governance] 图谱探查失败 entity={} : {}", entity, e)
        return {"success": True, "data": {"available": False, "entity": entity, "error": str(e)}}


@graph_router.get("/entity", response_model=dict)
async def graph_entity_detail(
    entity: str = Query(..., description="实体名"),
    limit: int = Query(200, ge=1, le=500, description="关系返回上限"),
    current_user: dict = Depends(get_current_user),
):
    """实体详情：属性 + 关系列表（类型/置信度）+ 来源知识条目；图谱不可用降级不 500"""
    from app.rag.graph_client import graph_client
    try:
        if not graph_client._ensure_driver():
            return {"success": True, "data": {"available": False, "entity": entity, "error": "知识图谱未启用/不可用"}}
        cypher = """
        MATCH (e:Entity {name: $entity})
        OPTIONAL MATCH (e)-[r]-(n)
        WHERE (n:Entity OR n:KnowledgeItem)
        RETURN e.name AS ename, e.type AS etype, labels(e) AS elabels, properties(e) AS eprops,
               n.id AS nid, n.name AS nname, n.title AS ntitle, labels(n) AS nlabels,
               type(r) AS rtype, r.confidence AS rconf, r.kb_id AS rkb
        LIMIT $limit
        """
        properties: dict = {}
        relations: list[dict] = []
        sources: list[dict] = []
        seen_src: set[str] = set()
        async with graph_client._driver.session() as session:
            result = await session.run(cypher, {"entity": entity, "limit": int(limit)})
            async for rec in result:
                if not properties:
                    props = dict(rec.get("eprops") or {})
                    properties = {
                        "name": rec.get("ename"),
                        "type": rec.get("etype"),
                        "labels": list(rec.get("elabels") or []),
                        "attributes": {k: v for k, v in props.items() if k not in ("name", "type")},
                    }
                nlabels = list(rec.get("nlabels") or [])
                rtype = rec.get("rtype")
                if rtype:
                    relations.append({
                        "target_id": str(rec.get("nid") or rec.get("nname") or ""),
                        "target_name": rec.get("nname") or rec.get("ntitle"),
                        "target_labels": nlabels,
                        "relation_type": rtype,
                        "confidence": rec.get("rconf"),
                        "kb_id": rec.get("rkb"),
                    })
                if rtype == "MENTIONS" and "KnowledgeItem" in nlabels:
                    key = str(rec.get("nid") or "")
                    if key and key not in seen_src:
                        seen_src.add(key)
                        sources.append({"knowledge_id": key, "title": rec.get("ntitle")})
        if not properties:
            return {"success": True, "data": {"available": True, "entity": entity, "found": False}}
        return {
            "success": True,
            "data": {
                "available": True,
                "entity": entity,
                "found": True,
                "properties": properties,
                "relations": relations,
                "sources": sources,
                "stats": {"relation_count": len(relations), "source_count": len(sources)},
            },
        }
    except Exception as e:
        logger.warning("[governance] 实体详情查询失败 entity={} : {}", entity, e)
        return {"success": True, "data": {"available": False, "entity": entity, "error": str(e)}}


@graph_router.get("/health", response_model=dict)
async def graph_health(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """图谱健康度：孤立实体数 / 低置信关系数（Neo4j） + 待确认图谱项数（DB 口径）"""
    from app.models.knowledge import QAPair
    from app.services.thresholds import get_thresholds_async

    scope = _tenant_scope(current_user)
    th_val = float((await get_thresholds_async(db, scope))["graph_confirm_threshold"])

    # 待确认图谱项（DB 口径，图谱不可用也可统计）
    pending_confirms = (await db.execute(
        select(func.count()).select_from(QAPair).where(
            QAPair.qa_type == "graph_confirm",
            QAPair.status == "pending_review",
        )
    )).scalar_one() or 0

    isolated: int | None = None
    low_conf: int | None = None
    available = False
    error: str | None = None
    from app.rag.graph_client import graph_client
    try:
        if graph_client._ensure_driver():
            async with graph_client._driver.session() as session:
                r1 = await session.run("MATCH (e:Entity) WHERE NOT (e)--() RETURN count(e) AS c")
                rec1 = await r1.single()
                isolated = int(rec1["c"]) if rec1 else 0
                r2 = await session.run(
                    "MATCH ()-[r]->() WHERE r.confidence IS NOT NULL AND r.confidence < $th RETURN count(r) AS c",
                    {"th": th_val},
                )
                rec2 = await r2.single()
                low_conf = int(rec2["c"]) if rec2 else 0
            available = True
        else:
            error = "知识图谱未启用/不可用"
    except Exception as e:
        error = str(e)
        logger.warning("[governance] 图谱健康度查询失败 : {}", e)

    return {
        "success": True,
        "data": {
            "available": available,
            "error": error,
            "isolated_entities": isolated,
            "low_confidence_relations": low_conf,
            "pending_graph_confirms": pending_confirms,
            "graph_confirm_threshold": th_val,
        },
    }


class GraphRelationReviewRequest(BaseModel):
    """低置信关系批量转确认队列入参"""
    relations: list[dict] = Field(..., min_length=1, description="[{subject, predicate, object, confidence?}]")
    knowledge_id: str = Field(..., description="关联知识条目 ID（队列项归属）")
    note: str | None = None


@graph_router.post("/relations/enqueue-review", response_model=dict)
async def enqueue_relation_review(
    data: GraphRelationReviewRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """低置信关系批量转入确认队列（写 qa_type=graph_confirm 的 pending_review QAPair，幂等去重）"""
    _require_governance_role(current_user)
    from app.models.knowledge import KnowledgeBase, KnowledgeItem, QAPair

    kid = _to_uuid(data.knowledge_id)
    if kid is None:
        raise HTTPException(status_code=400, detail="无效的 knowledge_id")
    row = (await db.execute(
        select(KnowledgeItem, KnowledgeBase.tenant_id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
        .where(KnowledgeItem.id == kid)
    )).first()
    if row is None:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    scope = _tenant_scope(current_user)
    if not _tenant_visible(row[1], scope):
        raise HTTPException(status_code=404, detail="知识条目不存在")

    # 复用 graph_builder.persist_graph_confirms 的幂等写法：按 question 去重 + 统一问题/答案模板
    existing = set((await db.execute(
        select(QAPair.question).where(QAPair.knowledge_id == kid)
    )).scalars().all())
    created = 0
    results: list[dict] = []
    for rel in data.relations:
        rel = rel if isinstance(rel, dict) else {}
        subject = str(rel.get("subject") or "").strip()
        predicate = str(rel.get("predicate") or "").strip()
        obj = str(rel.get("object") or "").strip()
        if not (subject and predicate and obj):
            results.append({"relation": rel, "success": False, "error": "关系三元组不完整"})
            continue
        question = f"图谱确认：关系『{subject} -{predicate}-> {obj}』是否入库？"
        if question in existing:
            results.append({"relation": rel, "success": True, "duplicate": True})
            continue
        existing.add(question)
        db.add(QAPair(
            knowledge_id=kid,
            question=question,
            answer=f"待确认三元组：({subject}, {predicate}, {obj})。确认后写入知识图谱。",
            qa_type="graph_confirm",
            quality_score=float(rel.get("confidence") or 0.5),
            status="pending_review",
        ))
        created += 1
        results.append({"relation": rel, "success": True, "duplicate": False})
    await db.flush()
    return {
        "success": True,
        "message": f"已入队 {created} 条低置信关系（去重后）",
        "data": {"knowledge_id": str(kid), "created": created, "results": results},
    }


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
