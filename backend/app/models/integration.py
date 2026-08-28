"""
集成管理模型：第三方系统集成配置

设计稿目标（admin.html「集成管理」区）：企业微信/钉钉/SSO/邮件/对象存储/向量数据库 6 项集成卡片，
每卡含图标 + 已连接状态 tag + 描述 + 最近同步时间 + 配置按钮。

type 固定枚举，列表页按预置清单渲染；未配置过的集成用「未连接」占位。
"""
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, DateTime, func, Uuid, JSON, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class Integration(Base):
    __tablename__ = "integrations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # 集成类型（唯一，对应设计稿 6 项）：wecom / dingtalk / sso / mail / object_storage / vector_db
    type: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # connected / disconnected
    status: Mapped[str] = mapped_column(String(20), default="disconnected", nullable=False)
    # 连接配置（按集成类型自定义字段，JSON 灵活扩展）
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # 最近同步时间
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
