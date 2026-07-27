"""审计日志制造业合规增强：AuditLog 新增 before_value/after_value + audit_retention_holds 表

为满足等保 2.0 三级、ISO 27001、GMP、IATF 16949、FDA 21 CFR Part 11 等法规对
操作回放、保留策略、诉讼保留的强制要求，本次迁移补齐两项能力：

1. audit_logs 表新增 before_value / after_value 两列（JSON, nullable）
   - 用于记录 PUT/PATCH 请求修改前 / 修改后的资源 JSON 快照
   - POST 创建资源时两列均为 null（无前值）
   - GET 请求不审计（沿用现有逻辑），不写入此二列
   - 操作回放 API 据此返回字段 diff，支持制造业工艺参数 / 配方变更溯源

2. 新增 audit_retention_holds 表
   - 支持 user 级（hold_type=user，按 user_id 匹配）诉讼保留
   - 支持 resource 级（hold_type=resource，按 resource_type+resource_id 匹配）诉讼保留
   - expires_at 为 null 表示永久 hold
   - 保留策略清理任务（audit.retention_cleanup）执行时跳过被 hold 的审计日志

注：本迁移原计划编号 0018，但因 0018 已被 chat_attachments 占用，顺延为 0019。

Revision ID: 0019
Revises: 0018
Create Date: 2026-07-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. audit_logs 表新增 before_value / after_value 字段
    #    用于记录 PUT/PATCH 资源修改前 / 修改后的 JSON 快照
    op.add_column("audit_logs", sa.Column("before_value", sa.JSON(), nullable=True))
    op.add_column("audit_logs", sa.Column("after_value", sa.JSON(), nullable=True))

    # 2. audit_retention_holds 表：诉讼保留（Legal Hold）标记
    op.create_table(
        "audit_retention_holds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("resource_type", sa.String(50), nullable=True),
        sa.Column("resource_id", sa.Uuid(), nullable=True),
        sa.Column("hold_type", sa.String(20), nullable=False),  # user|resource
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),  # null 表示永久
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    # 常用查询：按 user_id 查询活跃 hold
    op.create_index(
        "ix_audit_retention_holds_user_id",
        "audit_retention_holds",
        ["user_id"],
    )
    # 常用查询：按 (resource_type, resource_id) 查询活跃 hold
    op.create_index(
        "ix_audit_retention_holds_resource",
        "audit_retention_holds",
        ["resource_type", "resource_id"],
    )
    # 常用查询：按 hold_type 过滤（清理任务分别处理 user / resource 两类）
    op.create_index(
        "ix_audit_retention_holds_hold_type",
        "audit_retention_holds",
        ["hold_type"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_retention_holds_hold_type", table_name="audit_retention_holds"
    )
    op.drop_index(
        "ix_audit_retention_holds_resource", table_name="audit_retention_holds"
    )
    op.drop_index(
        "ix_audit_retention_holds_user_id", table_name="audit_retention_holds"
    )
    op.drop_table("audit_retention_holds")

    op.drop_column("audit_logs", "after_value")
    op.drop_column("audit_logs", "before_value")
