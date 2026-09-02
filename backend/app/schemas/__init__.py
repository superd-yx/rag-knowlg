"""
Pydantic 请求/响应模式
"""
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from typing import Optional, List, Any
from datetime import datetime, timezone
from uuid import UUID


def to_utc_iso(v: Optional[datetime]) -> Optional[str]:
    """把 datetime 序列化为带 +00:00 后缀的 ISO 8601 字符串。

    数据库 DateTime 列存 UTC 但无时区信息，这里显式补 UTC 时区标记，
    保证 API 响应里所有 datetime 字段统一形如 `2026-07-26T08:42:58.085723+00:00`。
    已带时区的 datetime 保留原时区输出。
    """
    if v is None:
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=timezone.utc)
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
                return value.replace(tzinfo=timezone.utc).isoformat()
            return value.isoformat()
        return value


# ========== 认证 ==========
class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=8, max_length=100)  # S-9: 密码最小长度提升
    email: Optional[str] = None
    role: str = Field(default="viewer")
    display_name: Optional[str] = None
    employee_no: Optional[str] = None
    tenant_id: Optional[UUID] = None  # 创建用户时可选指定所属租户


class UserLogin(BaseModel):
    username: str
    password: str
    # Task 17: 认证类型, local=本地账号 (默认), ldap=AD 域账号
    auth_type: Optional[str] = "local"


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
    email: Optional[str]
    role: str
    status: str
    display_name: Optional[str] = None
    avatar: Optional[str] = None
    created_at: datetime


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=8, max_length=100)  # S-9: 密码最小长度提升


class UpdateProfileRequest(BaseModel):
    display_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    department: Optional[str] = None
    position: Optional[str] = None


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
    RelayState: Optional[str] = None


# ========== 知识库 ==========
class KnowledgeBaseCreate(BaseModel):
    name: str = Field(..., max_length=200)
    description: Optional[str] = None
    category: Optional[str] = None
    chunk_strategy: str = "default"
    embedding_model: str = "BGE-M3"
    # 模块 A：KB 创建时可指定默认密级
    default_classification: Optional[str] = "internal"


class KnowledgeBaseUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    chunk_strategy: Optional[str] = None
    status: Optional[str] = None
    # 模块 A：KB 策略开关，仅 kb_admin / super_admin 可修改
    default_classification: Optional[str] = None
    allow_confidential_preview: Optional[bool] = None
    allow_confidential_download: Optional[bool] = None
    allow_secret_preview: Optional[bool] = None
    allow_secret_download: Optional[bool] = None


class KnowledgeBaseResponse(UTCSchema):
    id: UUID
    name: str
    description: Optional[str]
    category: Optional[str]
    chunk_strategy: str
    status: str
    doc_count: int
    chunk_count: int
    default_classification: str = "internal"
    allow_confidential_preview: bool = False
    allow_confidential_download: bool = False
    allow_secret_preview: bool = False
    allow_secret_download: bool = False
    created_by_name: Optional[str] = None
    created_at: datetime


class KnowledgeItemCreate(BaseModel):
    kb_id: UUID
    title: str = Field(..., max_length=500)
    content: Optional[str] = None
    content_type: Optional[str] = None
    tags: List[str] = []
    extra_meta: dict = {}
    # 模块 A：条目密级，默认 None 时由后端取 KB.default_classification
    classification: Optional[str] = None


class KnowledgeItemUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    tags: Optional[List[str]] = None
    extra_meta: Optional[dict] = None
    change_reason: Optional[str] = Field(default=None, max_length=500)
    # 模块 A：允许更新密级
    classification: Optional[str] = None


