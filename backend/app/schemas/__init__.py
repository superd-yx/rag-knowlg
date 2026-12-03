"""
Pydantic 请求/响应模式
"""
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer


def to_utc_iso(v: datetime | None) -> str | None:
    """把 datetime 序列化为带 +00:00 后缀的 ISO 8601 字符串。

    数据库 DateTime 列存 UTC 但无时区信息，这里显式补 UTC 时区标记，
    保证 API 响应里所有 datetime 字段统一形如 `2026-07-26T08:42:58.085723+00:00`。
    已带时区的 datetime 保留原时区输出。
    """
    if v is None:
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=UTC)
    return v.isoformat()


class UTCSchema(BaseModel):
    """所有 API 响应 schema 的基类。

    - `from_attributes=True` 允许从 ORM 模型直接构造
    - `@field_serializer('*')` 自动把声明为 datetime 的字段序列化为带 +00:00 后缀的 ISO 字符串
    """
    model_config = ConfigDict(from_attributes=True)

    @field_serializer('*')
    def _serialize_utc(self, value: Any) -> Any:
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=UTC).isoformat()
            return value.isoformat()
        return value


# ========== 认证 ==========
class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=8, max_length=100)  # S-9: 密码最小长度提升
    email: str | None = None
    role: str = Field(default="viewer")
    display_name: str | None = None
    employee_no: str | None = None
    tenant_id: UUID | None = None  # 创建用户时可选指定所属租户


class UserLogin(BaseModel):
    username: str
    password: str
    # Task 17: 认证类型, local=本地账号 (默认), ldap=AD 域账号
    auth_type: str | None = "local"


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: dict


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class UserResponse(UTCSchema):
    id: UUID
    username: str
    email: str | None
    role: str
    status: str
    display_name: str | None = None
    avatar: str | None = None
    created_at: datetime


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=8, max_length=100)  # S-9: 密码最小长度提升


class UpdateProfileRequest(BaseModel):
    display_name: str | None = None
    email: str | None = None
    phone: str | None = None
    department: str | None = None
    position: str | None = None


# ========== Task 15: MFA ==========
class MFAVerifyRequest(BaseModel):
    """Task 15: MFA 启用/禁用时的 TOTP 码验证请求"""
    code: str = Field(..., min_length=6, max_length=6, description="6 位 TOTP 验证码")


class MFALoginRequest(BaseModel):
    """Task 15: MFA 二步登录请求 (mfa_token + totp_code)"""
    mfa_token: str
    totp_code: str = Field(..., min_length=6, max_length=6)


# ========== Task 16: SSO ==========
class SSOCallbackRequest(BaseModel):
    """Task 16: SAML ACS 回调请求 (POST, IdP 提交 SAMLResponse)"""
    SAMLResponse: str
    RelayState: str | None = None


# ========== 知识库 ==========
class KnowledgeBaseCreate(BaseModel):
    name: str = Field(..., max_length=200)
    description: str | None = None
    category: str | None = None
    chunk_strategy: str = "default"
    embedding_model: str = "BGE-M3"
    # 模块 A：KB 创建时可指定默认密级
    default_classification: str | None = "internal"
    # M1: 密级上限，默认取 default_classification（未显式指定时由后端填充）
    max_classification: str | None = None
    # 所属部门（可选）；传 null/不传表示未分配部门
    department_id: str | None = None


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    category: str | None = None
    chunk_strategy: str | None = None
    status: str | None = None
    # 模块 A：KB 策略开关，仅 kb_admin / super_admin 可修改
    default_classification: str | None = None
    # M1: 密级上限，仅 kb_admin / super_admin 可修改；下调前须先处理更高密级条目
    max_classification: str | None = None
    allow_confidential_preview: bool | None = None
    allow_confidential_download: bool | None = None
    allow_secret_preview: bool | None = None
    allow_secret_download: bool | None = None
    # 所属部门：传 null 表示清空（与「未传」通过 exclude_unset 区分）
    department_id: str | None = None


