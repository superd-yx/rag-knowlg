"""
自定义角色模型：新建/复制角色的持久化

设计稿目标（admin.html「角色权限」区）：复制角色 + 新建角色 + 角色启停（启用/禁用）+ 角色描述。
系统内置角色（super_admin/admin/editor/viewer/tenant_admin 等）由 ROLE_PERMISSIONS + 覆盖文件定义，
此处仅持久化「自定义角色」：code 唯一、permissions 为权限码列表、status 控制启停、is_system 标记内置（不存）。
"""
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Boolean, DateTime, func, Uuid, JSON, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class CustomRole(Base):
    __tablename__ = "custom_roles"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # 角色编码（唯一，前端作为 role 标识使用），如 custom_data_admin
    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    # 角色显示名称（中文）
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # 角色说明（设计稿角色行说明文字）
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 权限码列表
    permissions: Mapped[list] = mapped_column(JSON, default=list)
    # active / disabled（角色启停）
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
