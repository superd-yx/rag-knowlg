"""
全局系统配置模型

单行配置（id='global'），持久化平台级全局默认配置。
业务取值遵循三级回落：租户配置(tenant_configs) → 全局DB(system_configs) → settings 环境变量默认。
"""
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, DateTime, ForeignKey, func, Uuid, JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class SystemConfig(Base):
    __tablename__ = "system_configs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="global")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())