"""
多租户管理模型：租户级配置与资源配额
"""
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, BigInteger, Boolean, DateTime, Float, ForeignKey, func, Uuid, JSON, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class TenantConfig(Base):
    """租户级配置中心

    每个租户一条记录（tenant_id 唯一）。config 为 JSON 字段，存储各类租户级配置，
    优先于全局 settings 生效。设计要点：
    - 独立于 tenants.config 字段：便于对配置变更做独立审计与版本控制
    - JSON 灵活扩展：新增配置项无需迁移
    """
    __tablename__ = "tenant_configs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False, unique=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # A3: 语义缓存阈值（迁移后的租户级配置项之一，保留独立列便于快速查询）
    semantic_cache_threshold: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TenantQuota(Base):
    """租户资源配额

    0 表示不限制对应维度。创建用户/知识库/上传文件等操作时校验配额。
    """
    __tablename__ = "tenant_quotas"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False, unique=True)
    max_users: Mapped[int] = mapped_column(Integer, default=100)
    max_knowledge_bases: Mapped[int] = mapped_column(Integer, default=50)
    max_knowledge_items: Mapped[int] = mapped_column(Integer, default=10000)
    max_storage_mb: Mapped[int] = mapped_column(BigInteger, default=1024)
    max_api_calls_per_day: Mapped[int] = mapped_column(Integer, default=10000)
    max_concurrent_chats: Mapped[int] = mapped_column(Integer, default=10)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class TenantAccessApplication(Base):
    """租户访问权限申请

    用户在租户切换器申请加入其他租户，走审批工作台单级审批：
    审批人为目标租户的任一租户管理员(tenant_admin)。审批通过后写入 user_tenant_access 授权。
    """
    __tablename__ = "tenant_access_applications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False)
    requester_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    requester_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending|approved|rejected
    approver_id: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    approver_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())