class KnowledgeItemResponse(UTCSchema):
    id: UUID
    kb_id: UUID
    title: str
    content: Optional[str]
    content_type: Optional[str]
    file_type: Optional[str]
    file_size: Optional[int]
    tags: List[Any]
    status: str
    version: int
    classification: str = "internal"
    created_by_name: Optional[str] = None
    updated_by_name: Optional[str] = None
    approved_by_name: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None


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
    granted_at: Optional[datetime] = None
    granted_by: Optional[UUID] = None
    username: Optional[str] = None
    display_name: Optional[str] = None


# 模块 A：文档访问审批请求 schema
class DocumentAccessRequest(BaseModel):
    access_type: str = Field(..., pattern="^(preview|download)$")


class KnowledgeVersionResponse(UTCSchema):
    """知识条目历史版本快照"""
    id: Optional[UUID] = None
    item_id: UUID
    version: int
    title: Optional[str] = None
    content: Optional[str] = None
    tags: List[Any] = []
    changed_by: Optional[UUID] = None
    changed_by_name: Optional[str] = None
    changed_by_employee_no: Optional[str] = None
    change_reason: Optional[str] = None
    created_at: datetime


class QAPairResponse(UTCSchema):
    id: UUID
    knowledge_id: UUID
    question: str
    answer: str
    qa_type: Optional[str]
    quality_score: Optional[float]
    status: str
    ask_count: int = 0
    approval_request_id: Optional[UUID] = None
    created_at: datetime


class QAPairCreate(BaseModel):
    knowledge_id: UUID
    question: str
    answer: str
    qa_type: Optional[str] = None


class QAPairBatchImport(BaseModel):
    knowledge_id: UUID
    pairs: List[QAPairCreate]


class QAPairUpdate(BaseModel):
    question: Optional[str] = None
    answer: Optional[str] = None
    qa_type: Optional[str] = None
    status: Optional[str] = None


# ========== 对话 ==========
class ChatSessionCreate(BaseModel):
    title: Optional[str] = None


class ChatSessionUpdate(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)


class ChatMessageRequest(BaseModel):
    content: str
    attachment_ids: List[str] = []
    # 兼容旧前端的 attachments 字段（纯文本列表，已 deprecated）
    attachments: List[str] = []
    # 引用历史消息继续提问：被引用消息的内容+附件作为额外上下文段送入 LLM
    quoted_message_id: Optional[str] = None
    # 新增：前端 UI 技能选择器传入（优先于 /skill_name 文本解析）
    skill_id: Optional[str] = None
    # 新增：用户通过 # 引用的知识条目 ID 列表
    knowledge_item_ids: List[str] = []
    # 新增：Agent 模板 ID，携带时走 Agent 执行路径
    agent_template_id: Optional[str] = None


class ChatMessageResponse(UTCSchema):
    id: UUID
    session_id: UUID
    role: str
    content: str
    sources: List[Any]
    attachments: List[Any] = []
    intent: Optional[str]
    tokens_used: Optional[int]
    latency_ms: Optional[int]
    created_at: datetime


class ChatSessionResponse(UTCSchema):
    id: UUID
    title: Optional[str]
    status: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class ChatFeedbackCreate(BaseModel):
    message_id: UUID
    rating: Optional[int] = Field(None, ge=1, le=5)
    is_helpful: Optional[bool] = None
    correction: Optional[str] = None
    comment: Optional[str] = None


class HotQuestionResponse(BaseModel):
    id: UUID
    question: str
    category: Optional[str] = None
    sort_order: int = 0

    class Config:
        from_attributes = True


# ========== 对话链路追踪 ==========
class ChatTraceResponse(UTCSchema):
    """对话链路追踪单节点响应"""
    id: UUID
    trace_id: UUID
    session_id: UUID
    message_id: Optional[UUID] = None
    node_name: str
    node_label: str
    node_order: int
    status: str
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None
    node_metadata: Optional[dict] = None
    created_at: datetime


