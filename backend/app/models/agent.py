"""
Agent 模型 - Phase 1 MVP

三表设计：
- AgentTemplate: Agent 模板（系统预置 + 用户自定义）
- AgentSession: Agent 执行会话
- AgentStep: Agent 执行步骤记录
"""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class AgentTemplate(Base):
    """Agent 模板：定义 Agent 的能力范围、可用工具、规划配置"""
    __tablename__ = "agent_templates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon: Mapped[str] = mapped_column(String(50), default="RobotOutlined", nullable=False)

    # 工具配置
    allowed_skill_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    allowed_tool_types: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    # 数据源 / docx 模板（Agent 报告生成）
    data_source_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    docx_template_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    enable_rag: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    enable_memory: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # 规划配置
    task_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    plan_template: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    max_steps: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    max_duration_ms: Mapped[int] = mapped_column(Integer, default=60000, nullable=False)

    # 定时调度配置（{"type": daily|weekly|monthly|none, "time": "00:00",
    # weekday: 0=周一..6=周日, day_of_month: 1-31, enabled: bool}）
    schedule: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    # LLM 配置
    llm_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 权限
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)
    visibility: Mapped[str] = mapped_column(String(20), default="private", nullable=False)

    # 状态
    status: Mapped[str] = mapped_column(String(20), default="published", nullable=False)
    version: Mapped[str] = mapped_column(String(20), default="1.0", nullable=False)
    # 运行控制：暂停后定时调度跳过（不影响发布可见性）
    is_paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    usage_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rating_avg: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rating_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 编排模板市场：标记为编排模板，可在模板市场被其他用户浏览和复制
    is_template: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    sessions: Mapped[list["AgentSession"]] = relationship(back_populates="template")
    ratings: Mapped[list["AgentRating"]] = relationship(back_populates="template", cascade="all, delete-orphan")
    members: Mapped[list["AgentMember"]] = relationship(
        back_populates="template", cascade="all, delete-orphan"
    )
    favorites: Mapped[list["AgentFavorite"]] = relationship(
        back_populates="template", cascade="all, delete-orphan"
    )


