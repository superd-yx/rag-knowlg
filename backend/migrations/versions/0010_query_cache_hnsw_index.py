"""query_cache 向量索引升级：ivfflat -> HNSW

Revision ID: 0010
Revises: 0009
Create Date: 2026-07-19 00:00:00

A4 优化：将 query_cache 表的向量索引从 ivfflat 升级为 HNSW。

背景：
- ivfflat lists=100 为固定值，召回率随数据增长下降，需手动调优 probes 参数
- HNSW 对中小规模（< 100万向量）召回率和查询性能更优，且无需调参
- 当前数据规模 < 1 万条，HNSW m=16/ef_construction=64 是 pgvector 默认推荐值

注意：
- HNSW 索引构建比 ivfflat 慢，但 1 万条规模下 < 1 分钟可接受
- 查询时默认 ef_search=40，可后续按 P99 延迟监控调参
- 重建索引期间查询会退化为顺序扫描，建议低峰期执行
"""
from typing import Sequence, Union

from alembic import op


revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. 删除原 ivfflat 索引
    op.execute("DROP INDEX IF EXISTS ix_query_cache_embedding")
    # 2. 创建 HNSW 索引（m=16, ef_construction=64 为 pgvector 默认推荐值）
    op.execute("""
        CREATE INDEX ix_query_cache_embedding ON query_cache
        USING hnsw (query_embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
    """)
    # 3. 刷新统计信息
    op.execute("ANALYZE query_cache")


def downgrade() -> None:
    # 还原为 ivfflat 索引
    op.execute("DROP INDEX IF EXISTS ix_query_cache_embedding")
    op.execute("""
        CREATE INDEX ix_query_cache_embedding ON query_cache
        USING ivfflat (query_embedding vector_cosine_ops)
        WITH (lists = 100)
    """)
    op.execute("ANALYZE query_cache")
