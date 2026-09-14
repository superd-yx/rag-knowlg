"""
数据治理中台模型（P1-13 / 方案 4.13）

包含：
- GovernanceRule:   清洗/去重/术语/校验规则（可版本化）
- CleanTask:        加工任务执行记录（input_hash/output_hash 支持哈希级比对）
- LineageRecord:    血缘记录（文件/同步源 → 资产版本 → 段落哈希 → 质量分）
- DataSourceConnector: 数据连接器（离线入库，postgres/mysql/http_api）
- ConnectorSync:    连接器同步历史（含健康监控：心跳/失败）

治理工作台统一收敛（unify-data-governance-workbench）新增：
- GovernanceThreshold: 租户级治理阈值配置（低置信/图谱确认/质量分档/文档合格/复核提醒）
- DocumentQuality:  文档级质量评估（总分 + 五维度 + 分档 + 问题项）
- ConflictRecord:   跨文档冲突记录（流水线 conflict_detector 产物落库）
- ReviewActionRecord: 统一处置留痕（确认/驳回/编辑动作的审计轨迹）
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class GovernanceRule(Base):
    """治理规则（rule_type: clean|dedup|term|validate|doc_lifecycle|doc_quality），同名规则更新时版本 +1

    doc_lifecycle / doc_quality 为文档治理新增类型：分别作用于文档生命周期校验
    （如复核周期上限）与文档级质量规则（如元数据缺失、密级未标注）；不影响清理类加工流程。
    """
    __tablename__ = "governance_rules"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    rule_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    config_json: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # None=全局规则；租户规则按 tenant_id 隔离
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CleanTask(Base):
    """加工任务执行记录（一次 run 的逐步骤明细，支持哈希级比对与性能观测）"""
    __tablename__ = "clean_tasks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # parse / clean / extract / generate_qa / validate / build_graph
    task_type: Mapped[str] = mapped_column(String(30), nullable=False)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    output_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LineageRecord(Base):
    """血缘记录（血缘链：文件/同步记录 → 版本 → 段落哈希 → 质量分）"""
    __tablename__ = "lineage_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # 源标识（文件 ID / 连接器 ID / 知识条目 ID）
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # document(文件) / sync(连接器同步) / api(接口导入)
    source_type: Mapped[str] = mapped_column(String(30), default="document", nullable=False)
    # 资产（KnowledgeItem.id）
    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    paragraph_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    quality_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class DataSourceConnector(Base):
    """数据连接器（离线入库）

    connector_type: postgres / mysql / http_api / object_storage / vector_db / kafka / dw_http
    capabilities: 能力标签（query|ingest|event|auth），多能力一次注册多视图可见
    credential_ref: 统一凭证保险库引用（vault://cred/<id>），敏感凭证不入 config 明文
    """
    __tablename__ = "governance_connectors"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    connector_type: Mapped[str] = mapped_column(String(20), nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # 能力标签：ingest（默认）/ query / event / auth；多能力时该连接物在多视图可见
    capabilities: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    # 统一凭证引用：vault://cred/<id>
    credential_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 统一连通性检测
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_test_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # 调度策略：{"cron": "*/5 * * * *", "polling_seconds": 300}
    schedule: Mapped[dict] = mapped_column(JSON, default=dict)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ConnectorSync(Base):
    """连接器同步历史（健康监控：状态/心跳/失败原因）"""
    __tablename__ = "connector_syncs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    connector_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("governance_connectors.id"), nullable=False, index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # running / success / failed
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    rows_synced: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 心跳：同步过程中周期性刷新，健康监控据此判断卡死/失败
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 增量同步水位线游标（offset/watermark 值），供下次增量续拉
    cursor: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # 健康监控：连续失败次数（成功后清零）
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class VaultCredential(Base):
    """统一凭证保险库：敏感连接信息（DSN/token/password）加密落库

    config 中不再存明文，改为引用 credential_ref（vault://cred/<id>）；
    读取前由 app.services.vault 解析，日志/API 返回经 mask 脱敏。
    """
    __tablename__ = "vault_credentials"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    # dsn / token / password / oauth / generic
    secret_kind: Mapped[str] = mapped_column(String(20), default="generic", nullable=False)
    # 密文（Fernet 或 AES-GCM）
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class GovernanceThreshold(Base):
    """租户级治理阈值配置（统一口径：低置信 / 图谱确认 / 质量分档 / 文档合格 / 复核提醒）

    解析顺序：租户行 > 全局行（tenant_id IS NULL）> 代码默认值（services.thresholds.DEFAULT_THRESHOLDS）。
    历史处置记录不因阈值变更被追溯修改（阈值仅在读取时生效）。
    """
    __tablename__ = "governance_thresholds"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_governance_thresholds_tenant"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # NULL = 全局默认行（super_admin 维护）；租户行按 tenant_id 覆盖
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # 低置信阈值：低于该值的待确认项在队列中标记/优先展示（默认 0.70）
    low_confidence_threshold: Mapped[float] = mapped_column(Float, default=0.70, nullable=False)
    # 图谱确认阈值：实体/关系置信度低于该值转人工确认（默认 0.80）
    graph_confirm_threshold: Mapped[float] = mapped_column(Float, default=0.80, nullable=False)
    # 质量分档边界：high >= quality_high（默认 0.9）；medium >= quality_medium（默认 0.6）；low < medium
    quality_high_threshold: Mapped[float] = mapped_column(Float, default=0.90, nullable=False)
    quality_medium_threshold: Mapped[float] = mapped_column(Float, default=0.60, nullable=False)
    # 文档质量合格阈值：文档级总分低于该值判为不合格（默认 0.75）
    doc_quality_pass_threshold: Mapped[float] = mapped_column(Float, default=0.75, nullable=False)
    # 复核提前提醒天数：next_review_at 前 N 天开始提醒（默认 7）
    review_remind_days: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    # 人工确认节省工时基线：单条人工处理耗时（分钟，默认 15），用于「节省工时」指标计算
    manual_review_minutes_per_item: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class DocumentQuality(Base):
    """文档级质量评估（与段落级 validate 分层：段落分独立存储，文档分独立计算/展示）

    dimensions 结构（JSON）：
    {"completeness": {"score": 0.8, "weight": 0.25, "issues": [...]},
     "standardness": {...}, "timeliness": {...}, "consistency": {...}, "retrievability": {...}}
    issue 项含维度、扣分、描述与定位（段落索引或规则名）。
    未解析正文的文档不落本表（展示层按 lifecycle_stage=processing 显示「待加工」，不计合格率分母）。
    """
    __tablename__ = "document_quality"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    knowledge_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_items.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # 总分（0-1 加权）；NULL = 待加工（无正文未评分）
    total_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 五维度明细 + 问题项（可解释）
    dimensions: Mapped[dict] = mapped_column(JSON, default=dict)
    # high / medium / low（分档边界来自 GovernanceThreshold）/ pending（待加工）
    grade: Mapped[str] = mapped_column(String(10), default="pending", nullable=False, index=True)
    issue_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 关联最近一次评分的加工批次
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ConflictRecord(Base):
    """跨文档冲突记录（流水线 conflict_detector 检测结果落库，替代内存计数）

    status: pending（待处置）/ resolved_ignored（确认忽略）/ resolved_updated（已修正）
    severity: low / medium / high（high 可触发审批兜底）
    """
    __tablename__ = "conflict_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    doc_a_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_items.id", ondelete="SET NULL"), nullable=True, index=True
    )
    doc_b_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_items.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # 冲突主题（共享实体/相似段落主题）
    topic: Mapped[str] = mapped_column(String(500), nullable=False)
    # 结论差异明细（conflict_detector 报告 to_dict）
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    severity: Mapped[str] = mapped_column(String(20), default="medium", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class ReviewActionRecord(Base):
    """统一处置留痕：加工确认队列每次确认/驳回/编辑/转审批的动作记录

    供审计追溯页与成效度量查询（处置人、动作、耗时、来源批次、编辑差异）。
    """
    __tablename__ = "review_action_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # 队列项来源类型：qa（流水线 QA）/ document_issue（文档问题项）/ graph（图谱确认）/ conflict（冲突）
    item_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    # 来源加工批次（PipelineRun.run_id）
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # approve / reject / edit_approve / to_approval
    action: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # 处置耗时（ms）：入队时间（QAPair.created_at 等）到本次处置
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 就地编辑差异：{"question": {"before": "...", "after": "..."}, ...}
    edit_diff: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
