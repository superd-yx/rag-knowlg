"""验证业务 Prometheus 指标定义的单元测试

防止命名冲突 bug 回归（前序会话曾出现 chat_messages_total Counter
误写为 "chat_cache_hits_total" 的 bug）。
"""
from prometheus_client import REGISTRY

from app.metrics import (
    rag_ttft_seconds,
    chat_cache_hits_total,
    approval_pending_count,
    chat_messages_total,
    celery_queue_length,
    db_active_connections,
)


def test_metric_names_unique():
    """所有业务指标的 metric name 必须唯一（防止命名冲突 bug 回归）"""
    metrics = [
        rag_ttft_seconds,
        chat_cache_hits_total,
        approval_pending_count,
        chat_messages_total,
        celery_queue_length,
        db_active_connections,
    ]
    names = [m._name for m in metrics]
    assert len(names) == len(set(names)), f"指标名冲突: {names}"
    # 显式断言关键名
    assert chat_cache_hits_total._name == "chat_cache_hits_total"
    assert chat_messages_total._name == "chat_messages_total"
    assert rag_ttft_seconds._name == "rag_ttft_seconds"
    assert celery_queue_length._name == "celery_queue_length"
    assert db_active_connections._name == "db_active_connections"
    assert approval_pending_count._name == "approval_pending_count"


def test_metric_labels():
    """验证关键指标的标签维度齐全"""
    assert "tenant_id" in rag_ttft_seconds._labelnames
    assert "cache_type" in chat_cache_hits_total._labelnames
    assert "tenant_id" in chat_cache_hits_total._labelnames
    assert "tenant_id" in approval_pending_count._labelnames
    assert "tenant_id" in chat_messages_total._labelnames
    assert "role" in chat_messages_total._labelnames
    assert "queue" in celery_queue_length._labelnames


def test_metrics_registered_in_default_registry():
    """验证指标已注册到默认 REGISTRY，可被 /metrics 端点暴露"""
    expected_names = [
        "rag_ttft_seconds",
        "chat_cache_hits_total",
        "approval_pending_count",
        "chat_messages_total",
        "celery_queue_length",
        "db_active_connections",
    ]
    for name in expected_names:
        assert name in REGISTRY._names_to_collectors, (
            f"指标 {name} 未注册到默认 REGISTRY，/metrics 端点无法暴露"
        )


def test_metric_types_correct():
    """验证指标类型符合预期（Histogram/Counter/Gauge）"""
    from prometheus_client import Histogram, Counter, Gauge

    assert isinstance(rag_ttft_seconds, Histogram)
    assert isinstance(chat_cache_hits_total, Counter)
    assert isinstance(approval_pending_count, Gauge)
    assert isinstance(chat_messages_total, Counter)
    assert isinstance(celery_queue_length, Gauge)
    assert isinstance(db_active_connections, Gauge)
