"""
数据治理中台模型（P1-13 / 方案 4.13）

包含：
- GovernanceRule:   清洗/去重/术语/校验规则（可版本化）
- CleanTask:        加工任务执行记录（input_hash/output_hash 支持哈希级比对）
- LineageRecord:    血缘记录（文件/同步源 → 资产版本 → 段落哈希 → 质量分）
- DataSourceConnector: 数据连接器（离线入库，postgres/mysql/http_api）
- ConnectorSync:    连接器同步历史（含健康监控：心跳/失败）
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
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class GovernanceRule(Base):
    """治理规则（rule_type: clean|dedup|term|validate），同名规则更新时版本 +1"""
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
    """数据连接器（离线入库）"""
    __tablename__ = "governance_connectors"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # postgres / mysql / http_api
    connector_type: Mapped[str] = mapped_column(String(20), nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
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
