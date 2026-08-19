"""全局系统配置表（持久化平台级全局默认配置）

Revision ID: 0038
Revises: 0037
Create Date: 2026-08-19
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "0038"
down_revision = "0037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 幂等建表：老部署在 0037 已手动创建 system_configs，此处跳过避免重复
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "system_configs" in insp.get_table_names():
        return
    op.create_table(
        "system_configs",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("system_configs")