# ========== 审批 ==========
class ApprovalRequestResponse(UTCSchema):
    id: UUID
    workflow_id: UUID
    knowledge_id: UUID
    submitter_id: UUID
    status: str
    current_step: int
    submitter_name: Optional[str] = None
    knowledge_title: Optional[str] = None
    current_step_name: Optional[str] = None
    request_type: str = "knowledge_item"
    qa_count: Optional[int] = None
    created_at: datetime
    updated_at: datetime


class ApprovalActionRequest(BaseModel):
    comment: Optional[str] = None


# ========== 通用 ==========
class PaginatedResponse(BaseModel):
    items: List[Any]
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
    description: Optional[str] = None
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
    description: Optional[str]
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
    author_id: Optional[UUID]
    tenant_id: Optional[UUID]
    version: str
    status: str
    usage_count: int
    created_at: datetime
    updated_at: datetime


class SkillCreate(BaseModel):
    """创建自定义技能"""
    skill_name: str = Field(..., max_length=100, description="调用名，用于 /skill_name 命令")
    display_name: str = Field(..., max_length=200)
    description: Optional[str] = None
    icon: str = Field(default="ToolOutlined", max_length=50)
    category: str = Field(default="other", max_length=50)
    prompt_template: str
    prompt_config: dict = Field(default_factory=dict, description="结构化 prompt 配置（简单模式），为空时使用 prompt_template")
    parameter_schema: dict = Field(default_factory=dict)
    kb_ids: List[str] = Field(default_factory=list)
    data_source_ids: List[str] = Field(default_factory=list, description="绑定的数据源 ID 列表（Agent 数据源）")
    enable_rag: bool = True
    enable_attachment: bool = True
    llm_config: dict = Field(default_factory=dict)
    output_format: str = Field(default="markdown", max_length=20)
    visibility: str = Field(default="private", max_length=20)


class SkillFromTemplateCreate(BaseModel):
    """从模板创建技能"""
    skill_name: str = Field(..., max_length=100, description="调用名，用于 /skill_name 命令")
    kb_ids: List[str] = Field(default_factory=list, description="绑定的知识库 ID 列表")
    prompt_template: Optional[str] = None  # 可选覆盖模板 prompt
    prompt_config: Optional[dict] = None  # 可选覆盖模板 prompt_config
    llm_config: Optional[dict] = None  # 可选覆盖 LLM 配置
    visibility: str = Field(default="private", max_length=20)


class SkillUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = None
    icon: Optional[str] = Field(default=None, max_length=50)
    prompt_template: Optional[str] = None
    prompt_config: Optional[dict] = None
    parameter_schema: Optional[dict] = None
    kb_ids: Optional[List[str]] = None
    data_source_ids: Optional[List[str]] = None
    enable_rag: Optional[bool] = None
    enable_attachment: Optional[bool] = None
    llm_config: Optional[dict] = None
    output_format: Optional[str] = Field(default=None, max_length=20)
    visibility: Optional[str] = Field(default=None, max_length=20)
    status: Optional[str] = Field(default=None, max_length=20)


class SkillResponse(UTCSchema):
    id: UUID
    skill_name: str
    display_name: str
    description: Optional[str]
    icon: str
    category: str
    template_id: Optional[UUID]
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
    tenant_id: Optional[UUID]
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
    kb_ids: List[str] = Field(default_factory=list, description="候选绑定知识库ID（供生成感知）")


class SkillGenerateResponse(BaseModel):
    """技能生成结果（供预览，落库由 POST /skill 完成）"""
    skill: dict
    fallback: bool = False
    message: Optional[str] = None


class SkillExecutionResponse(UTCSchema):
    id: UUID
    skill_id: UUID
    user_id: UUID
    session_id: Optional[UUID]
    message_id: Optional[UUID]
    input_text: Optional[str]
    input_params: dict
    rendered_prompt: Optional[str]
    output_text: Optional[str]
    status: str
    duration_ms: Optional[int]
    error_message: Optional[str]
    llm_tokens_used: int
    created_at: datetime