class KnowledgeBaseResponse(UTCSchema):
    id: UUID
    name: str
    description: str | None
    category: str | None
    chunk_strategy: str
    status: str
    doc_count: int
    chunk_count: int
    default_classification: str = "internal"
    # M1: 密级上限
    max_classification: str = "internal"
    allow_confidential_preview: bool = False
    allow_confidential_download: bool = False
    allow_secret_preview: bool = False
    allow_secret_download: bool = False
    # M2: 审批策略（双人复核）
    approver_source: str = "kb_admins"
    approver_group_id: UUID | None = None
    secret_required_approvals: int = 2
    # M8: 库级复核周期覆盖（天，可空）
    review_interval_days: int | None = None
    # 所属部门 id 与部门名（无部门时均为 null）
    department_id: UUID | None = None
    department_name: str | None = None
    created_by_name: str | None = None
    created_at: datetime


# M8: 维护责任人组（责任岗）schema
class KnowledgeGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200, description="责任岗名称")
    description: str | None = Field(default=None, max_length=1000)
    parent_group_id: UUID | None = None
    member_ids: list[UUID] = Field(default_factory=list, description="组成员 user_id 列表（可空，创建后单独管理）")
    kb_ids: list[UUID] = Field(default_factory=list, description="所属知识库 id 列表，至少一个")


class KnowledgeGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    parent_group_id: UUID | None = None
    member_ids: list[UUID] | None = Field(default=None, description="为空表示不修改成员；传列表则全量重设")
    kb_ids: list[UUID] | None = Field(default=None, description="为空表示不修改绑定；传列表则全量重设")


class KnowledgeGroupResponse(UTCSchema):
    id: UUID
    name: str
    description: str | None
    parent_group_id: UUID | None
    created_at: datetime
    member_count: int = 0
    members: list[dict] = Field(default_factory=list, description="[{user_id, username, display_name}]")
    kb_ids: list[UUID] = Field(default_factory=list)
    kb_names: list[str] = Field(default_factory=list)
    can_manage: bool = False


class ItemReviewRequest(BaseModel):
    """M8: 条目复核动作——valid(通过，刷新 next_review_at) / needs_update(标记待编辑) / classification_change(走密级变更审批)"""
    action: str = Field(..., pattern="^(valid|needs_update|classification_change)$")
    target_classification: str | None = Field(default=None, description="classification_change 时的目标密级")
    comment: str | None = Field(default=None, max_length=500)


class KnowledgeItemCreate(BaseModel):
    kb_id: UUID
    title: str = Field(..., max_length=500)
    content: str | None = None
    content_type: str | None = None
    tags: list[str] = []
    extra_meta: dict = {}
    # 模块 A：条目密级，默认 None 时由后端取 KB.default_classification
    classification: str | None = None
    # P0-02: 知识生命周期（可选）：生效时间/失效时间，UTC；None 表示不限制
    effective_at: datetime | None = None
    expire_at: datetime | None = None
    # M8: 维护责任人组（confidential/secret 密级条目必填，否则 400）
    owner_group_id: UUID | None = None
    # M8: 复核周期（天，可选）；为空时取 KB.review_interval_days → 全局 REVIEW_INTERVAL_DAYS
    review_interval_days: int | None = Field(default=None, ge=1, le=3650)


class KnowledgeItemUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    tags: list[str] | None = None
    extra_meta: dict | None = None
    change_reason: str | None = Field(default=None, max_length=500)
    # 模块 A：允许更新密级
    classification: str | None = None
    # P0-02: 允许更新效期；显式传 null 表示清除限制
    effective_at: datetime | None = None
    expire_at: datetime | None = None
    # M8: 责任岗 / 复核周期可更新（owner_group_id 变更需责任岗管理权限，复核周期由责任人配置）
    owner_group_id: UUID | None = None
    review_interval_days: int | None = Field(default=None, ge=1, le=3650)


class KnowledgeItemResponse(UTCSchema):
    id: UUID
    kb_id: UUID
    title: str
    content: str | None
    content_type: str | None
    file_type: str | None
    file_size: int | None
    tags: list[Any]
    status: str
    version: int
    classification: str = "internal"
    # P0-02: 生命周期字段随列表/详情返回
    effective_at: datetime | None = None
    expire_at: datetime | None = None
    # M8: 责任岗与复核状态（needs_review 标记供前端展示复核状态列）
    owner_group_id: UUID | None = None
    review_interval_days: int | None = None
    next_review_at: datetime | None = None
    needs_review: bool = False
    created_by_name: str | None = None
    updated_by_name: str | None = None
    approved_by_name: str | None = None
    created_at: datetime
    updated_at: datetime | None = None


