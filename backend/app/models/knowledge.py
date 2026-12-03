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
    # M1: 密级上限——库内条目密级不得超过该值；下调须先处理更高密级条目，密级降级须走审批
    max_classification: Mapped[str] = mapped_column(String(20), default="internal", nullable=False)
    # 机密/绝密是否允许直接预览/下载；false 表示需走访问审批
    allow_confidential_preview: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_confidential_download: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_secret_preview: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_secret_download: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # M2: 审批人来源路由——kb_admins(默认: 该 KB 全部 kb_admin) / global_approvers(全局 approver 角色) / custom_group(审批组)
    approver_source: Mapped[str] = mapped_column(String(20), default="kb_admins", nullable=False)
    # M2: custom_group 时的审批组 id（M8 责任岗表落地前无组表，未配置时回退 kb_admins）
    approver_group_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # M2: secret 文档访问审批所需复核人数（默认 2，双人复核）
    secret_required_approvals: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    # M8: 库级复核周期覆盖（天，可空）——密级条目未单独配置时取该值，仍为空时取全局 REVIEW_INTERVAL_DAYS
    review_interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 所属部门（可空，历史数据无部门）；仅存 id，部门名请在 API 层 join 查询
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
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
    # M8: 维护责任人组（密级条目必填；组内成员默认具备编辑权，见 OWNER_EDIT_BY_DEFAULT）
    owner_group_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_groups.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    # M8: 复核周期（天，可空）与下次复核时间——到期后由 celery 任务标记 needs_review
    review_interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_review_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # 治理工作台：文档生命周期阶段（与 status 独立）
    # 权威取值（与迁移 0072 列默认值一致）：
    # admission(准入) → processing(加工) → published(发布) → reviewing(复核) → expired(过期) → retired(淘汰)
    lifecycle_stage: Mapped[str] = mapped_column(
        String(20), default="admission", nullable=False, index=True
    )
    # 治理工作台：复核状态 none(未排期) / pending(待复核) / overdue(逾期) / done(已完成)
    review_status: Mapped[str] = mapped_column(
        String(20), default="none", nullable=False, index=True
    )
    # P0: 软删除标记——非空表示该条目已软删除，查询/召回需过滤 deleted_at IS NULL
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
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
    # 治理工作台：来源加工批次（PipelineRun.run_id），流水线产出 QA/图谱确认时回填
    source_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # 治理整改 Task 5：QA 质量评估元数据（qa_quality 规则产出的分档/问题项）
    extra_meta: Mapped[dict] = mapped_column(JSON, default=dict)
    # Phase D: 反向外键，关联到一条 ApprovalRequest（同一知识条目下多 QA 对合并为一条审批流）
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("approval_requests.id"), nullable=True
    )
    # ===== 治理整改 Task 9：QA 时效与生命周期 =====
    # 生效时间/失效时间（UTC 可空），值域与 knowledge_items 一致：无 expire_at 视为长期有效。
    # 有效期由 celery 任务（expire_qa_pairs）扫描：expire_at < now → lifecycle_stage=expired，
    # 同时删除该 QA 对对应的向量切片（不再被召回）。续期（renew）后恢复并按需重新向量化。
    effective_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expire_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # QA 复核周期（天，可空）与下次复核时间
    review_interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_review_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # 生命周期阶段，取值与 document_lifecycle 权威值一致：
    # admission(准入) → processing(加工) → published(发布) → reviewing(复核) → expired(过期) → retired(淘汰)
    lifecycle_stage: Mapped[str] = mapped_column(
        String(20), default="admission", nullable=False, index=True
    )
    # 复核状态 none(未排期) / pending(待复核) / overdue(逾期) / done(已完成)
    review_status: Mapped[str] = mapped_column(
        String(20), default="none", nullable=False, index=True
    )
    # P0: 软删除标记——非空表示该 QA 对已软删除，查询需过滤 deleted_at IS NULL
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    knowledge_item: Mapped["KnowledgeItem"] = relationship(back_populates="qa_pairs")


class KnowledgeBaseMember(Base):
    """模块 A：KB 级成员关系表

    role 取值：kb_admin(知识库管理员)/kb_editor(可上传编辑)/kb_viewer(只读)
    kb_admin 可管理成员、配置密级策略；kb_editor 可上传/编辑；kb_viewer 只读

    M8: expires_at 为成员授权到期时间（NULL=永久）；到期后由 celery 任务回收
    （edit 访问审批通过后写入 kb_editor + expires_at=now+授权天数）。
    """
    __tablename__ = "knowledge_base_members"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kb_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="kb_viewer", nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    granted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    # M8: 授权到期时间（NULL=永久）
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)

    knowledge_base: Mapped["KnowledgeBase"] = relationship(back_populates="members")

    __table_args__ = (UniqueConstraint("kb_id", "user_id", name="uq_kb_member"),)


class KnowledgeGroup(Base):
    """M8: 维护责任人组（责任岗）——密级条目的维护责任人可配置

    - 密级条目（confidential/secret）创建/上传时 owner_group_id 必填
    - 组内成员默认具备该条目编辑权（OWNER_EDIT_BY_DEFAULT=True）
    - 亦作为 M2 custom_group 审批组的落点（approver_group_id → 组内成员）
    """
    __tablename__ = "knowledge_groups"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_group_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_groups.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    members: Mapped[list["KnowledgeGroupMember"]] = relationship(
        back_populates="group", cascade="all, delete-orphan"
    )
    # 责任岗-知识库绑定（多对多，经 knowledge_group_bases 关联表）
    # 注意：接口内一律显式查询/删除绑定行，不依赖异步关系懒加载
    bases: Mapped[list["KnowledgeGroupBase"]] = relationship(cascade="all, delete-orphan")


class KnowledgeGroupMember(Base):
    """M8: 责任岗组成员表（unique(group_id, user_id)）"""
    __tablename__ = "knowledge_group_members"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_groups.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    group: Mapped["KnowledgeGroup"] = relationship(back_populates="members")

    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_knowledge_group_member"),)


class KnowledgeGroupBase(Base):
    """责任岗-知识库绑定关系（多对多）

    - 责任岗的配置/管理权限由其绑定的知识库决定（kb_admin 及以上）
    - 密级条目的维护责任人组需明确归属知识库，用于租户可见性过滤
    """
    __tablename__ = "knowledge_group_bases"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_groups.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kb_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (UniqueConstraint("group_id", "kb_id", name="uq_knowledge_group_base"),)


class DocumentAccessToken(Base):
    """模块 A：机密/绝密文档临时访问令牌

    审批通过后生成，默认 30 分钟有效期；access_type=preview/download
    status: active / used / expired / revoked（M6：成员移除或条目密级变更时应用层吊销）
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
