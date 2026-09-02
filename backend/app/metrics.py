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
from typing import Optional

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

# 系统指标：服务调用分布（按引擎维度统计：对话引擎/检索引擎/知识入库/向量库/技能执行/Agent调度）
rag_service_calls_total = Counter(
    "rag_service_calls_total",
    "各引擎模块调用次数",
    ["engine"],
)

# 系统指标：错误类型分布（按错误归因分类：API超时/数据库连接失败/向量检索失败/服务不可用/权限不足/其他）
rag_errors_total = Counter(
    "rag_errors_total",
    "业务错误次数（按归因分类）",
    ["cause"],
)

# 约定的 6 大引擎维度（与 ops/dist 展示顺序一致）
ENGINE_LABELS = ("对话引擎", "检索引擎", "知识入库", "向量库", "技能执行", "Agent调度")
# 约定的错误归因维度
ERROR_CAUSE_LABELS = ("API超时", "数据库连接失败", "向量检索失败", "服务不可用", "权限不足", "其他")


def inc_service(engine: str) -> None:
    """记录一次引擎模块调用（用于服务调用分布）"""
    try:
        rag_service_calls_total.labels(engine=engine).inc()
    except Exception:
        pass


def inc_error(cause: str) -> None:
    """记录一次业务错误（用于错误类型分布）"""
    try:
        rag_errors_total.labels(cause=cause).inc()
    except Exception:
        pass


def classify_error(exc: Optional[BaseException]) -> str:
    """将异常归因为错误类型（API超时/数据库连接失败/向量检索失败/服务不可用/权限不足/其他）"""
    import asyncio
    name = type(exc).__name__ if exc else ""
    msg = str(exc or "")
    if exc is None:
        return "其他"
    if isinstance(exc, asyncio.TimeoutError) or "Timeout" in name or "timed out" in msg or "超时" in msg:
        return "API超时"
    if "milvus" in name.lower() or "Milvus" in msg or "vector" in name.lower() or "embedding" in name.lower() or "Embedding" in name:
        return "向量检索失败"
    if "OperationalError" in name or "connect" in name.lower() or "database" in name.lower() or "数据库" in msg or "connection" in msg.lower():
        return "数据库连接失败"
    if "Forbidden" in name or "PermissionError" in name or "401" in msg or "403" in msg or "权限" in msg:
        return "权限不足"
    if "Unavailable" in name or "503" in msg or "不可用" in msg:
        return "服务不可用"
    return "其他"