# 模块 A：KB 成员管理 schema
class KnowledgeBaseMemberCreate(BaseModel):
    user_id: UUID
    role: str = Field("kb_viewer", pattern="^(kb_admin|kb_editor|kb_viewer)$")


class KnowledgeBaseMemberUpdate(BaseModel):
    role: str = Field(..., pattern="^(kb_admin|kb_editor|kb_viewer)$")


class KnowledgeBaseMemberResponse(UTCSchema):
    id: UUID
    kb_id: UUID
    user_id: UUID
    role: str
    granted_at: datetime | None = None
    granted_by: UUID | None = None
    username: str | None = None
    display_name: str | None = None


# 模块 A：文档访问审批请求 schema
class DocumentAccessRequest(BaseModel):
    """模块 A/M8: 文档访问/编辑权限审批请求

    access_type: preview(预览)/download(下载)/edit(编辑授权，审批通过后写成员 kb_editor + expires_at)
    reason / duration_days 仅 edit 使用；duration_days 为空时取全局配置 EDIT_GRANT_DAYS。
    """
    access_type: str = Field(..., pattern="^(preview|download|edit)$")
    reason: str | None = Field(default=None, max_length=500, description="申请原因（edit 必填）")
    duration_days: int | None = Field(default=None, ge=1, le=365, description="授权时长（天，edit 使用）")


class KnowledgeVersionResponse(UTCSchema):
    """知识条目历史版本快照"""
    id: UUID | None = None
    item_id: UUID
    version: int
    title: str | None = None
    content: str | None = None
    tags: list[Any] = []
    changed_by: UUID | None = None
    changed_by_name: str | None = None
    changed_by_employee_no: str | None = None
    change_reason: str | None = None
    created_at: datetime


class QAPairResponse(UTCSchema):
    id: UUID
    knowledge_id: UUID
    question: str
    answer: str
    qa_type: str | None
    quality_score: float | None
    status: str
    ask_count: int = 0
    approval_request_id: UUID | None = None
    created_at: datetime
    # 治理整改 Task 9：QA 时效与生命周期（可空，迁移 0075 后存在）
    effective_at: datetime | None = None
    expire_at: datetime | None = None
    review_interval_days: int | None = None
    next_review_at: datetime | None = None
    lifecycle_stage: str | None = None
    review_status: str | None = None
    # 治理整改 Task 7：QA 来源补名称（关联知识条目标题/知识库/来源批次）
    knowledge_title: str | None = None
    kb_id: UUID | None = None
    source_run_id: str | None = None


class QAPairCreate(BaseModel):
    knowledge_id: UUID
    question: str
    answer: str
    qa_type: str | None = None


class QAPairBatchImport(BaseModel):
    knowledge_id: UUID
    pairs: list[QAPairCreate]


class QAPairUpdate(BaseModel):
    """问答对编辑入参

    仅允许编辑内容字段（question/answer/qa_type）。status 为内部流程状态
    （审批/治理），不允许通过公开编辑接口直接改动，故已从该 schema 移除，
    封堵通过 PUT /qa-pairs/{qa_id} 直改状态的旁路后门。
    """
    question: str | None = None
    answer: str | None = None
    qa_type: str | None = None


# ========== 治理整改 Task 11：续期（双线共用入参） ==========
class RenewRequest(BaseModel):
    """续期入参（文档 PUT /knowledge/items/{item_id}/renew 与 QA PUT /qa-pairs/{qa_id}/renew 共用）

    - new_expire_at: 新的失效时间（必填，须晚于当前时间，否则拒绝）
    - reason: 续期原因（必填，写审计 lifecycle_renew 含 before/after/reason）
    - effective_at: 可选生效时间；缺省沿用当前 effective_at
    - review_interval_days: 可选重置复核周期；提供则按 KB 规则/默认刷新 next_review_at
    """
    new_expire_at: datetime
    reason: str = Field(default="", max_length=500)
    effective_at: datetime | None = None
    review_interval_days: int | None = Field(default=None, ge=1, le=3650)


# ========== 对话 ==========
class ChatSessionCreate(BaseModel):
    title: str | None = None


class ChatSessionUpdate(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)


