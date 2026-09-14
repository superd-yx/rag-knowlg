"""custom_dashboard: 自定义看板表（S5c/M3）

改动：
- 新建 custom_dashboards 表：按 用户/租户 持久化的拖拽式自定义看板。
  name 看板名；owner_id/user_id 归属用户（owner 作用域，S9 依赖）；tenant_id 租户隔离；
  layout JSON（组件清单，含网格 x/y/w/h 与参数 params:{timeRange,filter,page,topN}）；
  is_shared 是否共享给同租户其他用户；created_at / updated_at。

Revision ID: 0067
Revises: 0066
Create Date: 2026-09-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0067"
down_revision: Union[str, None] = "0066"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "custom_dashboards",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("layout", sa.JSON(), nullable=True),
        sa.Column("is_shared", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_custom_dashboards_tenant_id", "custom_dashboards", ["tenant_id"])
    op.create_index("ix_custom_dashboards_owner_id", "custom_dashboards", ["owner_id"])
    op.create_index("ix_custom_dashboards_user_id", "custom_dashboards", ["user_id"])
    op.create_index("ix_custom_dashboards_created_at", "custom_dashboards", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_custom_dashboards_created_at", table_name="custom_dashboards")
    op.drop_index("ix_custom_dashboards_user_id", table_name="custom_dashboards")
    op.drop_index("ix_custom_dashboards_owner_id", table_name="custom_dashboards")
    op.drop_index("ix_custom_dashboards_tenant_id", table_name="custom_dashboards")
    op.drop_table("custom_dashboards")