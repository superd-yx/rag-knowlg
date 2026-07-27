"""hot_questions 表新增 is_auto 和 ask_count 字段，支持自动排名策略

为热门问题配置中心提供数据基础：
- is_auto: False=管理员手动维护，True=Celery 任务自动统计生成
- ask_count: 自动统计的近 7 天提问频次（仅 is_auto=True 记录有意义）
- updated_at: 记录更新时间，便于缓存失效判断

Revision ID: 0020
Revises: 0019
Create Date: 2026-07-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0020"
down_revision: Union[str, None] = "0019"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # is_auto 默认 False（已有的 6 条种子数据归为手动维护）
    op.add_column(
        "hot_questions",
        sa.Column(
            "is_auto",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "hot_questions",
        sa.Column(
            "ask_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "hot_questions",
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_column("hot_questions", "updated_at")
    op.drop_column("hot_questions", "ask_count")
    op.drop_column("hot_questions", "is_auto")
