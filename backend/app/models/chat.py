"""
对话模型
"""
import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")
    message_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("chat_sessions.id"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[list] = mapped_column(JSON, default=list)
    # P1-08: 数据类回答的结构化结果（{table:{columns,rows}, chart:{type,x,y}, summary, ...}）
    data_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 附件元信息列表：[{attachment_id, file_name, file_type}]
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    intent: Mapped[str] = mapped_column(String(50), nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=True)
    # 首 token 响应耗时（毫秒）；仅 assistant 消息记录，由流式生成阶段测量
    ttft_ms: Mapped[int] = mapped_column(Integer, nullable=True)
    # RAG 检索阶段耗时（毫秒）；仅 assistant 消息记录，由 send_message 检索前后测量
    rag_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    session: Mapped["ChatSession"] = relationship(back_populates="messages")
    feedbacks: Mapped[list["ChatFeedback"]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )


class ChatAttachment(Base):
    """对话附件：持久化用户在智能对话中上传的附件文件元信息 + 解析后全文文本

    - file_path: 落盘路径 data/uploads/chat/{id}.{ext}，用于后续 promote 到知识库时复用
    - parsed_text: 服务端解析后的全文文本（截断到 50000 字符），作为 LLM 附件上下文段
    - message_id: 关联的用户消息；上传时为空，发送消息时回填
    """
    __tablename__ = "chat_attachments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    file_name: Mapped[str] = mapped_column(String(500), nullable=False)
    file_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    parsed_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ChatFeedback(Base):
    __tablename__ = "chat_feedbacks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    message_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("chat_messages.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=True)
    is_helpful: Mapped[bool] = mapped_column(nullable=True)
    correction: Mapped[str] = mapped_column(Text, nullable=True)
    comment: Mapped[str] = mapped_column(Text, nullable=True)
    # P2-10 (Task 16): 反馈自动归类 missing|retrieval_failed|generation_error|permission，null=未归类
    category: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    message: Mapped["ChatMessage"] = relationship(back_populates="feedbacks")


class HotQuestion(Base):
    __tablename__ = "hot_questions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True)
    question: Mapped[str] = mapped_column(String(500), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    role_scope: Mapped[list] = mapped_column(JSON, default=list)  # empty list = all roles
    status: Mapped[str] = mapped_column(String(20), default="active")
    # 热门问题策略支持：manual（管理员手编）/ auto（统计自动生成）
    # is_auto=True 的记录由 Celery 任务 refresh_hot_questions 写入，按 ask_count 排序展示
    is_auto: Mapped[bool] = mapped_column(default=False)  # False=手动维护, True=自动统计生成
    ask_count: Mapped[int] = mapped_column(Integer, default=0)  # 自动统计的近 7 天提问频次
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class ChatTrace(Base):
    """对话链路追踪：记录一次对话请求 13 个必经节点的耗时/状态/错误信息

    trace_id 串联同一次请求的所有节点；status ∈ {success, failed, skipped}。
    供运维管控平台可视化节点图与失败节点 AI 诊断。
    user_query/intent 冗余存储，避免列表页 JOIN chat_messages 取用户问题。
    chain_trace（P0-03）：完整检索/推理链 JSON（question→route→recall→fusion→rerank→generation），
    仅写在 rag_retrieval 节点上，供审计追溯"问题→路由→召回路径→融合→生成"。
    """
    __tablename__ = "chat_traces"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    trace_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    node_name: Mapped[str] = mapped_column(String(50), nullable=False)
    node_label: Mapped[str] = mapped_column(String(100), nullable=False)
    node_order: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    node_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    user_query: Mapped[str | None] = mapped_column(Text, nullable=True)
    intent: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    # P0-03: 检索/推理链全量 JSON（仅 rag_retrieval 节点携带）
    chain_trace: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