# ========== 技能评分 ==========
class SkillRatingRequest(BaseModel):
    """技能评分请求（1-5 星 + 评论）"""
    score: int = Field(..., ge=1, le=5, description="评分 1-5")
    comment: Optional[str] = None


class SkillRatingResponse(BaseModel):
    """技能评分响应（更新后的总体评分）"""
    rating_avg: float
    rating_count: int


class SkillUserRatingResponse(BaseModel):
    """当前用户对技能的评分（查询响应）"""
    score: Optional[int] = None
    comment: Optional[str] = None
    rating_avg: float
    rating_count: int


# ========== 技能版本历史 ==========
class SkillVersionResponse(UTCSchema):
    """技能版本快照响应"""
    id: UUID
    skill_id: UUID
    version: int
    display_name: str
    description: Optional[str]
    prompt_template: Optional[str]
    prompt_config: dict
    parameter_schema: dict
    llm_config: dict
    output_format: str
    changed_by: Optional[UUID]
    changed_by_name: Optional[str] = None
    change_reason: Optional[str]
    created_at: datetime


class SkillVersionRollbackRequest(BaseModel):
    """回滚到指定版本"""
    target_version_id: UUID


# ========== Agent ==========
class AgentTemplateCreate(BaseModel):
    name: str = Field(..., max_length=100, description="Agent 模板唯一标识名")
    display_name: str = Field(..., max_length=200)
    description: Optional[str] = None
    icon: str = Field(default="RobotOutlined", max_length=50)
    allowed_skill_ids: List[str] = Field(default_factory=list)
    allowed_tool_types: List[str] = Field(default_factory=list)
    # Agent 报告生成：数据源 / docx 模板
    data_source_ids: List[str] = Field(default_factory=list)
    docx_template_ids: List[str] = Field(default_factory=list)
    enable_rag: bool = True
    enable_memory: bool = True
    task_type: Optional[str] = None
    plan_template: dict = Field(default_factory=dict)
    max_steps: int = Field(default=5, ge=1, le=20)
    max_duration_ms: int = Field(default=60000, ge=1000, le=600000)
    llm_config: dict = Field(default_factory=dict)
    system_prompt: Optional[str] = None
    visibility: str = Field(default="private", max_length=20)
    # 定时调度配置：{"type": daily|weekly|monthly|none, "time": "00:00", "weekday": 0-6, "day_of_month": 1-31, "enabled": bool}
    schedule: dict = Field(default_factory=dict)


class AgentTemplateUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = None
    icon: Optional[str] = Field(default=None, max_length=50)
    allowed_skill_ids: Optional[List[str]] = None
    allowed_tool_types: Optional[List[str]] = None
    data_source_ids: Optional[List[str]] = None
    docx_template_ids: Optional[List[str]] = None
    enable_rag: Optional[bool] = None
    enable_memory: Optional[bool] = None
    task_type: Optional[str] = None
    plan_template: Optional[dict] = None
    max_steps: Optional[int] = Field(default=None, ge=1, le=20)
    max_duration_ms: Optional[int] = Field(default=None, ge=1000, le=600000)
    llm_config: Optional[dict] = None
    system_prompt: Optional[str] = None
    visibility: Optional[str] = Field(default=None, max_length=20)
    status: Optional[str] = Field(default=None, max_length=20)
    schedule: Optional[dict] = None
    is_template: Optional[bool] = None


class AgentTemplateResponse(UTCSchema):
    id: UUID
    name: str
    display_name: str
    description: Optional[str]
    icon: str
    allowed_skill_ids: list
    allowed_tool_types: list
    data_source_ids: list = Field(default_factory=list)
    docx_template_ids: list = Field(default_factory=list)
    enable_rag: bool
    enable_memory: bool
    task_type: Optional[str]
    plan_template: dict
    max_steps: int
    max_duration_ms: int
    schedule: dict = Field(default_factory=dict)
    llm_config: dict
    system_prompt: Optional[str]
    is_system: bool
    owner_id: Optional[UUID]
    tenant_id: Optional[UUID]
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
    task_type_label: Optional[str] = None
    last_run_at: Optional[datetime] = None
    run_count: int = 0
    success_count: int = 0
    success_rate: float = 0.0
    latest_status: Optional[str] = None          # running | idle（来自最近会话）
    recent_steps: List[dict] = Field(default_factory=list)  # [{step_name,status}...] 最近一次会话步骤
    data_source_names: List[str] = Field(default_factory=list)


