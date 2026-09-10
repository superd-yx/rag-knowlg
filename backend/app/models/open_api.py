"""
Task 17 (P2-11) API 开放生态：对外访问凭证（ApiKey）

设计要点：
- key 前缀 `sk-`，明文仅创建时返回一次，库中仅存 SHA-256 哈希
- status: active | revoked；expires_at 支持按 key 过期
- quota_per_day / used_today：免费开发者额度按日计数（429 拦截）
- tenant_id 记录创建者租户，open API 调用按此做租户隔离 + 密级过滤
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # 展示用前缀（sk- 开头前 8 位），不回显完整 key
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|revoked
    quota_per_day: Mapped[int] = mapped_column(Integer, default=1000, nullable=False)
    used_today: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