class ChatMessageRequest(BaseModel):
    content: str
    attachment_ids: list[str] = []
    # 兼容旧前端的 attachments 字段（纯文本列表，已 deprecated）
    attachments: list[str] = []
    # 引用历史消息继续提问：被引用消息的内容+附件作为额外上下文段送入 LLM
    quoted_message_id: str | None = None
    # 新增：前端 UI 技能选择器传入（优先于 /skill_name 文本解析）
    skill_id: str | None = None
    # 新增：用户通过 # 引用的知识条目 ID 列表
    knowledge_item_ids: list[str] = []
    # 新增：Agent 模板 ID，携带时走 Agent 执行路径
    agent_template_id: str | None = None


class ChatMessageResponse(UTCSchema):
    id: UUID
    session_id: UUID
    role: str
    content: str
    sources: list[Any]
    attachments: list[Any] = []
    intent: str | None
    tokens_used: int | None
    latency_ms: int | None
    # P0-03/P1-08: 推理链与活数据结果（历史会话加载时保留，供前端证据链/数据块展示）
    chain_trace: Any = None
    data_result: Any = None
    created_at: datetime


class ChatSessionResponse(UTCSchema):
    id: UUID
    title: str | None
    status: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ChatFeedbackCreate(BaseModel):
    message_id: UUID
    rating: int | None = Field(None, ge=1, le=5)
    is_helpful: bool | None = None
    correction: str | None = None
    comment: str | None = None


class HotQuestionResponse(BaseModel):
    id: UUID
    question: str
    category: str | None = None
    sort_order: int = 0

    class Config:
        from_attributes = True


# ========== 对话链路追踪 ==========
class ChatTraceResponse(UTCSchema):
    """对话链路追踪单节点响应"""
    id: UUID
    trace_id: UUID
    session_id: UUID
    message_id: UUID | None = None
    node_name: str
    node_label: str
    node_order: int
    status: str
    duration_ms: int | None = None
    error_message: str | None = None
    node_metadata: dict | None = None
    created_at: datetime


# ========== 审批 ==========
class ApprovalRequestResponse(UTCSchema):
    id: UUID
    workflow_id: UUID
    knowledge_id: UUID
    submitter_id: UUID
    status: str
    current_step: int
    submitter_name: str | None = None
    knowledge_title: str | None = None
    current_step_name: str | None = None
    request_type: str = "knowledge_item"
    qa_count: int | None = None
    created_at: datetime
    updated_at: datetime


class ApprovalActionRequest(BaseModel):
    comment: str | None = None


# ========== 通用 ==========
class PaginatedResponse(BaseModel):
    items: list[Any]
    total: int
    page: int
    page_size: int
    total_pages: int


class ApiResponse(BaseModel):
    success: bool = True
    message: str = "ok"
    data: Any = None


# ========== 技能市场 ==========
class SkillTemplateCreate(BaseModel):
    name: str = Field(..., max_length=100, description="模板唯一标识名（英文）")
    display_name: str = Field(..., max_length=200)
    description: str | None = None
    icon: str = Field(default="ToolOutlined", max_length=50)
    category: str = Field(default="other", max_length=50)
    parameter_schema: dict = Field(default_factory=dict)
    prompt_template: str
    prompt_config: dict = Field(default_factory=dict, description="结构化 prompt 配置（简单模式），为空时使用 prompt_template")
    kb_binding_strategy: str = Field(default="optional", max_length=20)
    enable_rag: bool = True
    enable_attachment: bool = True
    llm_config: dict = Field(default_factory=dict)
    output_format: str = Field(default="markdown", max_length=20)


class SkillTemplateResponse(UTCSchema):
    id: UUID
    name: str
    display_name: str
    description: str | None
    icon: str
    category: str
    parameter_schema: dict
    prompt_template: str
    prompt_config: dict
    kb_binding_strategy: str
    enable_rag: bool
    enable_attachment: bool
    llm_config: dict
    output_format: str
    is_system: bool
    author_id: UUID | None
    tenant_id: UUID | None
    version: str
    status: str
    usage_count: int
    created_at: datetime
    updated_at: datetime


class SkillCreate(BaseModel):
    """创建自定义技能"""
    skill_name: str = Field(..., max_length=100, description="调用名，用于 /skill_name 命令")
    display_name: str = Field(..., max_length=200)
    description: str | None = None
    icon: str = Field(default="ToolOutlined", max_length=50)
    category: str = Field(default="other", max_length=50)
    prompt_template: str
    prompt_config: dict = Field(default_factory=dict, description="结构化 prompt 配置（简单模式），为空时使用 prompt_template")
    parameter_schema: dict = Field(default_factory=dict)
    kb_ids: list[str] = Field(default_factory=list)
    data_source_ids: list[str] = Field(default_factory=list, description="绑定的数据源 ID 列表（Agent 数据源）")
    enable_rag: bool = True
    enable_attachment: bool = True
    llm_config: dict = Field(default_factory=dict)
    output_format: str = Field(default="markdown", max_length=20)
    visibility: str = Field(default="private", max_length=20)


