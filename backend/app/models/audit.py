"""
审计日志增强模型

包含：
- AuditRule: 异常检测规则（失败率突增 / IP 集中 / 用户频率突增 / 非工作时间敏感操作）
- AuditAlert: 异常告警事件
- AuditReport: 合规报表（日/周/月 + 归档）

注：审计日志本体复用现有 AuditLog（app.models.analytics），无需重复定义。
"""
import uuid
from datetime import datetime
from sqlalchemy import (
    String,
    Text,
    Boolean,
    DateTime,
    Integer,
    ForeignKey,
    func,
    Uuid,
    JSON,
)
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class AuditRule(Base):
    """异常检测规则

    rule_type 取值：
    - failure_rate_spike: 失败率突增（config: {window_minutes, threshold, min_total}）
    - ip_concentration: IP 集中访问（config: {window_minutes, max_unique_users, min_operations}）
    - user_frequency_spike: 用户操作频率突增（config: {window_minutes, threshold, min_operations}）
    - off_hours_sensitive: 非工作时间敏感操作（config: {actions, severity}）
    """
    __tablename__ = "audit_rules"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(50), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    last_triggered_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class AuditAlert(Base):
    """异常告警事件"""
    __tablename__ = "audit_alerts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    rule_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audit_rules.id", ondelete="CASCADE"), nullable=True
    )
    rule_name: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)  # critical|warning|info
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    context: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)  # open|acknowledged|resolved
    acknowledged_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AuditReport(Base):
    """合规报表

    period_type: daily|weekly|monthly|archive
    - daily/weekly/monthly: 定时生成的合规报表
    - archive: 保留策略清理时归档的审计日志（file_path 指向 JSON 文件）
    """
    __tablename__ = "audit_reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    period_type: Mapped[str] = mapped_column(String(20), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    generated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    generated_by: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )  # null 表示自动生成
    file_path: Mapped[str] = mapped_column(String(500), nullable=True)


class AuditRetentionHold(Base):
    """诉讼保留（Legal Hold）标记

    对特定 user_id 或 (resource_type, resource_id) 打 hold 标记后，
    保留策略清理任务将跳过相关审计日志的归档删除，满足诉讼/审计合规诉求。

    hold_type:
    - user: 按 user_id 匹配，跳过该用户的所有 audit_logs
    - resource: 按 (resource_type, resource_id) 匹配，跳过该资源的所有 audit_logs

    expires_at 为 null 表示永久 hold（直至手动解除）。
    """
    __tablename__ = "audit_retention_holds"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )
    resource_type: Mapped[str] = mapped_column(String(50), nullable=True)
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=True)
    hold_type: Mapped[str] = mapped_column(String(20), nullable=False)  # user|resource
    reason: Mapped[str] = mapped_column(String(500), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=True
    )  # null 表示永久
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
