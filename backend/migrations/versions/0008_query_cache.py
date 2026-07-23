"""query_cache 语义缓存表（pgvector + ivfflat 索引）

Revision ID: 0008
Revises: 0007
Create Date: 2026-07-19 00:00:00

存储历史 query 的 BGE-M3 向量与答案，支持 KNN 相似度检索。
- query_embedding: Vector(1024)，BGE-M3 输出维度
- ivfflat 索引加速余弦距离检索（vector_cosine_ops）
- (tenant_id, fingerprint) 复合索引加速预过滤
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector


revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 确保 pgvector 扩展已安装（幂等）
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "query_cache",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("query_embedding", Vector(1024), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=True),
        sa.Column("fingerprint", sa.String(128), nullable=False),
        sa.Column("ttft_ms", sa.Integer(), nullable=True),
        sa.Column("rag_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_query_cache_tenant_id",
        "query_cache",
        ["tenant_id"],
    )
    op.create_index(
        "ix_query_cache_fingerprint",
        "query_cache",
        ["fingerprint"],
    )
    op.create_index(
        "ix_query_cache_expires_at",
        "query_cache",
        ["expires_at"],
    )
    op.execute(
        "CREATE INDEX ix_query_cache_embedding ON query_cache "
        "USING ivfflat (query_embedding vector_cosine_ops) WITH (lists = 100)"
    )
    op.create_index(
        "ix_query_cache_tenant_fingerprint",
        "query_cache",
        ["tenant_id", "fingerprint"],
    )


def downgrade() -> None:
    op.drop_index("ix_query_cache_tenant_fingerprint", table_name="query_cache")
    op.execute("DROP INDEX IF EXISTS ix_query_cache_embedding")
    op.drop_index("ix_query_cache_expires_at", table_name="query_cache")
    op.drop_index("ix_query_cache_fingerprint", table_name="query_cache")
    op.drop_index("ix_query_cache_tenant_id", table_name="query_cache")
    op.drop_table("query_cache")