class AgentSession(Base):
    """Agent 执行会话"""
    __tablename__ = "agent_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    chat_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False, index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)

    # Agent 配置
    agent_template_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("agent_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 执行状态
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    task_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    input_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 触发方式：定时 | API | 手动
    trigger: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # 计划与结果
    plan: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    current_step: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    final_output: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 生成的 docx 报告产物（AgentReportArtifact.id，可空）
    report_artifact_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    # 元数据
    total_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tool_call_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    template: Mapped[Optional["AgentTemplate"]] = relationship(back_populates="sessions")
    steps: Mapped[list["AgentStep"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="AgentStep.step_index"
    )


class AgentStep(Base):
    """Agent 执行步骤记录"""
    __tablename__ = "agent_steps"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    agent_session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    step_name: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # 工具调用
    tool_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    skill_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("skills.id", ondelete="SET NULL"), nullable=True)
    input_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    # 执行结果
    output_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_structured: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 依赖关系
    depends_on: Mapped[list | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    session: Mapped["AgentSession"] = relationship(back_populates="steps")


class AgentMember(Base):
    """Agent 成员权限：owner / 全局 admin 之外，为指定用户授予 read/modify/execute 角色

    role 取值：
    - read:    只读（可查看，不可修改、不可执行）
    - modify:  可修改配置（隐含 execute）
    - execute: 可执行（不含修改）
    """
    __tablename__ = "agent_members"
    __table_args__ = (
        UniqueConstraint("agent_template_id", "user_id", name="uq_agent_member"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    agent_template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("agent_templates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), default="execute", nullable=False)  # read|modify|execute
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    template: Mapped["AgentTemplate"] = relationship(back_populates="members")


class AgentTaskType(Base):
    """Agent 任务类型注册表：系统预置 + 用户自定义（前端下拉动态拉取）"""
    __tablename__ = "agent_task_types"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    value: Mapped[str] = mapped_column(String(50), nullable=False, unique=True, index=True)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|disabled
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AgentRating(Base):
    """Agent 评分：用户对 Agent 模板的 1-5 星评分 + 评论（同一用户对同一 Agent 仅一条记录）"""
    __tablename__ = "agent_ratings"
    __table_args__ = (
        UniqueConstraint("agent_template_id", "user_id", name="uq_agent_user_rating"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    agent_template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("agent_templates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    score: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-5
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    template: Mapped["AgentTemplate"] = relationship(back_populates="ratings")


class AgentDataSource(Base):
    """Agent 数据源配置：postgres | http_api | mysql | orm

    各类型 config 结构（见方案文档）：
    - postgres: {"sql": "...", "params": {...}, "max_rows": N}
    - http_api: {"url": "...", "method": "GET", "headers": {...},
                 "auth_type": "none|bearer|basic", "auth_config": {...},
                 "params": {}, "json_body": {}, "timeout": N, "result_path": "..."}
    - mysql:    {"dsn": "...", "sql": "...", "params": {...}, "max_rows": N, "timeout": N}
    - orm:      {"model": "KnowledgeItem", "query_spec": {...}}
    """
    __tablename__ = "agent_data_sources"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)  # postgres|http_api|mysql|orm
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    # 权限/状态
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|disabled

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class AgentDataSourceMember(Base):
    """数据源成员权限：数据源可执行访问的成员白名单。

    设计：数据源默认"租户内开放"；一旦添加成员，则只有 owner/全局管理员 +
    该白名单成员可调用（Agent 执行）。role: read | execute（execute 隐含访问能力）。
    """
    __tablename__ = "agent_data_sources_members"
    __table_args__ = (
        UniqueConstraint("data_source_id", "user_id", name="uq_data_source_member"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("agent_data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), default="execute", nullable=False)  # read|execute
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AgentDocxTemplate(Base):
    """Agent docx 报告模板（用户上传，含 docxtpl 占位符）"""
    __tablename__ = "agent_docx_templates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)  # data/uploads/docx_templates/{uuid}.docx
    version: Mapped[str] = mapped_column(String(20), default="1.0", nullable=False)

    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)  # active|disabled

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class AgentReportArtifact(Base):
    """Agent 生成的 docx 报告产物"""
    __tablename__ = "agent_report_artifacts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    agent_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)  # data/uploads/reports/{session_id}.docx
    filename: Mapped[str] = mapped_column(String(255), nullable=False)   # 下载文件名（含 .docx）
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("agent_docx_templates.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AgentFavorite(Base):
    """Agent 收藏：用户收藏的 Agent 模板（用于「我的收藏」Tab）"""
    __tablename__ = "agent_favorites"
    __table_args__ = (
        UniqueConstraint("agent_template_id", "user_id", name="uq_agent_favorite"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    agent_template_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("agent_templates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    template: Mapped["AgentTemplate"] = relationship(back_populates="favorites")


class AgentAction(Base):
    """P2-18 (Task 19) Agentic 行动记录：检索→生成→申请执行→审批→回写 闭环

    status 状态机：pending → approved → executed | failed
                    └── rejected
    - proposed_action: 行动建议文本（含目标/操作/预期结果）
    - executed_result: 执行结果摘要（回写内容/影响范围）
    - 全链路经 AuditLog 审计（action=agent.action.apply/approve/execute）
    """
    __tablename__ = "agent_actions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # v12 A-1：串联问答级审计（P0-04 QARecord），支撑"对话→审批→行动→回写"全链路追溯
    qa_record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("qa_records.id"), nullable=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False, index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_action: Mapped[str] = mapped_column(Text, nullable=False)
    action_type: Mapped[str] = mapped_column(String(30), default="knowledge_writeback", nullable=False)
    context: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    approver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    executed_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
