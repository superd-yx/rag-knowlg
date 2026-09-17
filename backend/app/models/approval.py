"""
审批模型
"""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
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
from app.models.user import User


class ApprovalWorkflow(Base):
    __tablename__ = "approval_workflows"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    auto_rules: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("approval_workflows.id"), nullable=True)
    # kb_deletion 类型请求无 knowledge_id（知识库级删除），使用 kb_id 定位知识库
    knowledge_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("knowledge_items.id"), nullable=True)
    kb_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("knowledge_bases.id"), nullable=True
    )
    submitter_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    current_step: Mapped[int] = mapped_column(Integer, default=0)
    auto_check_result: Mapped[dict] = mapped_column(JSON, default=dict)
    # Phase D: 审批请求类型，区分"知识条目审批"与"QA 对批量审批"与"文档访问审批"
    # knowledge_item | qa_pairs | qa_deletion | document_access | batch_upload | knowledge_deletion | kb_deletion
    request_type: Mapped[str] = mapped_column(String(20), default="knowledge_item")
    # 批量上传分组：同一批上传的多个审批请求共享同一 batch_group
    batch_group: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    # 审批超时配置（小时数）
    timeout_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 超时处理动作：'auto_approve' | 'auto_reject' | 'notify_only'
    timeout_action: Mapped[str] = mapped_column(String(20), nullable=True)
    # Part B: 当前步骤主审批人（单人选一人主负责），由应用层在提交/推进/转审时设置
    current_assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )
    # M2: 双人复核——该审批所需复核人数（secret 文档访问审批默认 2，其余 1）
    required_approvals: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # M2: 已复核通过的用户 uuid 列表（JSON；双人复核时记录已通过的第一人，防同一人重复审批）
    approved_by_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    # 流程完成时间（approved/rejected 终态时间，用于统计平均耗时/今日/本周已审）
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 催单次数（提交人对当前审批人的催办提醒次数）
    remind_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # 当前处理人关系（与 submitter_id 的隐式关系区分开，需显式指定 foreign_keys）
    current_assignee: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[current_assignee_id]
    )


class ApprovalRecord(Base):
    __tablename__ = "approval_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("approval_requests.id"), nullable=False)
    approver_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # Part B: 转审审计字段
    delegate_to_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=True
    )
    delegate_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 转审目标用户关系（与 approver_id 的隐式关系区分开，需显式指定 foreign_keys）
    delegate_to: Mapped[Optional["User"]] = relationship(
        "User", foreign_keys=[delegate_to_id]
    )


class ApprovalAssignee(Base):
    """Part B: 审批指派关联表（支持一个步骤由多个审批人协同处理）

    与 approval_requests.current_assignee_id 互补：
    - current_assignee_id 表示当前步骤的主审批人（单人选一人主负责）
    - approval_assignees 表示当前步骤的全部审批人（多人审批任一通过即推进）
    """

    __tablename__ = "approval_assignees"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("approval_requests.id"), nullable=False
    )
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        # 同一请求同一步骤同一用户只能指派一次（与迁移 0005 的 uq_approval_assignees 一致）
        UniqueConstraint(
            "request_id", "step", "user_id", name="uq_approval_assignees"
        ),
    )


class ApprovalNotification(Base):
    """审批通知模型"""
    __tablename__ = "approval_notifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("approval_requests.id"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    notification_type: Mapped[str] = mapped_column(String(30), default="info")
    # info | approval_pending | approval_approved | approval_rejected | approval_delegated | approval_timeout_warning | approval_timeout
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