class SkillFromTemplateCreate(BaseModel):
    """从模板创建技能"""
    skill_name: str = Field(..., max_length=100, description="调用名，用于 /skill_name 命令")
    kb_ids: list[str] = Field(default_factory=list, description="绑定的知识库 ID 列表")
    prompt_template: str | None = None  # 可选覆盖模板 prompt
    prompt_config: dict | None = None  # 可选覆盖模板 prompt_config
    llm_config: dict | None = None  # 可选覆盖 LLM 配置
    visibility: str = Field(default="private", max_length=20)


class SkillUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    icon: str | None = Field(default=None, max_length=50)
    prompt_template: str | None = None
    prompt_config: dict | None = None
    parameter_schema: dict | None = None
    kb_ids: list[str] | None = None
    data_source_ids: list[str] | None = None
    enable_rag: bool | None = None
    enable_attachment: bool | None = None
    llm_config: dict | None = None
    output_format: str | None = Field(default=None, max_length=20)
    visibility: str | None = Field(default=None, max_length=20)
    status: str | None = Field(default=None, max_length=20)


class SkillResponse(UTCSchema):
    id: UUID
    skill_name: str
    display_name: str
    description: str | None
    icon: str
    category: str
    template_id: UUID | None
    prompt_template: str
    prompt_config: dict
    parameter_schema: dict
    kb_ids: list
    data_source_ids: list
    enable_rag: bool
    enable_attachment: bool
    llm_config: dict
    output_format: str
    owner_id: UUID
    tenant_id: UUID | None
    visibility: str
    version: str
    status: str
    usage_count: int
    rating_avg: float
    rating_count: int
    created_at: datetime
    updated_at: datetime


class SkillExecuteRequest(BaseModel):
    """直接执行技能（非对话路径）"""
    input_text: str
    input_params: dict = Field(default_factory=dict)


# ========== 技能智能生成 ==========
class SkillGenerateRequest(BaseModel):
    """根据业务需求生成技能草稿（一次性生成，不落库）"""
    requirement: str = Field(..., min_length=2, max_length=2000, description="业务需求描述")
    kb_ids: list[str] = Field(default_factory=list, description="候选绑定知识库ID（供生成感知）")


class SkillGenerateResponse(BaseModel):
    """技能生成结果（供预览，落库由 POST /skill 完成）"""
    skill: dict
    fallback: bool = False
    message: str | None = None


class SkillExecutionResponse(UTCSchema):
    id: UUID
    skill_id: UUID
    user_id: UUID
    session_id: UUID | None
    message_id: UUID | None
    input_text: str | None
    input_params: dict
    rendered_prompt: str | None
    output_text: str | None
    status: str
    duration_ms: int | None
    error_message: str | None
    llm_tokens_used: int
    created_at: datetime


# ========== 技能评分 ==========
class SkillRatingRequest(BaseModel):
    """技能评分请求（1-5 星 + 评论）"""
    score: int = Field(..., ge=1, le=5, description="评分 1-5")
    comment: str | None = None


class SkillRatingResponse(BaseModel):
    """技能评分响应（更新后的总体评分）"""
    rating_avg: float
    rating_count: int


class SkillUserRatingResponse(BaseModel):
    """当前用户对技能的评分（查询响应）"""
    score: int | None = None
    comment: str | None = None
    rating_avg: float
    rating_count: int


# ========== 技能版本历史 ==========
class SkillVersionResponse(UTCSchema):
    """技能版本快照响应"""
    id: UUID
    skill_id: UUID
    version: int
    display_name: str
    description: str | None
    prompt_template: str | None
    prompt_config: dict
    parameter_schema: dict
    llm_config: dict
    output_format: str
    changed_by: UUID | None
    changed_by_name: str | None = None
    change_reason: str | None
    created_at: datetime


class SkillVersionRollbackRequest(BaseModel):
    """回滚到指定版本"""
    target_version_id: UUID


