"""配置中心按租户隔离：ops_config 新增 tenant_id（NULL=全局默认）

Revision ID: 0065
Revises: 0064
Create Date: 2026-09-10

变更内容：
1. ops_config 新增 tenant_id（Uuid 可空 + index）：
   - NULL 表示全局默认（存量数据迁移后保持 NULL，即全局默认，向后兼容）
   - 非 NULL 表示该租户的覆盖配置
2. 唯一约束调整：现有 uq_ops_config_category_key (category,key) 会阻碍租户化
   （租户级非 NULL tenant_id 行与全局行同 key 时直接唯一冲突），
   故改为 uq_ops_config_tenant_category_key (tenant_id, category, key)。
   PG/SQLite 中 NULL 不参与唯一约束：多个全局默认行（tenant_id NULL）可共存，
   同租户行互相唯一；全局唯一性由应用层 upsert 语义保证（先按租户查重再写入）。
3. downgrade：删除租户列并还原原 (category,key) 唯一约束
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0065"
down_revision: Union[str, None] = "0064"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 可空 Uuid 列，无 server_default；存量数据保持 NULL（全局默认）
    op.add_column(
        "ops_config",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
    )
    op.create_index("ix_ops_config_tenant_id", "ops_config", ["tenant_id"])
    # (category,key) 唯一约束会阻碍租户级覆盖 → 改为 (tenant_id, category, key)
    op.drop_constraint("uq_ops_config_category_key", "ops_config", type_="unique")
    op.create_unique_constraint(
        "uq_ops_config_tenant_category_key",
        "ops_config",
        ["tenant_id", "category", "key"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_ops_config_tenant_category_key", "ops_config", type_="unique")
    op.create_unique_constraint(
        "uq_ops_config_category_key", "ops_config", ["category", "key"]
    )
    op.drop_index("ix_ops_config_tenant_id", table_name="ops_config")
    op.drop_column("ops_config", "tenant_id")
