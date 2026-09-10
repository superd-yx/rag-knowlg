"""
知识库模型
"""
import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(100), nullable=True)
    chunk_strategy: Mapped[str] = mapped_column(String(50), default="default")
    embedding_model: Mapped[str] = mapped_column(String(100), default="BGE-M3")
    status: Mapped[str] = mapped_column(String(20), default="active")
    doc_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    # 模块 A：KB 级密级策略
    # default_classification: 新建条目默认密级，取值 public/internal/confidential/secret
    default_classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    # 机密/绝密是否允许直接预览/下载；false 表示需走访问审批
    allow_confidential_preview: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_confidential_download: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_secret_preview: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_secret_download: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    items: Mapped[list["KnowledgeItem"]] = relationship(back_populates="knowledge_base")
    members: Mapped[list["KnowledgeBaseMember"]] = relationship(back_populates="knowledge_base", cascade="all, delete-orphan")


class KnowledgeItem(Base):
    __tablename__ = "knowledge_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_bases.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=True)
    content_type: Mapped[str] = mapped_column(String(50), nullable=True)
    file_type: Mapped[str] = mapped_column(String(20), nullable=True)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=True)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    extra_meta: Mapped[dict] = mapped_column("extra_meta", JSON, default=dict)
    # 模块 A：条目密级，取值 public(外部公开)/internal(内部公开)/confidential(机密)/secret(绝密)
    classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False, index=True)
    # P0-02: 知识生命周期：生效时间/失效时间（UTC 可空）。
    # 生效前不向量化不召回（reason=not_effective），失效后立即不再召回（reason=expired），
    # 到期清理由 celery-beat 每小时触发 expire_knowledge_items 任务完成。
    effective_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expire_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    version: Mapped[int] = mapped_column(Integer, default=1)
    # 三写一致性（哈希比对）：content_hash 为内容哈希（解析/编辑后写入），
    # vector_hash 为最近一次成功向量化的内容哈希；两者相等且状态已索引/审批时跳过重复向量化
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vector_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    updated_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    approved_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    knowledge_base: Mapped["KnowledgeBase"] = relationship(back_populates="items")
    # P0 修复：删除条目须级联删除切片（原无 cascade → ORM 尝试置 NULL 违反 NOT NULL）
    chunks: Mapped[list["DocumentChunk"]] = relationship(back_populates="knowledge_item", cascade="all, delete-orphan")
    qa_pairs: Mapped[list["QAPair"]] = relationship(back_populates="knowledge_item", cascade="all, delete-orphan")
    versions: Mapped[list["KnowledgeVersion"]] = relationship(back_populates="knowledge_item", cascade="all, delete-orphan")


class KnowledgeVersion(Base):
    __tablename__ = "knowledge_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    changed_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    change_reason: Mapped[str] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    knowledge_item: Mapped["KnowledgeItem"] = relationship(back_populates="versions")


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    knowledge_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=True)
    chunk_meta: Mapped[dict] = mapped_column("chunk_meta", JSON, default=dict)
    embedding_id: Mapped[str] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    knowledge_item: Mapped["KnowledgeItem"] = relationship(back_populates="chunks")


class QAPair(Base):
    __tablename__ = "qa_pairs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    knowledge_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id"), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    qa_type: Mapped[str] = mapped_column(String(50), nullable=True)
    quality_score: Mapped[float] = mapped_column(Float, nullable=True)
    source_chunk_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("document_chunks.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending_review")
    ask_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # Phase D: 反向外键，关联到一条 ApprovalRequest（同一知识条目下多 QA 对合并为一条审批流）
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("approval_requests.id"), nullable=True
    )

    knowledge_item: Mapped["KnowledgeItem"] = relationship(back_populates="qa_pairs")


class KnowledgeBaseMember(Base):
    """模块 A：KB 级成员关系表

    role 取值：kb_admin(知识库管理员)/kb_editor(可上传编辑)/kb_viewer(只读)
    kb_admin 可管理成员、配置密级策略；kb_editor 可上传/编辑；kb_viewer 只读
    """
    __tablename__ = "knowledge_base_members"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="kb_viewer", nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    granted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)

    knowledge_base: Mapped["KnowledgeBase"] = relationship(back_populates="members")

    __table_args__ = (UniqueConstraint("kb_id", "user_id", name="uq_kb_member"),)


class DocumentAccessToken(Base):
    """模块 A：机密/绝密文档临时访问令牌

    审批通过后生成，默认 30 分钟有效期；access_type=preview/download
    """
    __tablename__ = "document_access_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    knowledge_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_items.id", ondelete="CASCADE"), nullable=False)
    access_type: Mapped[str] = mapped_column(String(20), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class QueryCache(Base):
    """语义缓存：存储历史 query 的 BGE-M3 向量与答案，支持 KNN 相似度检索"""
    __tablename__ = "query_cache"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    query_embedding: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rag_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
