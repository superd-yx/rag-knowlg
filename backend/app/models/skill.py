"""
技能市场模型

三表设计：
- SkillTemplate: 技能模板（系统预置 + 管理员自定义）
- Skill: 技能实例（用户从模板创建或自定义，skill_name 用于 /skill_name 命令调用）
- SkillExecution: 技能执行记录
- SkillRating: 技能评分（用户对技能的 1-5 星评分 + 评论）
"""
import uuid
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Text, Integer, Float, Boolean, DateTime, ForeignKey, func, Uuid, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base


class SkillTemplate(Base):
    """技能模板：系统预置 6 个 + 管理员自定义"""
    __tablename__ = "skill_templates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    icon: Mapped[str] = mapped_column(String(50), default="ToolOutlined", nullable=False)
    category: Mapped[str] = mapped_column(String(50), default="other", nullable=False, index=True)
    # JSON Schema 格式的参数定义
    parameter_schema: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # Jinja2 模板，支持 {{input_text}} {{params.xxx}} {{rag_context}}
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    # 结构化 prompt 配置（简单模式）：{role, task, output_format, constraints, examples}
    # 为空时使用 prompt_template（专业模式）；非空时由 prompt_assemble 拼装
    prompt_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # none/optional/required
    kb_binding_strategy: Mapped[str] = mapped_column(String(20), default="optional", nullable=False)
    enable_rag: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    enable_attachment: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # {"temperature":0.3, "max_tokens":2048, "system_prompt":"..."}
    llm_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output_format: Mapped[str] = mapped_column(String(20), default="markdown", nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)
    version: Mapped[str] = mapped_column(String(20), default="1.0", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="published", nullable=False)
    usage_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    skills: Mapped[list["Skill"]] = relationship(back_populates="template")


class Skill(Base):
    """技能实例：用户从模板创建或自定义，skill_name 用于 /skill_name 命令调用"""
    __tablename__ = "skills"
    __table_args__ = (
        UniqueConstraint("tenant_id", "skill_name", name="uq_skills_tenant_skill_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # 调用名，用于 /skill_name，同租户唯一
    skill_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    icon: Mapped[str] = mapped_column(String(50), default="ToolOutlined", nullable=False)
    category: Mapped[str] = mapped_column(String(50), default="other", nullable=False, index=True)

    template_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("skill_templates.id", ondelete="SET NULL"), nullable=True)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    # 结构化 prompt 配置（简单模式）：{role, task, output_format, constraints, examples}
    # 为空时使用 prompt_template（专业模式）；非空时由 prompt_assemble 拼装
    prompt_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    parameter_schema: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    # 绑定的知识库 ID 列表 ["uuid1","uuid2"]
    kb_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    # 绑定的数据源 ID 列表 ["uuid1","uuid2"]（Agent 数据源）
    data_source_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    enable_rag: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    enable_attachment: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    llm_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output_format: Mapped[str] = mapped_column(String(20), default="markdown", nullable=False)

    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)
    # private/shared/marketplace
    visibility: Mapped[str] = mapped_column(String(20), default="private", nullable=False)
    version: Mapped[str] = mapped_column(String(20), default="1.0", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="published", nullable=False)
    usage_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rating_avg: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rating_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    template: Mapped["SkillTemplate"] = relationship(back_populates="skills")
    executions: Mapped[list["SkillExecution"]] = relationship(back_populates="skill", cascade="all, delete-orphan")
    members: Mapped[list["SkillMember"]] = relationship(back_populates="skill", cascade="all, delete-orphan")


class SkillMember(Base):
    """技能成员权限：owner / 全局 admin 之外，为指定用户授予 read/modify/execute 角色

    role 取值：
    - read:    只读（可查看，不可修改、不可执行）
    - modify:  可修改配置（隐含 execute）
    - execute: 可执行（不含修改）
    """
    __tablename__ = "skill_members"
    __table_args__ = (
        UniqueConstraint("skill_id", "user_id", name="uq_skill_member"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    skill_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), default="execute", nullable=False)  # read|modify|execute
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    skill: Mapped["Skill"] = relationship(back_populates="members")


class SkillExecution(Base):
    """技能执行记录"""
    __tablename__ = "skill_executions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    skill_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True)
    message_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True)

    input_text: Mapped[str] = mapped_column(Text, nullable=True)
    input_params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    rendered_prompt: Mapped[str] = mapped_column(Text, nullable=True)
    output_text: Mapped[str] = mapped_column(Text, nullable=True)
    # running/success/failed
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str] = mapped_column(Text, nullable=True)
    llm_tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    skill: Mapped["Skill"] = relationship(back_populates="executions")


class SkillRating(Base):
    """技能评分：用户对技能的 1-5 星评分 + 评论（同一用户对同一技能仅一条记录）"""
    __tablename__ = "skill_ratings"
    __table_args__ = (
        UniqueConstraint("skill_id", "user_id", name="uq_skill_user_rating"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    skill_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    score: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-5
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class SkillFavorite(Base):
    """技能收藏：用户收藏技能（同一用户对同一技能仅一条记录）"""
    __tablename__ = "skill_favorites"
    __table_args__ = (
        UniqueConstraint("skill_id", "user_id", name="uq_skill_user_favorite"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    skill_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SkillVersion(Base):
    """技能版本快照：记录技能配置变更历史，支持版本回滚"""
    __tablename__ = "skill_versions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    skill_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("skills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 快照字段
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=True)
    prompt_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    parameter_schema: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    llm_config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output_format: Mapped[str] = mapped_column(String(20), default="markdown", nullable=False)
    # 变更信息
    changed_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    change_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
