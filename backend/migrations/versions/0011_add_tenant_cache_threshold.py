"""tenants 表新增 semantic_cache_threshold 字段

Revision ID: 0011
Revises: 0010
Create Date: 2026-07-19 00:00:00

A3 改动：允许租户级自定义语义缓存相似度阈值。
- NULL 表示用全局 settings.SEMANTIC_CACHE_THRESHOLD（默认 0.95）
- 允许不同租户按业务场景调整：FAQ 类可降至 0.90，技术文档类保持 0.95
- 字段 nullable，历史数据无需回填
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column("semantic_cache_threshold", sa.Float(), nullable=True),
    )
    # 可选：为现有租户写入默认值（保持 NULL，由应用层回退到全局配置）
    op.execute("ANALYZE tenants")


def downgrade() -> None:
    op.drop_column("tenants", "semantic_cache_threshold")
    op.execute("ANALYZE tenants")