class AgentRatingRequest(BaseModel):
    """Agent 评分请求（1-5 星 + 评论）"""
    score: int = Field(..., ge=1, le=5, description="评分 1-5")
    comment: Optional[str] = None


class AgentRatingResponse(BaseModel):
    """Agent 评分响应（更新后的总体评分）"""
    rating_avg: float
    rating_count: int


class AgentUserRatingResponse(BaseModel):
    """当前用户对 Agent 的评分（查询响应）"""
    score: Optional[int] = None
    comment: Optional[str] = None
    rating_avg: float
    rating_count: int


class AgentExecuteRequest(BaseModel):
    agent_template_id: Optional[str] = None
    input_text: str
    chat_session_id: Optional[str] = None
    knowledge_item_ids: List[str] = Field(default_factory=list)
    attachment_ids: List[str] = Field(default_factory=list)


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
    username: Optional[str] = None
    display_name: Optional[str] = None
    employee_no: Optional[str] = None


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
    username: Optional[str] = None
    display_name: Optional[str] = None
    employee_no: Optional[str] = None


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
    username: Optional[str] = None
    display_name: Optional[str] = None
    employee_no: Optional[str] = None


# ==================== Agent 任务类型注册表 ====================

class AgentTaskTypeCreate(BaseModel):
    value: str = Field(..., max_length=50, description="任务类型标识（唯一）")
    label: str = Field(..., max_length=100, description="展示名称")
    description: Optional[str] = None


class AgentTaskTypeUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = None
    status: Optional[str] = Field(default=None, pattern="^(active|disabled)$")


class AgentTaskTypeResponse(UTCSchema):
    id: UUID
    value: str
    label: str
    description: Optional[str]
    is_system: bool
    created_by: Optional[UUID]
    status: str
    created_at: datetime


class AgentSessionResponse(UTCSchema):
    id: UUID
    chat_session_id: Optional[UUID]
    user_id: UUID
    agent_template_id: Optional[UUID]
    name: str
    description: Optional[str]
    status: str
    task_type: Optional[str]
    input_text: Optional[str]
    plan: dict
    current_step: int
    final_output: Optional[str]
    report_artifact_id: Optional[UUID] = None
    total_duration_ms: Optional[int]
    total_tokens: int
    tool_call_count: int
    error_message: Optional[str]
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime]
    # 触发方式：定时 | API | 手动
    trigger: Optional[str] = None


class AgentStepResponse(UTCSchema):
    id: UUID
    agent_session_id: UUID
    step_index: int
    step_name: Optional[str]
    tool_type: Optional[str]
    skill_id: Optional[UUID]
    input_text: Optional[str]
    input_params: dict
    output_text: Optional[str]
    output_structured: Optional[dict]
    status: str
    duration_ms: Optional[int]
    tokens_used: int
    error_message: Optional[str]
    depends_on: Optional[list]
    created_at: datetime
    completed_at: Optional[datetime]


class AgentSessionDetailResponse(AgentSessionResponse):
    steps: List[AgentStepResponse] = Field(default_factory=list)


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
    description: Optional[str] = None
    source_type: str = Field(..., pattern="^(postgres|http_api|mysql|orm|oracle|mongodb|elasticsearch|hdfs)$")
    config: dict = Field(default_factory=dict)
    status: str = Field(default="active", max_length=20)


class AgentDataSourceUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = None
    config: Optional[dict] = None
    status: Optional[str] = Field(default=None, max_length=20)


class AgentDataSourceResponse(UTCSchema):
    id: UUID
    name: str
    display_name: str
    description: Optional[str]
    source_type: str
    config: dict
    owner_id: Optional[UUID]
    tenant_id: Optional[UUID]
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
    error: Optional[str] = None


# ========== Agent docx 模板 ==========
class AgentDocxTemplateResponse(UTCSchema):
    id: UUID
    name: str
    display_name: str
    description: Optional[str]
    file_path: Optional[str] = None
    version: str
    owner_id: Optional[UUID]
    tenant_id: Optional[UUID]
    status: str
    created_at: datetime
    updated_at: datetime


# ========== Agent 报告产物 ==========
class AgentReportArtifactResponse(UTCSchema):
    id: UUID
    agent_session_id: Optional[UUID]
    filename: str
    file_size: int
    mime_type: str
    template_id: Optional[UUID]
    created_by: Optional[UUID]
    created_at: datetime


# ========== Agent 执行历史对比 ==========
class AgentSessionCompareRequest(BaseModel):
    """Agent 执行历史对比请求"""
    session_id_1: UUID
    session_id_2: UUID


class AgentStepCompareItem(BaseModel):
    """步骤对比项"""
    step_index: int
    step_name: Optional[str] = None
    tool_type: Optional[str] = None
    status_1: Optional[str] = None
    status_2: Optional[str] = None
    duration_ms_1: Optional[int] = None
    duration_ms_2: Optional[int] = None
    tokens_1: int = 0
    tokens_2: int = 0
    output_1: Optional[str] = None
    output_2: Optional[str] = None


class AgentSessionCompareResponse(BaseModel):
    """Agent 执行历史对比响应"""
    session_1: dict
    session_2: dict
    steps_diff: List[AgentStepCompareItem]
    summary: dict


# ========== P2-37: 事件管理 ==========

class IncidentCreateRequest(BaseModel):
    title: str = Field(..., max_length=200)
    description: Optional[str] = None
    severity: str = Field(default="minor", pattern="^(critical|major|minor|warning)$")
    source: Optional[str] = None
    affected_services: List[str] = Field(default_factory=list)
    assigned_to: Optional[UUID] = None


class IncidentUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = None
    severity: Optional[str] = Field(default=None, pattern="^(critical|major|minor|warning)$")
    status: Optional[str] = Field(default=None, pattern="^(open|investigating|resolved|closed)$")
    affected_services: Optional[List[str]] = None
    assigned_to: Optional[UUID] = None
    root_cause: Optional[str] = None
    resolution: Optional[str] = None
    postmortem: Optional[str] = None


class IncidentTimelineEntry(BaseModel):
    time: str
    action: str
    operator: Optional[str] = None


class IncidentAddTimelineRequest(BaseModel):
    action: str = Field(..., max_length=500)


class IncidentResponse(UTCSchema):
    id: UUID
    title: str
    description: Optional[str]
    severity: str
    status: str
    source: Optional[str]
    affected_services: list
    timeline: list
    root_cause: Optional[str]
    resolution: Optional[str]
    postmortem: Optional[str]
    reported_by: Optional[UUID]
    assigned_to: Optional[UUID]
    resolved_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


# ========== P2-38: 自定义监控面板 ==========

class MonitorPanelCreateRequest(BaseModel):
    name: str = Field(..., max_length=100)
    layout: dict = Field(default_factory=dict)
    widgets: list = Field(default_factory=list)
    is_default: bool = False


class MonitorPanelUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    layout: Optional[dict] = None
    widgets: Optional[list] = None
    is_default: Optional[bool] = None


class MonitorPanelResponse(UTCSchema):
    id: UUID
    name: str
    owner_id: UUID
    layout: dict
    widgets: list
    is_default: bool
    created_at: datetime
    updated_at: datetime