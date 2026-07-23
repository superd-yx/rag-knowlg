"""业务自定义 Prometheus 指标

包含：
- rag_ttft_seconds: RAG 首 token 耗时直方图（秒）
- chat_cache_hits_total: 对话缓存命中计数（精确/语义）
- approval_pending_count: 待审批电子流 Gauge
- chat_messages_total: 对话消息总量
- celery_queue_length: Celery 队列积压任务数 Gauge
- db_active_connections: 数据库活跃连接数 Gauge
"""
from prometheus_client import Histogram, Counter, Gauge

# RAG 首 token 耗时（秒），buckets 覆盖 0.5s ~ 30s
rag_ttft_seconds = Histogram(
    "rag_ttft_seconds",
    "RAG 首 token 耗时（秒）",
    ["tenant_id"],
    buckets=[0.5, 1, 2, 3, 5, 10, 20, 30],
)

# 对话缓存命中次数，cache_type: exact|semantic
chat_cache_hits_total = Counter(
    "chat_cache_hits_total",
    "对话缓存命中次数",
    ["tenant_id", "cache_type"],
)

# A3: 对话缓存请求总数（含 miss），result: exact_hit|semantic_hit|miss
# 用于精确计算缓存命中率 = chat_cache_hits_total / chat_cache_requests_total
chat_cache_requests_total = Counter(
    "chat_cache_requests_total",
    "对话缓存请求总数（含 miss）",
    ["tenant_id", "result"],
)

# 待审批电子流数量
approval_pending_count = Gauge(
    "approval_pending_count",
    "待审批电子流数量",
    ["tenant_id"],
)

# 对话消息总量
chat_messages_total = Counter(
    "chat_messages_total",
    "对话消息总量",
    ["tenant_id", "role"],
)

# Celery 队列积压任务数（按队列名分维度：document/embedding/analytics）
celery_queue_length = Gauge(
    "celery_queue_length",
    "Celery 队列积压任务数",
    ["queue"],
)

# 数据库活跃连接数（PostgreSQL pg_stat_activity）
db_active_connections = Gauge(
    "db_active_connections",
    "数据库活跃连接数",
)