# ========== Agent ==========
class AgentTemplateCreate(BaseModel):
    name: str = Field(..., max_length=100, description="Agent 模板唯一标识名")
    display_name: str = Field(..., max_length=200)
    description: str | None = None
    icon: str = Field(default="RobotOutlined", max_length=50)
    allowed_skill_ids: list[str] = Field(default_factory=list)
    allowed_tool_types: list[str] = Field(default_factory=list)
    # Agent 报告生成：数据源 / docx 模板
    data_source_ids: list[str] = Field(default_factory=list)
    docx_template_ids: list[str] = Field(default_factory=list)
    enable_rag: bool = True
    enable_memory: bool = True
    task_type: str | None = None
    plan_template: dict = Field(default_factory=dict)
    max_steps: int = Field(default=5, ge=1, le=20)
    max_duration_ms: int = Field(default=60000, ge=1000, le=600000)
    llm_config: dict = Field(default_factory=dict)
    system_prompt: str | None = None
    visibility: str = Field(default="private", max_length=20)
    # 定时调度配置：{"type": daily|weekly|monthly|none, "time": "00:00", "weekday": 0-6, "day_of_month": 1-31, "enabled": bool}
    schedule: dict = Field(default_factory=dict)


class AgentTemplateUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    icon: str | None = Field(default=None, max_length=50)
    allowed_skill_ids: list[str] | None = None
    allowed_tool_types: list[str] | None = None
    data_source_ids: list[str] | None = None
    docx_template_ids: list[str] | None = None
    enable_rag: bool | None = None
    enable_memory: bool | None = None
    task_type: str | None = None
    plan_template: dict | None = None
    max_steps: int | None = Field(default=None, ge=1, le=20)
    max_duration_ms: int | None = Field(default=None, ge=1000, le=600000)
    llm_config: dict | None = None
    system_prompt: str | None = None
    visibility: str | None = Field(default=None, max_length=20)
    status: str | None = Field(default=None, max_length=20)
    schedule: dict | None = None
    is_template: bool | None = None


class AgentTemplateResponse(UTCSchema):
    id: UUID
    name: str
    display_name: str
    description: str | None
    icon: str
    allowed_skill_ids: list
    allowed_tool_types: list
    data_source_ids: list = Field(default_factory=list)
    docx_template_ids: list = Field(default_factory=list)
    enable_rag: bool
    enable_memory: bool
    task_type: str | None
    plan_template: dict
    max_steps: int
    max_duration_ms: int
    schedule: dict = Field(default_factory=dict)
    llm_config: dict
    system_prompt: str | None
    is_system: bool
    owner_id: UUID | None
    tenant_id: UUID | None
    visibility: str
    status: str
    version: str
    usage_count: int
    rating_avg: float = 0.0
    rating_count: int = 0
    is_template: bool = False
    created_at: datetime
    updated_at: datetime
    # ==== 高保真整改新增：卡片展示聚合字段（列表接口填充）====
    is_paused: bool = False
    is_favorited: bool = False
    task_type_label: str | None = None
    last_run_at: datetime | None = None
    run_count: int = 0
    success_count: int = 0
    success_rate: float = 0.0
    latest_status: str | None = None          # running | idle（来自最近会话）
    recent_steps: list[dict] = Field(default_factory=list)  # [{step_name,status}...] 最近一次会话步骤
    data_source_names: list[str] = Field(default_factory=list)


class AgentRatingRequest(BaseModel):
    """Agent 评分请求（1-5 星 + 评论）"""
    score: int = Field(..., ge=1, le=5, description="评分 1-5")
    comment: str | None = None


class AgentRatingResponse(BaseModel):
    """Agent 评分响应（更新后的总体评分）"""
    rating_avg: float
    rating_count: int


class AgentUserRatingResponse(BaseModel):
    """当前用户对 Agent 的评分（查询响应）"""
    score: int | None = None
    comment: str | None = None
    rating_avg: float
    rating_count: int


class AgentExecuteRequest(BaseModel):
    agent_template_id: str | None = None
    input_text: str
    chat_session_id: str | None = None
    knowledge_item_ids: list[str] = Field(default_factory=list)
    attachment_ids: list[str] = Field(default_factory=list)


# ==================== Agent 成员权限 ====================

