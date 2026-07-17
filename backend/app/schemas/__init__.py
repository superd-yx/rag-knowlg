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


class UserLogin(BaseModel):
    username: str
    password: str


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


# ========== 知识库 ==========
class KnowledgeBaseCreate(BaseModel):
    name: str = Field(..., max_length=200)
    description: Optional[str] = None
    category: Optional[str] = None
    chunk_strategy: str = "default"
    embedding_model: str = "BGE-M3"


class KnowledgeBaseUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    chunk_strategy: Optional[str] = None
    status: Optional[str] = None


class KnowledgeBaseResponse(BaseModel):
    id: UUID
    name: str
    description: Optional[str]
    category: Optional[str]
    chunk_strategy: str
    status: str
    doc_count: int
    chunk_count: int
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


class KnowledgeItemUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    tags: Optional[List[str]] = None
    extra_meta: Optional[dict] = None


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
    created_by_name: Optional[str] = None
    updated_by_name: Optional[str] = None
    approved_by_name: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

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
    attachments: List[str] = []


class ChatMessageResponse(BaseModel):
    id: UUID
    session_id: UUID
    role: str
    content: str
    sources: List[Any]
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