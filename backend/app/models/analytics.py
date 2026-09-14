"""
埋点与分析模型
"""
import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TrackingEvent(Base):
    __tablename__ = "tracking_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=True)
    session_id: Mapped[str] = mapped_column(String(200), nullable=True)
    event_data: Mapped[dict] = mapped_column(JSON, default=dict)
    client_info: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(50), nullable=True)
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    before_value: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_value: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip_address: Mapped[str] = mapped_column(String(50), nullable=True)
    user_agent: Mapped[str] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)


class WeeklyReport(Base):
    """运营周报（v2）

    report_type: daily|weekly|monthly
    status: pending|generating|success|failed
    format: docx|pptx|pdf|png
    summary: KPI/趋势/排行快照（JSON）
    """

    __tablename__ = "weekly_reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    report_type: Mapped[str] = mapped_column(String(20), default="weekly", nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    template_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    format: Mapped[str | None] = mapped_column(String(10), nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    generated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CustomDashboard(Base):
    """自定义看板（S5/M3）：按 用户/租户 持久化的拖拽布局

    layout 存前端组件清单 JSON，每个 widget：
      {key, type, x, y, w, h, params:{timeRange:[start,end]|null, filter, page, topN}}

    - owner_id / user_id：归属用户（服务端 owner 作用域，S9 依赖）
    - tenant_id：租户隔离（索引）
    - is_shared：是否共享给同租户其他用户（GET 列表可含共享）
    """

    __tablename__ = "custom_dashboards"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    layout: Mapped[list] = mapped_column(JSON, default=list)
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class QARecord(Base):
    """P0-04 问答级推理链审计记录

    一次对话回答落一条记录，完整链路：
    提问人 → 问题 → 意图路由 → 命中文档(版本) → 命中段落 → 生成答案 → 证据链引用 → chain_trace

    字段说明：
    - intent_route: 意图路由/分发结果（knowledge_qa / chitchat / other / skill / agent 等）
    - hit_documents: 命中文档 [{item_id, title, version}]（按条目去重）
    - hit_chunks:    命中段落   [{chunk_id, paragraph(内容摘要), start_line, end_line, source, relevance_score}]
    - citations:     证据链引用 [{chunk_id, title, start_line, end_line, source, relevance_score, version}]
    - chain_trace:   P0-03 全量检索/推理链（question→route→recall→fusion→rerank→generation）
    - feedback:      点赞/点踩与文字反馈（JSON，留作 P2-10 打通，当前为 null）
    - retention_hold / retention_until: 保留策略标记（复用现有 Legal Hold 语义；
      retention_until 为 null 表示按默认保留策略，非 null 表示保留至该时间，
      与 models/audit.AuditRetentionHold 的 expires_at 语义一致）
    """
    __tablename__ = "qa_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    user_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    intent_route: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    hit_documents: Mapped[list] = mapped_column(JSON, default=list)
    hit_chunks: Mapped[list] = mapped_column(JSON, default=list)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    chain_trace: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # M10: 端到端血缘（用户→会话→片段→条目回溯，JSON 可空）
    # 结构：{question, session_id, hits: [{chunk_id, item_id, kb_id, classification, version,
    #       source, relevance_score}], generated: {model, duration_ms, status}}
    source_chain: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    feedback: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 保留策略标记（对接现有 Legal Hold/审计保留机制，见类注释）
    retention_hold: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    retention_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