class AgentMemberCreate(BaseModel):
    user_id: str = Field(..., description="被授权用户 ID")
    role: str = Field(default="execute", pattern="^(read|modify|execute)$")


class AgentMemberResponse(UTCSchema):
    id: UUID
    agent_template_id: UUID
    user_id: UUID
    role: str
    created_at: datetime
    # 用户信息（由列表接口关联 User 表填充，供前端展示姓名/工号）
    username: str | None = None
    display_name: str | None = None
    employee_no: str | None = None


class AgentDataSourceMemberCreate(BaseModel):
    user_id: str = Field(..., description="被授权用户 ID")
    role: str = Field(default="execute", pattern="^(read|execute)$")


class AgentDataSourceMemberResponse(UTCSchema):
    id: UUID
    data_source_id: UUID
    user_id: UUID
    role: str
    created_at: datetime
    # 用户信息（由列表接口关联 User 表填充，供前端展示姓名/工号）
    username: str | None = None
    display_name: str | None = None
    employee_no: str | None = None


class SkillMemberCreate(BaseModel):
    user_id: str = Field(..., description="被授权用户 ID")
    role: str = Field(default="execute", pattern="^(read|modify|execute)$")


class SkillMemberResponse(UTCSchema):
    id: UUID
    skill_id: UUID
    user_id: UUID
    role: str
    created_at: datetime
    # 用户信息（由列表接口关联 User 表填充，供前端展示姓名/工号）
    username: str | None = None
    display_name: str | None = None
    employee_no: str | None = None


# ==================== Agent 任务类型注册表 ====================

class AgentTaskTypeCreate(BaseModel):
    value: str = Field(..., max_length=50, description="任务类型标识（唯一）")
    label: str = Field(..., max_length=100, description="展示名称")
    description: str | None = None


class AgentTaskTypeUpdate(BaseModel):
    label: str | None = Field(default=None, max_length=100)
    description: str | None = None
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class AgentTaskTypeResponse(UTCSchema):
    id: UUID
    value: str
    label: str
    description: str | None
    is_system: bool
    created_by: UUID | None
    status: str
    created_at: datetime


class AgentSessionResponse(UTCSchema):
    id: UUID
    chat_session_id: UUID | None
    user_id: UUID
    agent_template_id: UUID | None
    name: str
    description: str | None
    status: str
    task_type: str | None
    input_text: str | None
    plan: dict
    current_step: int
    final_output: str | None
    report_artifact_id: UUID | None = None
    total_duration_ms: int | None
    total_tokens: int
    tool_call_count: int
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    # 触发方式：定时 | API | 手动
    trigger: str | None = None


class AgentStepResponse(UTCSchema):
    id: UUID
    agent_session_id: UUID
    step_index: int
    step_name: str | None
    tool_type: str | None
    skill_id: UUID | None
    input_text: str | None
    input_params: dict
    output_text: str | None
    output_structured: dict | None
    status: str
    duration_ms: int | None
    tokens_used: int
    error_message: str | None
    depends_on: list | None
    created_at: datetime
    completed_at: datetime | None


class AgentSessionDetailResponse(AgentSessionResponse):
    steps: list[AgentStepResponse] = Field(default_factory=list)


# ========== Agent 自动编排 ==========
class AutoPlanRequest(BaseModel):
    """Agent 自动编排请求：用户需求 + 可用技能列表"""
    requirement: str = Field(..., description="用户需求描述")
    available_skills: list = Field(default_factory=list, description="可用技能列表 [{id, name, description}]")


class AutoPlanResponse(BaseModel):
    """Agent 自动编排响应：步骤列表 + 系统提示词 + 任务类型"""
    steps: list
    system_prompt: str
    task_type: str


# ========== Agent 数据源 ==========
class AgentDataSourceCreate(BaseModel):
    name: str = Field(..., max_length=100, description="数据源唯一标识名")
    display_name: str = Field(..., max_length=200)
    description: str | None = None
    source_type: str = Field(..., pattern="^(postgres|http_api|mysql|orm|oracle|mongodb|elasticsearch|hdfs)$")
    config: dict = Field(default_factory=dict)
    status: str = Field(default="active", max_length=20)


class AgentDataSourceUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    config: dict | None = None
    status: str | None = Field(default=None, max_length=20)


