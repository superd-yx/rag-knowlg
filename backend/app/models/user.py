"""
用户与租户模型
"""
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Boolean, DateTime, ForeignKey, func, Uuid, JSON, Float, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # A3: 租户级语义缓存相似度阈值（NULL 表示用全局 settings.SEMANTIC_CACHE_THRESHOLD）
    # 允许不同租户按业务场景调整：FAQ 类可降至 0.90，技术文档类保持 0.95
    semantic_cache_threshold: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    users: Mapped[list["User"]] = relationship(back_populates="tenant")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(200), nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(500), nullable=True)
    role: Mapped[str] = mapped_column(String(50), nullable=False, default="viewer")
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret: Mapped[str] = mapped_column(String(200), nullable=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=True)
    avatar: Mapped[str] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")
    last_login_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # 工号字段：用于审批流程中展示审批人姓名+工号，历史数据由迁移 0005 回填为 username
    employee_no: Mapped[Optional[str]] = mapped_column(String(50), unique=True, nullable=True)
    # 部门字段：用于数据看板部门活跃度统计（P0 任务）
    department: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # 个人中心补充字段（v2 P1）：手机号 / 职位
    phone: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    position: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)

    tenant: Mapped["Tenant"] = relationship(back_populates="users")


class UserTenantAccess(Base):
    """用户-多租户访问授权

    用户除了默认归属租户(users.tenant_id)外，可被额外授权访问其他租户，
    用于平台级租户切换（前端切换器 + 后端 X-Tenant-Id 校验）。
    super_admin/admin 视为可访问所有租户，无需此表记录。
    """
    __tablename__ = "user_tenant_access"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (UniqueConstraint("user_id", "tenant_id", name="uq_user_tenant_access"),)


class UserSession(Base):
    """用户设备会话（安全设置：真实设备列表 + 踢出）

    - 每次登录/刷新令牌签发 refresh_token 时写入一条 sid 记录
    - refresh_token 负载内含 sid，刷新令牌端点校验其未撤销（实现"踢出"）
    """
    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    sid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    device_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_active_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    is_revoked: Mapped[bool] = mapped_column(Boolean, default=False)