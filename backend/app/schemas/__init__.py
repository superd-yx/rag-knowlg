"""
Pydantic 请求/响应模式
"""
from pydantic import BaseModel, Field
from typing import Optional, List, Any
from datetime import datetime
from uuid import UUID


# ========== 认证 ==========
class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=8, max_length=100)  # S-9: 密码最小长度提升
    email: Optional[str] = None
    role: str = Field(default="viewer")
    display_name: Optional[str] = None
    employee_no: Optional[str] = None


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


class UserResponse(BaseModel):
    id: UUID
    username: str
    email: Optional[str]
    role: str
    status: str
    display_name: Optional[str] = None
    avatar: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=8, max_length=100)  # S-9: 密码最小长度提升


class UpdateProfileRequest(BaseModel):
    display_name: Optional[str] = None
    email: Optional[str] = None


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


class KnowledgeBaseResponse(BaseModel):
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

    class Config:
        from_attributes = True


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


class KnowledgeItemResponse(BaseModel):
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

    class Config:
        from_attributes = True


# 模块 A：KB 成员管理 schema
class KnowledgeBaseMemberCreate(BaseModel):
    user_id: UUID
    role: str = Field("kb_viewer", pattern="^(kb_admin|kb_editor|kb_viewer)$")


class KnowledgeBaseMemberUpdate(BaseModel):
    role: str = Field(..., pattern="^(kb_admin|kb_editor|kb_viewer)$")


class KnowledgeBaseMemberResponse(BaseModel):
    id: UUID
    kb_id: UUID
    user_id: UUID
    role: str
    granted_at: Optional[datetime] = None
    granted_by: Optional[UUID] = None
    username: Optional[str] = None
    display_name: Optional[str] = None

    class Config:
        from_attributes = True


# 模块 A：文档访问审批请求 schema
class DocumentAccessRequest(BaseModel):
    access_type: str = Field(..., pattern="^(preview|download)$")


class KnowledgeVersionResponse(BaseModel):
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

    class Config:
        from_attributes = True


class QAPairResponse(BaseModel):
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

    class Config:
        from_attributes = True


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


class ChatMessageResponse(BaseModel):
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

    class Config:
        from_attributes = True


class ChatSessionResponse(BaseModel):
    id: UUID
    title: Optional[str]
    status: str
    message_count: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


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
class ChatTraceResponse(BaseModel):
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

    class Config:
        from_attributes = True


# ========== 审批 ==========
class ApprovalRequestResponse(BaseModel):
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

    class Config:
        from_attributes = True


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