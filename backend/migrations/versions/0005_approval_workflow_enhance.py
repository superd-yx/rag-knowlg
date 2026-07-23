"""审批工作流增强：users.employee_no + approval_assignees + approval_records.delegate_* + approval_requests.current_assignee_id

Revision ID: 0005
Revises: 0004
Create Date: 2026-07-18 00:00:00

Part B 审批工作流增强：
- users 表新增 employee_no（工号，UNIQUE NULL）
- 新建 approval_assignees 关联表（支持多人审批）
- approval_records 表新增 delegate_to_id / delegate_reason（转审审计）
- approval_requests 表新增 current_assignee_id（当前处理人）
- 数据回填：将 username 拷贝到 employee_no；current_assignee_id 留 NULL，
  由应用层根据 workflow.steps[current_step].approver_ids 或 role 兜底设置。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # SubTask 8.2: users 表加 employee_no VARCHAR(50) UNIQUE NULL
    op.add_column(
        "users",
        sa.Column("employee_no", sa.String(length=50), nullable=True),
    )
    op.create_unique_constraint("uq_users_employee_no", "users", ["employee_no"])

    # SubTask 8.3: 新建 approval_assignees 关联表（多人审批）
    op.create_table(
        "approval_assignees",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "request_id",
            sa.Uuid(),
            sa.ForeignKey("approval_requests.id"),
            nullable=False,
        ),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint(
            "request_id", "step", "user_id", name="uq_approval_assignees"
        ),
    )

    # SubTask 8.4: approval_records 表加 delegate_to_id + delegate_reason
    op.add_column(
        "approval_records",
        sa.Column("delegate_to_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "approval_records",
        sa.Column("delegate_reason", sa.Text(), nullable=True),
    )

    # SubTask 8.5: approval_requests 表加 current_assignee_id UUID NULL（FK users.id）
    op.add_column(
        "approval_requests",
        sa.Column(
            "current_assignee_id",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
    )

    # SubTask 8.6: 数据回填
    # 1. 将 username 拷贝到 employee_no（若 employee_no 为 NULL）
    op.execute(
        "UPDATE users SET employee_no = username WHERE employee_no IS NULL"
    )
    # 2. current_assignee_id 留 NULL，由应用层在 /pending 等端点根据
    #    workflow.steps[current_step].approver_ids[0] 或 role 兜底设置，
    #    避免在本迁移中执行复杂 JSON 解析产生数据风险。


def downgrade() -> None:
    # 反向操作：删除列、删除表（与 upgrade 严格逆序）
    # approval_requests.current_assignee_id
    op.drop_column("approval_requests", "current_assignee_id")

    # approval_records.delegate_reason / delegate_to_id
    op.drop_column("approval_records", "delegate_reason")
    op.drop_column("approval_records", "delegate_to_id")

    # approval_assignees 表
    op.drop_table("approval_assignees")

    # users.employee_no（先删唯一约束再删列）
    op.drop_constraint("uq_users_employee_no", "users", type_="unique")
    op.drop_column("users", "employee_no")