class AgentDataSourceResponse(UTCSchema):
    id: UUID
    name: str
    display_name: str
    description: str | None
    source_type: str
    config: dict
    owner_id: UUID | None
    tenant_id: UUID | None
    status: str
    created_at: datetime
    updated_at: datetime


class AgentDataSourceTestRequest(BaseModel):
    """数据源试运行：可选覆盖运行时上下文（user/session）"""
    inject: dict = Field(default_factory=dict, description="运行时注入 {{user.*}} / {{session.*}} 参数覆盖")


class AgentDataSourceTestConfigRequest(BaseModel):
    """按配置试运行（不落库）：给定 source_type + config 直接验证连通性"""
    source_type: str = Field(..., pattern="^(postgres|http_api|mysql|orm|oracle|mongodb|elasticsearch|hdfs)$")
    config: dict = Field(default_factory=dict)
    inject: dict = Field(default_factory=dict, description="运行时注入 {{user.*}} / {{session.*}} 参数覆盖")


class AgentDataSourceTestResponse(BaseModel):
    success: bool
    columns: list = Field(default_factory=list)
    rows: list = Field(default_factory=list)
    row_count: int = 0
    elapsed_ms: int = 0
    error: str | None = None


# ========== Agent docx 模板 ==========
class AgentDocxTemplateResponse(UTCSchema):
    id: UUID
    name: str
    display_name: str
    description: str | None
    file_path: str | None = None
    version: str
    owner_id: UUID | None
    tenant_id: UUID | None
    status: str
    created_at: datetime
    updated_at: datetime


# ========== Agent 报告产物 ==========
class AgentReportArtifactResponse(UTCSchema):
    id: UUID
    agent_session_id: UUID | None
    filename: str
    file_size: int
    mime_type: str
    template_id: UUID | None
    created_by: UUID | None
    created_at: datetime


# ========== Agent 执行历史对比 ==========
class AgentSessionCompareRequest(BaseModel):
    """Agent 执行历史对比请求"""
    session_id_1: UUID
    session_id_2: UUID


class AgentStepCompareItem(BaseModel):
    """步骤对比项"""
    step_index: int
    step_name: str | None = None
    tool_type: str | None = None
    status_1: str | None = None
    status_2: str | None = None
    duration_ms_1: int | None = None
    duration_ms_2: int | None = None
    tokens_1: int = 0
    tokens_2: int = 0
    output_1: str | None = None
    output_2: str | None = None


class AgentSessionCompareResponse(BaseModel):
    """Agent 执行历史对比响应"""
    session_1: dict
    session_2: dict
    steps_diff: list[AgentStepCompareItem]
    summary: dict


# ========== P2-37: 事件管理 ==========

class IncidentCreateRequest(BaseModel):
    title: str = Field(..., max_length=200)
    description: str | None = None
    severity: str = Field(default="minor", pattern="^(critical|major|minor|warning)$")
    source: str | None = None
    affected_services: list[str] = Field(default_factory=list)
    assigned_to: UUID | None = None


class IncidentUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    description: str | None = None
    severity: str | None = Field(default=None, pattern="^(critical|major|minor|warning)$")
    status: str | None = Field(default=None, pattern="^(open|investigating|resolved|closed)$")
    affected_services: list[str] | None = None
    assigned_to: UUID | None = None
    root_cause: str | None = None
    resolution: str | None = None
    postmortem: str | None = None


class IncidentTimelineEntry(BaseModel):
    time: str
    action: str
    operator: str | None = None


class IncidentAddTimelineRequest(BaseModel):
    action: str = Field(..., max_length=500)


class IncidentResponse(UTCSchema):
    id: UUID
    title: str
    description: str | None
    severity: str
    status: str
    source: str | None
    affected_services: list
    timeline: list
    root_cause: str | None
    resolution: str | None
    postmortem: str | None
    reported_by: UUID | None
    assigned_to: UUID | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


# ========== P2-38: 自定义监控面板 ==========

class MonitorPanelCreateRequest(BaseModel):
    name: str = Field(..., max_length=100)
    layout: dict = Field(default_factory=dict)
    widgets: list = Field(default_factory=list)
    is_default: bool = False


class MonitorPanelUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    layout: dict | None = None
    widgets: list | None = None
    is_default: bool | None = None


class MonitorPanelResponse(UTCSchema):
    id: UUID
    name: str
    owner_id: UUID
    layout: dict
    widgets: list
    is_default: bool
    created_at: datetime
    updated_at: datetime
