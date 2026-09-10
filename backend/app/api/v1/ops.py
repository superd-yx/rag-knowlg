"""
运维管控平台 API：监控 / CI-CD / 测试 / 配置 / 审计日志
"""
import asyncio
import csv
import io
import json
import logging
import os
import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import Integer, and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import PermissionChecker
from app.models.analytics import AuditLog
from app.models.audit import AuditAlert, AuditReport, AuditRetentionHold, AuditRule
from app.models.chat import ChatTrace
from app.models.ops import (
    BackupRecord,
    DeployHistory,
    Incident,
    MonitorPanel,
    OpsConfig,
    TestBaseLine,
    TestCase,
    TestRun,
    TestSuite,
)
from app.models.user import User
from app.schemas import (
    ApiResponse,
    IncidentAddTimelineRequest,
    IncidentCreateRequest,
    IncidentResponse,
    IncidentUpdateRequest,
    MonitorPanelCreateRequest,
    MonitorPanelResponse,
    MonitorPanelUpdateRequest,
    to_utc_iso,
)

router = APIRouter()

logger = logging.getLogger("app.ops")


# ==================== 租户隔离辅助（C 组：运维测试 / 对话链路） ====================

def _effective_tenant(current_user: dict):
    """当前生效租户：显式切换优先，否则归租户；super_admin 无租户时为 None（平台级）"""
    switched = current_user.get("switched_tenant_id")
    if switched:
        return uuid.UUID(str(switched))
    tid = current_user.get("tenant_id")
    return uuid.UUID(str(tid)) if tid else None


def _tenant_where(model, current_user: dict):
    """构造租户隔离 where 条件。

    - 显式切换租户：按切换租户过滤
    - 平台级 super_admin（无归属租户）：返回 None（全局可见）
    - 归属租户的 admin/user：按自身租户过滤
    - 无租户的普通用户：返回恒假条件（不可见任何数据）
    """
    switched = current_user.get("switched_tenant_id")
    if switched:
        return model.tenant_id == uuid.UUID(str(switched))
    role = current_user.get("role")
    tid = current_user.get("tenant_id")
    if role == "super_admin" and not tid:
        return None
    if not tid:
        return model.tenant_id == uuid.UUID(int=0)  # 任何有效租户 id 都不等于 0，等价于空
    return model.tenant_id == uuid.UUID(str(tid))


# ==================== 配置中心租户隔离辅助（D 组：租户覆盖 + 全局默认回退） ====================

def _config_tenant_scope(current_user: dict) -> uuid.UUID | None:
    """配置中心读取视角的租户作用域。

    - 显式切换租户（X-Tenant-Id）：按切换租户
    - 否则取 current_user 归属租户；super_admin 无归属租户 → None（平台全局视角，仅见全局默认）
    """
    switched = current_user.get("switched_tenant_id")
    if switched:
        return uuid.UUID(str(switched))
    tid = current_user.get("tenant_id")
    return uuid.UUID(str(tid)) if tid else None


def _require_config_admin(current_user: dict) -> None:
    """配置中心写操作仅允许 admin / super_admin（显式兜底，防止权限码扩展引入低权限角色）"""
    if current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="仅管理员可配置")


def _config_target_tenant(current_user: dict, tenant_id: uuid.UUID | None) -> uuid.UUID | None:
    """配置中心写操作的目标租户。

    - 仅 super_admin 可显式指定 tenant_id（未指定 → 自身归属租户；无归属 → None=写全局默认）
    - admin 忽略显式 tenant_id，固定写入自身租户（含 X-Tenant-Id 切换后租户）
    """
    role = current_user.get("role")
    if role == "super_admin" and tenant_id is not None:
        return tenant_id
    return _config_tenant_scope(current_user)


def _config_scope_filter(model, scope_tid: uuid.UUID | None):
    """按读取视角构造租户过滤：租户级 + 全局默认（scope_tid=None 时仅全局默认）"""
    if scope_tid is None:
        return model.tenant_id.is_(None)
    return or_(model.tenant_id == scope_tid, model.tenant_id.is_(None))


async def _config_rows_for_scope(db: AsyncSession, category: str, scope_tid: uuid.UUID | None) -> list:
    """读取某分类配置：按租户作用域过滤（租户级 + 全局默认），同 key 租户级优先覆盖全局。

    返回按 updated_at 倒序的 OpsConfig 行列表（租户覆盖后的去重结果）。
    """
    q = (
        select(OpsConfig)
        .where(and_(OpsConfig.category == category, _config_scope_filter(OpsConfig, scope_tid)))
        .order_by(OpsConfig.updated_at.desc())
    )
    rows = (await db.execute(q)).scalars().all()
    # 租户覆盖全局：同 (category,key) 存在租户级记录时丢弃全局记录
    tenant_keys = {r.key for r in rows if r.tenant_id is not None}
    return [r for r in rows if not (r.tenant_id is None and r.key in tenant_keys)]


def _config_upsert_where(category: str, key: str, scope_tid: uuid.UUID | None):
    """upsert 查重条件：精确匹配目标租户（scope_tid=None 时匹配全局 NULL 行）"""
    cond = and_(OpsConfig.category == category, OpsConfig.key == key)
    if scope_tid is None:
        return and_(cond, OpsConfig.tenant_id.is_(None))
    return and_(cond, OpsConfig.tenant_id == scope_tid)


# ==================== 3.1.1 监控接口 ====================


async def _prometheus_query(query: str) -> Any:
    """异步查询 Prometheus HTTP API (/api/v1/query)"""
    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(
            f"{settings.PROMETHEUS_URL}/api/v1/query",
            params={"query": query},
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "success":
            return []
        return data["data"].get("result", [])


async def _prometheus_query_range(query: str, start: float, end: float, step: str) -> list:
    """异步查询 Prometheus range API (/api/v1/query_range)

    用于获取时序数据（如 API 调用趋势），一次请求返回多时点值。
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{settings.PROMETHEUS_URL}/api/v1/query_range",
                params={"query": query, "start": start, "end": end, "step": step},
            )
            resp.raise_for_status()
            data = resp.json()
            if data.get("status") != "success":
                return []
            return data["data"].get("result", [])
    except Exception:
        return []


async def _prometheus_series(query: str, hours: int, step: str = "") -> list:
    """Prometheus range query → 浮点序列列表（无数据返回 []，供 Sparkline 使用）"""
    if not step:
        step = "1h" if hours <= 24 else ("3h" if hours <= 72 else "6h")
    now_dt = datetime.now(UTC)
    start_ts = now_dt.timestamp() - hours * 3600
    result = await _prometheus_query_range(query, start_ts, now_dt.timestamp(), step)
    if not result:
        return []
    values = result[0].get("values", [])
    out = []
    for _, v in values:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            continue
    return out


def _bytes_display(size: float | None) -> str:
    """字节数 → 可读字符串（B/KB/MB/GB）"""
    if size is None:
        return "-"
    size = float(size)
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.2f} GB"
    if size >= 1024 ** 2:
        return f"{size / 1024 ** 2:.2f} MB"
    if size >= 1024:
        return f"{size / 1024:.2f} KB"
    return f"{size:.0f} B"


async def _prometheus_instant_float(query: str) -> float | None:
    """Prometheus 瞬时查询 → 单个浮点值（无数据/异常返回 None）"""
    try:
        result = await _prometheus_query(query)
        if not result:
            return None
        raw = result[0].get("value", [0, ""])
        val = float(raw[1])
        # NaN/Inf 兜底为 None
        if val != val:
            return None
        return val
    except Exception:
        return None


async def _alertmanager_alerts() -> tuple[list, str | None]:
    """查询 Alertmanager 活跃告警 (/api/v2/alerts)

    返回 (alerts, error_message)：
    - 成功：返回 (告警列表, None)
    - 失败：返回 ([], 错误信息)，便于前端区分"无告警"与"Alertmanager 不可达"
    """
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.ALERTMANAGER_URL}/api/v2/alerts")
            resp.raise_for_status()
            return resp.json(), None
    except Exception as e:
        from app.core.logging import logger
        logger.warning(f"[alertmanager] 查询活跃告警失败: {e}")
        return [], str(e)


@router.get("/monitoring/overview", response_model=ApiResponse)
async def monitoring_overview(
    hours: int = Query(24, ge=1, le=720, description="TTFT P95 与缓存命中率的时间窗口（小时）"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """关键指标概览：聚合 Docker socket + PostgreSQL + Prometheus 多源数据"""
    from app.core.logging import logger
    try:
        # 服务健康：优先用 Docker socket 聚合容器健康状态（与下方服务实例列表统一数据源）
        # total 统计所有容器（含异常状态 restarting/exited/unhealthy），up 仅统计 running 且 healthy 的
        try:
            from app.core.docker_client import list_containers
            # include_all=True: 与服务实例列表口径一致，包含 exited/dead/restarting 容器
            containers = await list_containers(include_all=True)
            services_total = len(containers)
            # health 可能是 dict（如 {'Status': 'healthy', 'FailingStreak': 0}）或 string
            # running 且 (health=healthy 或 无 healthcheck) 都算 up
            def _is_healthy(c: dict) -> bool:
                if c.get("status") != "running":
                    return False  # 非 running 状态（restarting/exited 等）不算 up
                h = c.get("health")
                if h is None:
                    return True  # 无 healthcheck 字段，running 即视为 up
                if isinstance(h, dict):
                    status = h.get("Status") or h.get("status")
                    return status in ("healthy", "none", "no-healthcheck", None)
                if isinstance(h, str):
                    return h in ("healthy", "none", "no-healthcheck", "")
                return False

            services_up = sum(1 for c in containers if _is_healthy(c))
        except Exception as e:
            logger.warning(f"[monitoring.overview] Docker socket 不可用，降级到 Prometheus up: {e}")
            up_result = await _prometheus_query("up")
            services_up = sum(1 for r in up_result if r.get("value", [0, "0"])[1] == "1")
            services_total = len(up_result)

        # TTFT P95：优先用 PostgreSQL chat_messages.ttft_ms 查询（可靠，不依赖活跃流量）
        ttft_p95_ms = None
        try:
            ttft_row = (await db.execute(
                text(f"""
                    SELECT PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY ttft_ms) AS p95
                    FROM chat_messages
                    WHERE ttft_ms > 0 AND created_at >= NOW() - INTERVAL '{hours} hours'
                """)
            )).first()
            if ttft_row and ttft_row[0] is not None:
                ttft_p95_ms = float(ttft_row[0])
        except Exception as e:
            logger.warning(f"[monitoring.overview] 查询 TTFT P95 失败，降级到 Prometheus: {e}")
            ttft_result = await _prometheus_query(
                'histogram_quantile(0.95, sum by (le) (rate(rag_ttft_seconds_bucket[5m])))'
            )
            if ttft_result:
                try:
                    ttft_p95_ms = float(ttft_result[0]["value"][1]) * 1000
                except (KeyError, IndexError, ValueError):
                    pass

        # 缓存命中率：优先用 PostgreSQL chat_traces 表查询 cache 节点状态
        cache_hit_rate = None
        try:
            cache_row = (await db.execute(
                text(f"""
                    SELECT
                        COUNT(DISTINCT trace_id) FILTER (WHERE status = 'success') AS hits,
                        COUNT(DISTINCT trace_id) AS total
                    FROM chat_traces
                    WHERE node_name IN ('cache_exact', 'cache_semantic')
                      AND created_at >= NOW() - INTERVAL '{hours} hours'
                """)
            )).first()
            if cache_row and cache_row[1] and cache_row[1] > 0:
                cache_hit_rate = float(cache_row[0]) / float(cache_row[1])
        except Exception as e:
            logger.warning(f"[monitoring.overview] 查询缓存命中率失败，降级到 Prometheus: {e}")
            hits_result = await _prometheus_query("sum(rate(chat_cache_hits_total[5m]))")
            reqs_result = await _prometheus_query("sum(rate(chat_cache_requests_total[5m]))")
            hits = float(hits_result[0]["value"][1]) if hits_result else 0
            reqs = float(reqs_result[0]["value"][1]) if reqs_result else 0
            cache_hit_rate = (hits / reqs) if reqs > 0 else None

        # Celery 队列积压
        celery_result = await _prometheus_query("sum(celery_queue_length)")
        celery_backlog = int(float(celery_result[0]["value"][1])) if celery_result else 0

        # DB 活跃连接数
        db_result = await _prometheus_query("db_active_connections")
        db_connections = int(float(db_result[0]["value"][1])) if db_result else 0

        # 待审批电子流
        approval_result = await _prometheus_query("sum(approval_pending_count)")
        approval_pending = int(float(approval_result[0]["value"][1])) if approval_result else 0

        # 活跃告警：排除 info 级别（信息类告警不计入统计）和已静默（suppressed，视为已处理）
        alerts, alerts_err = await _alertmanager_alerts()
        active_alerts_list = [
            a for a in alerts
            if a.get("status", {}).get("state") != "suppressed"
            and a.get("labels", {}).get("severity") != "info"
        ]
        active_alerts = len(active_alerts_list)
        critical_alerts = sum(1 for a in active_alerts_list if a.get("labels", {}).get("severity") == "critical")

        # ---- 趋势序列（Sparkline，B 批补齐真实数据；无数据返回空数组，前端不渲染） ----
        # 服务健康趋势：up==1 的探针数随时间变化
        services_trend = await _prometheus_series("count(up == 1)", hours)
        # 活跃告警趋势：firing 告警数（Alertmanager 无历史，依赖 Prometheus ALERTS 指标）
        alerts_trend = await _prometheus_series('count(ALERTS{firing="1"})', hours)
        # Celery 队列积压趋势
        celery_trend = await _prometheus_series("sum(celery_queue_length)", hours)
        # DB 活跃连接数趋势
        db_trend = await _prometheus_series("db_active_connections", hours)

        # TTFT P95 趋势（PostgreSQL 按小时桶）
        ttft_trend = []
        try:
            ttft_rows = (await db.execute(text(
                f"SELECT date_trunc('hour', created_at) AS bucket, "
                f"PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY ttft_ms) AS p95 "
                f"FROM chat_messages WHERE ttft_ms > 0 "
                f"AND created_at >= NOW() - INTERVAL '{hours} hours' "
                f"GROUP BY bucket ORDER BY bucket"
            ))).all()
            ttft_trend = [float(r[1]) for r in ttft_rows if r[1] is not None]
        except Exception as e:
            logger.warning(f"[monitoring.overview] TTFT 趋势查询失败: {e}")

        # 缓存命中率趋势（PostgreSQL 按小时桶）
        cache_trend = []
        try:
            cache_rows = (await db.execute(text(
                f"SELECT date_trunc('hour', created_at) AS bucket, "
                f"COUNT(DISTINCT trace_id) FILTER (WHERE status = 'success') AS hits, "
                f"COUNT(DISTINCT trace_id) AS total "
                f"FROM chat_traces WHERE node_name IN ('cache_exact', 'cache_semantic') "
                f"AND created_at >= NOW() - INTERVAL '{hours} hours' "
                f"GROUP BY bucket ORDER BY bucket"
            ))).all()
            cache_trend = [float(r[1]) / float(r[2]) for r in cache_rows if r[2] and r[2] > 0]
        except Exception as e:
            logger.warning(f"[monitoring.overview] 缓存命中趋势查询失败: {e}")

        # ---- QPS / 平均响应时间 / 错误率（Prometheus，5 分钟瞬时速率） ----
        qps = await _prometheus_instant_float("sum(rate(http_requests_total[5m]))")
        if qps is None:
            qps = 0.0

        avg_response_time_s = await _prometheus_instant_float(
            "sum(rate(http_request_duration_seconds_sum[5m])) / sum(rate(http_request_duration_seconds_count[5m]))"
        )
        avg_response_time_ms = round(avg_response_time_s * 1000, 2) if avg_response_time_s is not None else None

        error_rate = await _prometheus_instant_float(
            'sum(rate(http_requests_total{status=~"5.."}[5m])) / sum(rate(http_requests_total[5m]))'
        )
        if error_rate is None:
            error_rate = 0.0

        # 活跃对话：最近 5 分钟有消息交互的会话数（PostgreSQL）
        active_conversations = 0
        try:
            conv_row = (await db.execute(text(
                "SELECT COUNT(DISTINCT session_id) FROM chat_messages "
                "WHERE created_at >= NOW() - INTERVAL '5 minutes'"
            ))).first()
            if conv_row and conv_row[0] is not None:
                active_conversations = int(conv_row[0])
        except Exception as e:
            logger.warning(f"[monitoring.overview] 活跃对话查询失败: {e}")

        # ---- 新指标趋势序列（Sparkline） ----
        qps_trend = await _prometheus_series("sum(rate(http_requests_total[5m]))", hours)
        resp_time_trend = await _prometheus_series(
            "sum(rate(http_request_duration_seconds_sum[5m])) / sum(rate(http_request_duration_seconds_count[5m]))",
            hours,
        )
        error_rate_trend = await _prometheus_series(
            'sum(rate(http_requests_total{status=~"5.."}[5m])) / sum(rate(http_requests_total[5m]))',
            hours,
        )
        # 活跃对话趋势：按小时桶聚合
        conv_trend: list = []
        try:
            conv_rows = (await db.execute(text(
                f"SELECT date_trunc('hour', created_at) AS bucket, "
                f"COUNT(DISTINCT session_id) AS cnt "
                f"FROM chat_messages WHERE created_at >= NOW() - INTERVAL '{hours} hours' "
                f"GROUP BY bucket ORDER BY bucket"
            ))).all()
            conv_trend = [int(r[1]) for r in conv_rows if r[1] is not None]
        except Exception as e:
            logger.warning(f"[monitoring.overview] 活跃对话趋势查询失败: {e}")

        return ApiResponse(data={
            "services": {"up": services_up, "total": services_total},
            "ttft_p95_ms": round(ttft_p95_ms, 2) if ttft_p95_ms is not None else None,
            "cache_hit_rate": round(cache_hit_rate, 4) if cache_hit_rate is not None else None,
            "celery_backlog": celery_backlog,
            "db_connections": db_connections,
            "approval_pending": approval_pending,
            "active_alerts": active_alerts,
            "critical_alerts": critical_alerts,
            "alerts_error": alerts_err,
            "qps": round(qps, 2),
            "avg_response_time_ms": avg_response_time_ms,
            "error_rate": round(error_rate, 4),
            "active_conversations": active_conversations,
            # 趋势序列（Sparkline 数据）
            "services_trend": services_trend,
            "alerts_trend": alerts_trend,
            "ttft_trend": ttft_trend,
            "cache_trend": cache_trend,
            "celery_trend": celery_trend,
            "db_trend": db_trend,
            "qps_trend": qps_trend,
            "resp_time_trend": resp_time_trend,
            "error_rate_trend": error_rate_trend,
            "conv_trend": conv_trend,
        })
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"监控查询失败: {e}")


@router.get("/monitoring/system", response_model=ApiResponse)
async def monitoring_system(
    hours: int = Query(24, ge=1, le=168, description="API 调用趋势的时间窗口（小时）"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """系统监控指标：错误率 / 存储使用量 / 存储使用率 / API 调用趋势

    数据源：
    - 错误率：http_requests_total{status=~"5.."}（prometheus-fastapi-instrumentator）
    - 存储使用量：直接查 PostgreSQL pg_database_size()（不依赖 postgres-exporter）
    - 存储使用率：node_filesystem_*_bytes（node-exporter）
    - API 调用趋势：http_requests_total range query
    """
    error_rate = None
    storage_usage_bytes = None
    storage_usage_rate = None
    api_call_trend: list = []

    try:
        # 错误率：5xx 占总请求比例（5 分钟瞬时速率）
        err_result = await _prometheus_query(
            'sum(rate(http_requests_total{status=~"5.."}[5m])) / sum(rate(http_requests_total[5m]))'
        )
        if err_result:
            try:
                val = float(err_result[0]["value"][1])
                # Prometheus 对 0/0 返回 NaN，需兜底为 0
                error_rate = 0.0 if val != val else val  # NaN 检测
            except (KeyError, IndexError, ValueError):
                error_rate = None
        if error_rate is None:
            error_rate = 0.0
    except Exception:
        error_rate = None

    try:
        # 存储使用量：直接查 PostgreSQL pg_database_size()（更可靠，不依赖 postgres-exporter）
        db_size_row = await db.execute(text("SELECT pg_database_size(current_database())"))
        size_bytes = db_size_row.scalar_one_or_none()
        if size_bytes is not None:
            storage_usage_bytes = int(size_bytes)
    except Exception:
        storage_usage_bytes = None

    try:
        # 存储使用率：1 - 可用/总容量（用 max 聚合避免 node-exporter 容器多 mountpoint 干扰）
        fs_rate_result = await _prometheus_query(
            '1 - (max(node_filesystem_avail_bytes{fstype="ext4"}) '
            '/ max(node_filesystem_size_bytes{fstype="ext4"}))'
        )
        if fs_rate_result:
            try:
                storage_usage_rate = float(fs_rate_result[0]["value"][1])
                # 限制在 0~1 范围内（避免 Prometheus 返回 NaN 或越界）
                if storage_usage_rate < 0:
                    storage_usage_rate = 0.0
                elif storage_usage_rate > 1:
                    storage_usage_rate = 1.0
            except (KeyError, IndexError, ValueError):
                storage_usage_rate = None
    except Exception:
        storage_usage_rate = None

    try:
        # API 调用趋势：range query 获取时序数据
        now_dt = datetime.now(UTC)
        start_ts = now_dt.timestamp() - hours * 3600
        end_ts = now_dt.timestamp()
        # step 根据 hours 自适应：≤24h 用 30m，≤72h 用 1h，否则用 3h
        if hours <= 24:
            step = "30m"
        elif hours <= 72:
            step = "1h"
        else:
            step = "3h"
        trend_result = await _prometheus_query_range(
            'sum(rate(http_requests_total[5m]))',
            start_ts,
            end_ts,
            step,
        )
        # range query 返回 [{"metric": {}, "values": [[unix_ts, "value_str"], ...]}]
        if trend_result:
            values = trend_result[0].get("values", [])
            for ts, val_str in values:
                try:
                    cnt = float(val_str)
                    iso_ts = datetime.fromtimestamp(ts, tz=UTC).isoformat()
                    api_call_trend.append({"timestamp": iso_ts, "count": cnt})
                except (ValueError, TypeError):
                    continue
    except Exception:
        api_call_trend = []

    return ApiResponse(data={
        "error_rate": error_rate,
        "storage_usage_bytes": storage_usage_bytes,
        "storage_usage_rate": storage_usage_rate,
        "api_call_trend": api_call_trend,
        "query_time_range_hours": hours,
    })


@router.get("/monitoring/resources", response_model=ApiResponse)
async def monitoring_resources(
    hours: int = Query(6, ge=1, le=168, description="资源趋势的时间窗口（小时）"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """资源使用趋势：CPU / 内存 / 磁盘 / 网络

    使用 Prometheus range query 获取时序数据，展示过去 N 小时的资源趋势。
    数据源：Prometheus container_* / node_* 指标。
    """
    from app.core.logging import logger

    now_dt = datetime.now(UTC)
    start_ts = now_dt.timestamp() - hours * 3600
    end_ts = now_dt.timestamp()
    # step 自适应
    if hours <= 6:
        step = "5m"
    elif hours <= 24:
        step = "15m"
    elif hours <= 72:
        step = "1h"
    else:
        step = "3h"

    def _parse_range_result(result: list) -> list:
        """将 Prometheus range query 结果转为 [{timestamp, value}]"""
        if not result:
            return []
        values = result[0].get("values", [])
        return [
            {"timestamp": datetime.fromtimestamp(ts, tz=UTC).isoformat(), "value": float(val_str)}
            for ts, val_str in values
            if val_str.lower() not in ("nan", "+inf", "-inf")
        ]

    cpu_trend = []
    memory_trend = []
    disk_trend = []
    network_trend = []
    gpu_trend = []

    async def _try_query_range(queries: list[str]) -> list:
        """依次尝试多个 Prometheus 指标（如 DCGM / nvidia exporter），返回首个非空结果"""
        for q in queries:
            try:
                r = await _prometheus_query_range(q, start_ts, end_ts, step)
                if r:
                    return _parse_range_result(r)
            except Exception:
                continue
        return []

    async def _try_instant(queries: list[str]):
        """依次尝试多个 instant 查询，返回首个非 None 值"""
        for q in queries:
            try:
                v = await _prometheus_instant_float(q)
                if v is not None:
                    return v
            except Exception:
                continue
        return None

    # 单机部署：统一走 node-exporter 主机级指标（本机即"整个集群"）
    # CPU：非 idle 累计速率（已用核秒）+ 总核数
    try:
        cpu_result = await _prometheus_query_range(
            'sum(rate(node_cpu_seconds_total{mode!="idle"}[5m]))',
            start_ts, end_ts, step,
        )
        cpu_trend = _parse_range_result(cpu_result)
    except Exception as e:
        logger.warning(f"[monitoring.resources] CPU 查询失败: {e}")

    try:
        # 内存使用量（节点级别，总 - 可用）
        mem_result = await _prometheus_query_range(
            '(node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes)',
            start_ts, end_ts, step,
        )
        memory_trend = _parse_range_result(mem_result)
    except Exception as e:
        logger.warning(f"[monitoring.resources] 内存查询失败: {e}")

    try:
        # 磁盘使用率（节点级别）
        disk_result = await _prometheus_query_range(
            'max((node_filesystem_size_bytes{fstype="ext4"} - node_filesystem_avail_bytes{fstype="ext4"}) / node_filesystem_size_bytes{fstype="ext4"})',
            start_ts, end_ts, step,
        )
        disk_trend = _parse_range_result(disk_result)
    except Exception as e:
        logger.warning(f"[monitoring.resources] 磁盘查询失败: {e}")

    try:
        # 网络 IO（节点接收字节速率）
        net_result = await _prometheus_query_range(
            'sum(rate(node_network_receive_bytes_total[5m]))',
            start_ts, end_ts, step,
        )
        network_trend = _parse_range_result(net_result)
    except Exception as e:
        logger.warning(f"[monitoring.resources] 网络查询失败: {e}")

    # ---- 当前使用量/百分比（供 ResourceItem 进度条） ----
    # CPU：已用核数 / 机器总核数（node-exporter，单机汇总）
    cpu_used_cores = await _prometheus_instant_float(
        'sum(rate(node_cpu_seconds_total{mode!="idle"}[5m]))'
    )
    cpu_total_cores = await _prometheus_instant_float(
        'count(node_cpu_seconds_total{mode="idle"})'
    )
    cpu_pct = (cpu_used_cores / cpu_total_cores * 100) if (cpu_used_cores is not None and cpu_total_cores) else None
    # 内存：节点总内存 - 可用内存 = 已用
    mem_total_bytes = await _prometheus_instant_float("node_memory_MemTotal_bytes")
    mem_avail_bytes = await _prometheus_instant_float("node_memory_MemAvailable_bytes")
    mem_used_bytes = (mem_total_bytes - mem_avail_bytes) if (mem_total_bytes is not None and mem_avail_bytes is not None) else None
    mem_pct = (mem_used_bytes / mem_total_bytes * 100) if (mem_used_bytes is not None and mem_total_bytes) else None
    # 磁盘：已用 / 总量（节点级别）
    disk_used_bytes = await _prometheus_instant_float(
        'max((node_filesystem_size_bytes{fstype="ext4"} - node_filesystem_avail_bytes{fstype="ext4"}))'
    )
    disk_total_bytes = await _prometheus_instant_float(
        'max(node_filesystem_size_bytes{fstype="ext4"})'
    )
    disk_pct = (disk_used_bytes / disk_total_bytes * 100) if (disk_used_bytes is not None and disk_total_bytes) else None
    # 网络：接收速率（bytes/s）
    net_rate = await _prometheus_instant_float(
        'sum(rate(node_network_receive_bytes_total[5m]))'
    )

    # ---- GPU（可选）：nvidia-smi 直采（容器挂载 NVIDIA GPU 时优先）→ Prometheus DCGM/nvidia exporter 回退 ----
    def _nvidia_smi_gpu():
        """通过 nvidia-smi 采集 GPU 使用率与显存（MiB→字节）；无 GPU/失败返回 None

        利用率取短窗口多次采样的最大值：瞬时利用率突刺短（一次推理仅数秒），
        单次采样易落在空闲间隙读出 0，多次采样取 max 更贴近真实负载。
        """
        try:
            import subprocess
            import time
            best_pct = 0.0
            used = 0.0
            total = 0.0
            for _ in range(3):
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=5,
                )
                if out.returncode == 0 and out.stdout.strip():
                    parts = [p.strip() for p in out.stdout.strip().splitlines()[0].split(",")]
                    if len(parts) >= 3:
                        pct = float(parts[0])
                        used = float(parts[1]) * 1024 * 1024
                        total = float(parts[2]) * 1024 * 1024
                        if pct > best_pct:
                            best_pct = pct
                time.sleep(0.4)
            if total <= 0:
                return None
            return {"pct": best_pct, "used": used, "total": total}
        except Exception:
            return None

    gpu_smi = _nvidia_smi_gpu()
    if gpu_smi:
        gpu_pct = gpu_smi["pct"]
        gpu_mem_used = gpu_smi["used"]
        gpu_mem_total = gpu_smi["total"]
        # 瞬时采集写入单点趋势，供数据看板取末值显示
        gpu_trend = [{"timestamp": now_dt.isoformat(), "value": gpu_pct}]
    else:
        gpu_pct = await _try_instant([
            'avg(DCGM_FI_DEV_GPU_UTIL)', 'avg(nvidia_gpu_utilization)',
        ])
        gpu_trend = await _try_query_range([
            'avg(DCGM_FI_DEV_GPU_UTIL)', 'avg(nvidia_gpu_utilization)',
        ])
        gpu_mem_used = await _try_instant([
            'sum(DCGM_FI_DEV_FB_USED)', 'sum(nvidia_gpu_memory_used_bytes)',
        ])
        gpu_mem_total = await _try_instant([
            'sum(DCGM_FI_DEV_FB_TOTAL)', 'sum(nvidia_gpu_memory_total_bytes)',
        ])

    current = {
        "cpu": {
            "pct": round(cpu_pct, 1) if cpu_pct is not None else None,
            "used": f"{cpu_used_cores:.2f} 核" if cpu_used_cores is not None else None,
            "total": f"{cpu_total_cores:.0f} 核" if cpu_total_cores else None,
        },
        "memory": {
            "pct": round(mem_pct, 1) if mem_pct is not None else None,
            "used": _bytes_display(mem_used_bytes),
            "total": _bytes_display(mem_total_bytes),
        },
        "disk": {
            "pct": round(disk_pct, 1) if disk_pct is not None else None,
            "used": _bytes_display(disk_used_bytes),
            "total": _bytes_display(disk_total_bytes),
        },
        "network": {
            "pct": None,
            "used": f"{net_rate / 1024 / 1024:.2f} MB/s" if net_rate is not None else None,
            "total": None,
        },
        "gpu": {
            "pct": round(gpu_pct, 1) if gpu_pct is not None else None,
            "used": _bytes_display(gpu_mem_used),
            "total": _bytes_display(gpu_mem_total),
        },
    }

    return ApiResponse(data={
        "cpu_trend": cpu_trend,
        "memory_trend": memory_trend,
        "disk_trend": disk_trend,
        "network_trend": network_trend,
        "gpu_trend": gpu_trend,
        "current": current,
        "query_time_range_hours": hours,
    })


@router.get("/monitoring/alerts", response_model=ApiResponse)
async def monitoring_alerts(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """当前活跃告警列表（代理 Alertmanager API）

    返回字段：
    - items: 告警列表
    - total: 数量
    - error: 查询失败时的错误信息（用于前端区分"无告警"与"Alertmanager 不可达"）
    """
    alerts, alerts_err = await _alertmanager_alerts()
    items = []
    for a in alerts:
        labels = a.get("labels", {})
        annotations = a.get("annotations", {})
        starts_at = a.get("startsAt", "")
        items.append({
            "name": labels.get("alertname", ""),
            "severity": labels.get("severity", "warning"),
            "state": a.get("status", {}).get("state", ""),
            "summary": annotations.get("summary", ""),
            "description": annotations.get("description", ""),
            "starts_at": starts_at,
            "labels": labels,
        })
    return ApiResponse(data={"items": items, "total": len(items), "error": alerts_err})


@router.get("/monitoring/services", response_model=ApiResponse)
async def monitoring_services(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """服务实例列表与健康状态（Docker 容器视角）

    返回每个容器的：name/service/image/status/health/health_label/ports/started_at
    health_label: running / failed / unhealthy / starting / restarting / paused / created
    """
    from app.core.docker_client import list_containers
    try:
        items = await list_containers(include_all=True)
    except Exception as e:
        # docker.sock 不可用或权限不足时降级返回错误
        return ApiResponse(data={"items": [], "total": 0, "error": f"Docker 查询失败: {str(e)}"})
    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/monitoring/services/{service_name}/logs")
async def download_service_logs(
    service_name: str,
    tail: int = Query(1000, ge=1, le=10000, description="取最近 N 行日志"),
    authorization: str | None = Header(None),
    token: str | None = Query(None, description="短期文件访问 token（浏览器 a 标签下载时使用）"),
):
    """下载服务实例运行日志（纯文本流）

    鉴权双模式：Authorization Bearer header 优先，否则 ?token= 短期文件访问 token
    返回 Content-Disposition: attachment，浏览器直接下载 .log 文件
    """
    # 鉴权：复用与 download_item_file 一致的双模式逻辑（header / 短期 token）
    from app.core.database import async_session_factory
    from app.core.security import get_current_user, verify_file_access_token
    from app.models.user import User
    current_user: dict = None
    if authorization and authorization.lower().startswith("bearer "):
        bearer_token = authorization.split(" ", 1)[1].strip()
        current_user = await get_current_user(bearer_token)
    elif token:
        user_id = verify_file_access_token(token)
        try:
            user_uuid = uuid.UUID(user_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=401, detail="文件访问 token 已过期")
        async with async_session_factory() as db:
            result = await db.execute(select(User).where(User.id == user_uuid))
            user = result.scalar_one_or_none()
            if not user or user.status != "active":
                raise HTTPException(status_code=401, detail="文件访问 token 已过期")
            current_user = {
                "user_id": str(user.id),
                "tenant_id": str(user.tenant_id) if user.tenant_id else None,
                "role": user.role,
            }
    else:
        raise HTTPException(status_code=401, detail="未提供认证信息")

    # 权限校验：ops:view
    user_role = current_user.get("role", "")
    # 复用与 PermissionChecker 相同的宽松判定（super_admin/admin 直通）
    if user_role not in {"super_admin", "admin", "ops", "operator"}:
        raise HTTPException(status_code=403, detail="无 ops:view 权限")

    from app.core.docker_client import get_container_logs
    try:
        logs = await get_container_logs(service_name, tail=tail)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取日志失败: {str(e)}")

    # 生成文件名：{service}_{timestamp}.log
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    filename = f"{service_name}_{ts}.log"
    # 加上日志头部信息
    header = (
        f"# 服务实例日志: {service_name}\n"
        f"# 拉取时间(UTC): {datetime.utcnow().isoformat()}\n"
        f"# 日志行数: {tail}\n"
        f"# 拉取人: {current_user.get('user_id', '-')}\n"
        f"# =======================================\n\n"
    )
    content = header + logs
    return StreamingResponse(
        iter([content.encode("utf-8")]),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/monitoring/services/{service_name}/diagnose")
async def diagnose_service(
    service_name: str,
    tail: int = Query(500, ge=50, le=5000, description="送入 LLM 的日志行数（截断）"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """AI 诊断服务实例问题（本地 LLM 流式输出）

    拉取容器最近 N 行日志 → 构造诊断 prompt → 调用本地 Qwen2.5-1.5B 流式输出
    返回 SSE 流（text/event-stream），每行格式: data: {chunk}\n\n
    """
    from app.core.docker_client import get_container_by_name, get_container_logs

    # 1. 获取容器元信息 + 日志
    try:
        container_info = await get_container_by_name(service_name)
        if not container_info:
            raise HTTPException(status_code=404, detail=f"未找到容器: {service_name}")
        logs = await get_container_logs(service_name, tail=tail)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取日志失败: {str(e)}")

    # 日志过长截断（避免超出 LLM 上下文）
    max_log_chars = 6000
    if len(logs) > max_log_chars:
        logs = logs[-max_log_chars:]

    # 2. 构造诊断 prompt
    status_text = container_info.get("status_text", "")
    health_label = container_info.get("health_label", "")
    service = container_info.get("service", service_name)

    # system_prompt 走可配置模板（prompt_manager 未配置时回退到代码默认值）
    from app.core.prompt_manager import prompt_manager as _pm
    system_prompt = await _pm.render_prompt("container_diagnose", {"service_name": service_name})
    user_prompt = (
        f"服务名称: {service}\n"
        f"容器状态: {status_text}\n"
        f"健康标签: {health_label}\n"
        f"镜像: {container_info.get('image', '')}\n\n"
        f"以下是该服务最近 {tail} 行日志：\n"
        f"```\n{logs}\n```\n\n"
        f"请分析日志并给出诊断结果与处理建议。如果日志中无明显错误，"
        f"请说明服务运行正常，并指出需要持续关注的指标。"
    )

    # 3. 调用本地 LLM 流式输出
    from app.core.logging import logger

    async def event_generator():
        # 先发送服务元信息
        meta = {
            "service": service,
            "container_name": container_info.get("name", ""),
            "status": container_info.get("status", ""),
            "health_label": health_label,
            "log_lines_analyzed": tail,
        }
        yield f"data: {json.dumps({'type': 'meta', 'data': meta}, ensure_ascii=False)}\n\n"

        # 调用 LLM
        try:
            import httpx as _httpx

            from app.rag.llm_router import TASK_AGENT_DIAGNOSE, get_task_llm_config
            _cfg = get_task_llm_config(TASK_AGENT_DIAGNOSE)
            base_url = _cfg["base_url"]
            api_key = _cfg["api_key"]
            model = _cfg["model"]
            async with _httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream(
                    "POST",
                    f"{base_url}/chat/completions",
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0.2,
                        "max_tokens": 1024,
                        "stream": True,
                    },
                    headers={"Authorization": f"Bearer {api_key}"},
                ) as response:
                    if response.status_code != 200:
                        body = await response.aread()
                        err_msg = f"LLM 调用失败 (HTTP {response.status_code}): {body.decode('utf-8', errors='ignore')[:500]}"
                        logger.error(f"[ai-diagnose] {err_msg}")
                        yield f"data: {json.dumps({'type': 'error', 'data': err_msg}, ensure_ascii=False)}\n\n"
                        return
                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        payload = line[6:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            chunk = json.loads(payload)
                            delta = chunk.get("choices", [{}])[0].get("delta", {})
                            content = delta.get("content")
                            if content:
                                yield f"data: {json.dumps({'type': 'chunk', 'data': content}, ensure_ascii=False)}\n\n"
                        except json.JSONDecodeError:
                            continue
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
        except Exception as e:
            err_msg = f"LLM 调用异常: {str(e)}"
            logger.error(f"[ai-diagnose] {err_msg}")
            yield f"data: {json.dumps({'type': 'error', 'data': err_msg}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # nginx 不缓冲
        },
    )


@router.get("/monitoring/services/{service_name}/structured", response_model=ApiResponse)
async def structured_service_check(
    service_name: str,
    tail: int = Query(200, ge=20, le=2000, description="错误日志取样行数"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """结构式服务诊断：健康检查 + 依赖检查 + 错误日志（非 AI）

    返回四部分：
    - container: 容器元信息（状态/健康/启动时间/镜像）
    - health: 健康检查结论（运行时长、健康标签、端口）
    - dependencies: 基于拓扑推断的依赖与被依赖服务
    - error_logs: 最近 N 行中过滤出的 error/warn/exception 行（含行号）
    """
    from app.core.docker_client import get_container_by_name, get_container_logs

    try:
        container_info = await get_container_by_name(service_name)
        if not container_info:
            raise HTTPException(status_code=404, detail=f"未找到容器: {service_name}")
        raw_logs = await get_container_logs(service_name, tail=tail)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"结构式检查失败: {e}")

    # 错误日志过滤：ERROR / WARN / WARNING / EXCEPTION / TRACEBACK / FAILED
    error_lines = []
    line_no = 0
    for line in raw_logs.splitlines():
        line_no += 1
        upper = line.upper()
        if any(k in upper for k in ("ERROR", "WARNING", "WARN ", "EXCEPTION", "TRACEBACK", " FAILED", "CRITICAL")):
            error_lines.append({"line": line_no, "content": line[:500]})

    # 依赖检查：复用拓扑推断
    from app.core.docker_client import list_containers
    try:
        containers = await list_containers(include_all=True)
        names = {c["name"] for c in containers}
        # 依赖方向：源 → 目标（src 依赖 dst）
        known_deps = [
            ("nginx", "backend"), ("nginx", "frontend"),
            ("backend", "postgres"), ("backend", "redis"), ("backend", "milvus"),
            ("backend", "elasticsearch"), ("backend", "neo4j"), ("backend", "minio"), ("backend", "ollama"),
            ("celery", "postgres"), ("celery", "redis"), ("celery", "milvus"),
            ("celery", "elasticsearch"),
            ("prometheus", "postgres"), ("prometheus", "redis"), ("prometheus", "backend"),
            ("grafana", "prometheus"), ("alertmanager", "prometheus"),
            ("milvus", "etcd"), ("milvus", "minio"),
        ]
        name = container_info.get("name", service_name)
        def _match(key: str) -> list:
            return [n for n in names if key in n.lower() and n != name]
        def _self_matches(key: str) -> bool:
            return key in name.lower()
        # 该服务依赖的下游
        dependencies = []
        # 该服务被谁依赖（上游）
        dependents = []
        for src_key, dst_key in known_deps:
            if _self_matches(src_key):
                for d in _match(dst_key):
                    dependencies.append(d)
            if _self_matches(dst_key):
                for s in _match(src_key):
                    dependents.append(s)
        dependencies = sorted(set(dependencies))
        dependents = sorted(set(dependents))
    except Exception:
        dependencies, dependents = [], []

    health_label = container_info.get("health_label", "")
    health_color = {
        "running": "green", "unhealthy": "volcano", "failed": "red",
        "starting": "blue", "restarting": "orange", "paused": "default", "created": "default",
    }.get(health_label, "default")

    return ApiResponse(data={
        "container": {
            "name": container_info.get("name", ""),
            "service": container_info.get("service", ""),
            "image": container_info.get("image", ""),
            "status": container_info.get("status", ""),
            "status_text": container_info.get("status_text", ""),
            "health_label": health_label,
            "health_color": health_color,
            "started_at": container_info.get("started_at"),
            "ports": container_info.get("ports", []),
        },
        "health": {
            "label": health_label,
            "color": health_color,
            "healthy": health_label in ("running",),
            "restart_count": None,
        },
        "dependencies": {"upstream": dependents, "downstream": dependencies},
        "error_logs": {"total_filtered": len(error_lines), "items": error_lines[:100], "sampled_lines": tail},
    })


@router.post("/monitoring/services/{service_name}/restart", response_model=ApiResponse)
async def restart_service(
    service_name: str,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
):
    """重启服务容器（aiodocker 调用 Docker API）

    注意：当前部署以只读方式挂载 /var/run/docker.sock，若权限不足将返回明确错误提示。
    """
    import aiodocker

    from app.core.docker_client import get_container_by_name
    from app.core.logging import logger

    try:
        container_info = await get_container_by_name(service_name)
        if not container_info:
            raise HTTPException(status_code=404, detail=f"未找到容器: {service_name}")
        async with aiodocker.Docker() as docker:
            container = await docker.containers.get(container_info["name"])
            await container.restart()
        logger.info(f"[restart-service] 容器 {container_info['name']} 已重启，由 user_id={current_user.get('sub')} 触发")
        return ApiResponse(message=f"容器 {container_info['name']} 已触发重启，稍后状态将刷新")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"[restart-service] 重启失败: {e}")
        raise HTTPException(
            status_code=400,
            detail=f"重启失败：{e}。当前部署以只读方式挂载 Docker socket，可能不支持远程重启，请在宿主机执行 docker restart {service_name} 完成操作。",
        )


class LoraExportRequest(BaseModel):
    """QLoRA 训练数据导出请求参数"""
    days: int = 30  # 回溯天数


@router.post("/lora/export", response_model=ApiResponse)
async def export_lora_training_data(
    body: LoraExportRequest | None = None,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
):
    """手动触发 QLoRA 训练数据导出（点赞问答 + 优质 QA 对 + 成功技能执行 → jsonl）"""
    from app.workers.analytics_task import export_lora_training_data_task
    days = max(1, min((body.days if body else 30), 365))
    try:
        result = export_lora_training_data_task.delay(days=days)
        return ApiResponse(code=0, message="导出任务已提交", data={"task_id": result.id, "days": days})
    except Exception as e:
        logger.error(f"提交 QLoRA 导出任务失败: {e}")
        return ApiResponse(code=1, message=f"提交失败: {e}", data=None)


@router.get("/monitoring/grafana-dashboards", response_model=ApiResponse)
async def grafana_dashboards(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """Grafana 仪表盘列表（硬编码现有 6 个 dashboard，供前端 iframe 选择）"""
    dashboards = [
        {"uid": "api-overview", "title": "API 概览", "url": "/grafana/d/api-overview?kiosk=1&theme=light"},
        {"uid": "ttft-analysis", "title": "TTFT 分析", "url": "/grafana/d/ttft-analysis?kiosk=1&theme=light"},
        {"uid": "cache-performance", "title": "缓存性能", "url": "/grafana/d/cache-performance?kiosk=1&theme=light"},
        {"uid": "postgres-overview", "title": "PostgreSQL 概览", "url": "/grafana/d/postgres-overview?kiosk=1&theme=light"},
        {"uid": "redis-overview", "title": "Redis 概览", "url": "/grafana/d/redis-overview?kiosk=1&theme=light"},
        {"uid": "resource-usage", "title": "资源使用", "url": "/grafana/d/resource-usage?kiosk=1&theme=light"},
    ]
    return ApiResponse(data={"items": dashboards})


class TestAlertRequest(BaseModel):
    """测试告警请求体：级别 / 标题 / 内容 / 来源服务"""
    severity: str = "warning"
    title: str = "TestAlert"
    content: str = "运维控制台触发的测试告警"
    source_service: str = "ops-console"


@router.post("/monitoring/test-alert", response_model=ApiResponse)
async def test_alert(
    body: TestAlertRequest | None = None,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
):
    """触发测试告警（真正推送一条 alert 到 Alertmanager，验证告警链路）

    Alertmanager v2 API：POST /api/v2/alerts，body 为告警数组。
    推送后约 1-2 秒可在 /monitoring/alerts 列表看到该告警。
    告警自动过期（ttl 60s），不会长期占用列表。
    可选请求体：severity/title/content/source_service。
    """
    from datetime import datetime, timedelta

    from app.core.logging import logger
    try:
        req = body or TestAlertRequest()
        # 构造 Alertmanager v2 告警载荷
        now = datetime.now(UTC)
        starts_at = now.isoformat().replace("+00:00", "Z")
        ends_at = (now + timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
        payload = [{
            "labels": {
                "alertname": req.title or "TestAlert",
                "severity": req.severity,
                "source": req.source_service or "ops-console",
                "triggered_by": str(current_user.get("sub", "unknown")),
            },
            "annotations": {
                "summary": req.content or "运维控制台触发的测试告警",
                "description": f"由用户 {current_user.get('username', 'unknown')} 触发。用于验证告警链路是否正常。",
            },
            "startsAt": starts_at,
            "endsAt": ends_at,
            "generatorURL": f"{settings.ALERTMANAGER_URL}/#/alerts",
        }]
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{settings.ALERTMANAGER_URL}/api/v2/alerts",
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
        logger.info(f"[test-alert] 测试告警已推送到 Alertmanager，由 user_id={current_user.get('sub')} 触发")
        return ApiResponse(message="测试告警已推送到 Alertmanager，1-2 秒后刷新活跃告警列表查看")
    except Exception as e:
        logger.warning(f"[test-alert] 推送测试告警失败: {e}")
        raise HTTPException(status_code=500, detail=f"推送测试告警失败: {e}")


# ==================== 3.1.1a 统一告警中心 ====================


@router.get("/alerts/center", response_model=ApiResponse)
async def alerts_center(
    severity: str | None = Query(None, description="按严重级别筛选：critical|warning|info"),
    status: str | None = Query(None, description="按状态筛选：open|acknowledged|resolved"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """统一告警中心：聚合 Alertmanager 告警 + 审计异常 + 系统健康状态

    返回三部分：
    - prometheus_alerts: Alertmanager 活跃告警
    - audit_anomalies: 审计异常告警（来自 audit_alerts 表）
    - system_health: 系统健康摘要（Docker 容器状态）
    """
    from app.core.logging import logger

    # 1. Alertmanager 告警（含已静默 suppressed，列表完整展示；消除后的告警状态显示为"已抑制"）
    am_alerts, am_error = await _alertmanager_alerts()
    prometheus_items = []
    for a in am_alerts:
        labels = a.get("labels", {})
        annotations = a.get("annotations", {})
        sev = labels.get("severity", "warning")
        if severity and sev != severity:
            continue
        prometheus_items.append({
            "id": a.get("fingerprint", ""),  # Alertmanager fingerprint 作为唯一标识，用于消除（静默）
            "source": "prometheus",
            "name": labels.get("alertname", ""),
            "severity": sev,
            "state": a.get("status", {}).get("state", "active"),
            "summary": annotations.get("summary", ""),
            "description": annotations.get("description", ""),
            "starts_at": a.get("startsAt", ""),
            "labels": labels,
        })

    # 2. 审计异常告警
    audit_query = select(AuditAlert)
    if severity:
        audit_query = audit_query.where(AuditAlert.severity == severity)
    if status:
        audit_query = audit_query.where(AuditAlert.status == status)
    audit_query = audit_query.order_by(AuditAlert.created_at.desc())
    audit_rows = (await db.execute(audit_query)).scalars().all()

    audit_items = []
    for a in audit_rows:
        audit_items.append({
            "source": "audit",
            "id": str(a.id),
            "rule_name": a.rule_name,
            "severity": a.severity,
            "title": a.title,
            "description": a.description,
            "status": a.status,
            "starts_at": to_utc_iso(a.created_at) if a.created_at else None,
            "acknowledged_at": to_utc_iso(a.acknowledged_at) if a.acknowledged_at else None,
            "context": a.context if isinstance(a.context, dict) else {},
        })

    # 3. 系统健康摘要
    system_health = {"total": 0, "healthy": 0, "unhealthy": 0, "failed": 0}
    try:
        from app.core.docker_client import list_containers
        containers = await list_containers(include_all=True)
        system_health["total"] = len(containers)
        for c in containers:
            hl = c.get("health_label", "")
            if hl == "running":
                system_health["healthy"] += 1
            elif hl in ("unhealthy", "restarting"):
                system_health["unhealthy"] += 1
            elif hl == "failed":
                system_health["failed"] += 1
    except Exception as e:
        logger.warning(f"[alerts.center] Docker 查询失败: {e}")

    # 合并所有告警，按严重程度和时间排序
    all_items = prometheus_items + audit_items
    # 分页
    total = len(all_items)
    start = (page - 1) * page_size
    end = start + page_size
    paged_items = all_items[start:end]

    # 统计口径：info 级别不计入活跃统计（列表仍展示，可手动消除/确认）
    prometheus_active = sum(1 for it in prometheus_items if it.get("severity") != "info")
    audit_active = sum(1 for it in audit_items if it.get("severity") != "info" and it.get("status") == "open")
    active_total = prometheus_active + audit_active

    # 按级别统计（B 批补齐，基于全量未分页数据，供统计块展示）
    # 统一时间字段：prometheus 用 starts_at，audit 用 starts_at
    def _same_day(iso: str | None) -> bool:
        if not iso:
            return False
        try:
            d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
            now = datetime.now(UTC)
            return d.date() == now.date()
        except (ValueError, TypeError):
            return False

    stats = {
        "critical": sum(1 for it in all_items if it.get("severity") == "critical"),
        "warning": sum(1 for it in all_items if it.get("severity") == "warning"),
        "info": sum(1 for it in all_items if it.get("severity") == "info"),
        "today_new": sum(1 for it in all_items if _same_day(it.get("starts_at"))),
        "total": total,
    }

    return ApiResponse(data={
        "items": paged_items,
        "total": total,
        "active_total": active_total,
        "page": page,
        "page_size": page_size,
        "prometheus_alerts_count": prometheus_active,
        "audit_anomalies_count": audit_active,
        "prometheus_error": am_error,
        "system_health": system_health,
        "stats": stats,
    })


# ========== 告警消除与历史记录 ==========
async def _create_alertmanager_silence(labels: dict, comment: str = "", duration_minutes: int = 60) -> str:
    """创建 Alertmanager 静默规则（用于消除 Prometheus 来源告警），返回 silence ID"""
    matchers = [
        {"name": str(k), "value": str(v), "isRegex": False, "isEqual": True}
        for k, v in (labels or {}).items()
    ]
    if not matchers:
        raise HTTPException(status_code=400, detail="缺少告警标签，无法创建静默规则")
    now = datetime.utcnow()
    payload = {
        "matchers": matchers,
        "startsAt": now.isoformat() + "Z",
        "endsAt": (now + timedelta(minutes=duration_minutes)).isoformat() + "Z",
        "createdBy": "ops-console",
        "comment": comment or "由运维控制台消除告警",
        "status": {"state": "active"},
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{settings.ALERTMANAGER_URL}/api/v2/silences",
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
            return resp.json().get("silenceID", "")
    except HTTPException:
        raise
    except Exception as e:
        from app.core.logging import logger
        logger.warning(f"[resolve-alert] 创建 Alertmanager 静默失败: {e}")
        raise HTTPException(status_code=500, detail=f"创建 Alertmanager 静默失败: {e}")


@router.put("/alerts/{alert_id}/resolve", response_model=ApiResponse)
async def resolve_alert(
    alert_id: str,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """手动消除/确认告警

    - audit 来源：alert_id 为 AuditAlert 表 UUID，更新数据库状态
    - prometheus 来源：alert_id 为 Alertmanager fingerprint，创建静默规则（默认 60 分钟）
    """
    user_id = uuid.UUID(current_user["user_id"])
    action = data.get("action", "resolve")
    comment = data.get("comment", "")
    if action not in ("resolve", "acknowledge"):
        raise HTTPException(status_code=400, detail="无效操作，支持 resolve 或 acknowledge")

    # 判断是否为 audit 来源（UUID）
    try:
        alert_uuid = uuid.UUID(alert_id)
    except (ValueError, AttributeError):
        alert_uuid = None

    if alert_uuid is None:
        # Prometheus 来源：创建 Alertmanager 静默
        silence_id = await _create_alertmanager_silence(data.get("labels") or {}, comment)
        audit_log = AuditLog(
            user_id=user_id,
            action=f"alert_{action}",
            resource_type="alert",
            resource_id=None,
            detail={"source": "prometheus", "fingerprint": alert_id, "silence_id": silence_id, "comment": comment},
            ip_address=current_user.get("ip_address"),
        )
        db.add(audit_log)
        await db.commit()
        return ApiResponse(message=f"告警已{'消除' if action == 'resolve' else '确认'}（已静默 60 分钟）")

    # audit 来源：数据库状态更新
    alert = await db.get(AuditAlert, alert_uuid)
    if not alert:
        raise HTTPException(status_code=404, detail="告警不存在")

    previous_status = alert.status

    if action == "resolve":
        alert.status = "resolved"
    elif action == "acknowledge":
        alert.status = "acknowledged"
    alert.acknowledged_by = user_id
    alert.acknowledged_at = datetime.utcnow()

    # 记录操作到 AuditLog
    audit_log = AuditLog(
        user_id=user_id,
        action=f"alert_{action}",
        resource_type="alert",
        resource_id=alert_uuid,
        detail={"comment": comment, "previous_status": previous_status},
        ip_address=current_user.get("ip_address"),
    )
    db.add(audit_log)
    await db.commit()

    return ApiResponse(message=f"告警已{'消除' if action == 'resolve' else '确认'}")


@router.get("/alerts/{alert_id}/history", response_model=ApiResponse)
async def get_alert_history(
    alert_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取告警处理历史记录"""
    result = await db.execute(
        select(AuditLog)
        .where(AuditLog.resource_type == "alert", AuditLog.resource_id == alert_id)
        .order_by(AuditLog.created_at.desc())
    )
    logs = result.scalars().all()

    items = [
        {
            "id": str(log.id),
            "action": log.action,
            "detail": log.detail,
            "user_id": str(log.user_id) if log.user_id else None,
            "created_at": to_utc_iso(log.created_at) if log.created_at else None,
        }
        for log in logs
    ]

    return ApiResponse(data={"items": items, "total": len(items)})


# ==================== 3.1.2 CI/CD 流水线接口 ====================


async def _github_api(path: str, method: str = "GET", json_body: dict | None = None) -> Any:
    """调用 GitHub Actions REST API"""
    if not settings.GITHUB_TOKEN or not settings.GITHUB_OWNER or not settings.GITHUB_REPO:
        raise HTTPException(status_code=400, detail="GitHub 集成未配置（GITHUB_TOKEN/GITHUB_OWNER/GITHUB_REPO）")
    url = f"https://api.github.com/repos/{settings.GITHUB_OWNER}/{settings.GITHUB_REPO}{path}"
    headers = {
        "Authorization": f"token {settings.GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        if method == "GET":
            resp = await client.get(url, headers=headers, params=json_body)
        elif method == "POST":
            resp = await client.post(url, headers=headers, json=json_body or {})
        else:
            raise HTTPException(status_code=400, detail=f"不支持的 HTTP method: {method}")
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=f"GitHub API 错误: {resp.text}")
        return resp.json() if resp.content else {}


def _github_step_duration(start: str | None, end: str | None) -> str:
    """GitHub step started_at/completed_at → 展示耗时"""
    if start and end:
        try:
            s = datetime.fromisoformat(start.replace("Z", "+00:00"))
            e = datetime.fromisoformat(end.replace("Z", "+00:00"))
            sec = (e - s).total_seconds()
            if sec > 0:
                if sec < 60:
                    return f"{sec:.0f}s"
                m = int(sec // 60)
                rs = int(sec % 60)
                return f"{m}m {rs}s" if rs else f"{m}m"
        except (ValueError, TypeError):
            pass
    if start:
        return "进行中"
    return "待执行"


async def _github_jobs_steps(run_id: int) -> list:
    """拉取某次 run 的 jobs，合并为步骤时间轴（name/state/dur）

    state: done（成功/跳过）| failed（失败/取消）| current（进行中）| pending（排队）
    """
    try:
        jobs = await _github_api(f"/actions/runs/{run_id}/jobs")
    except Exception:
        return []
    steps = []
    for job in jobs.get("jobs", []):
        for s in job.get("steps", []):
            st = s.get("status", "")
            if st == "completed":
                concl = s.get("conclusion") or "success"
                state = "done" if concl in ("success", "skipped") else "failed"
            elif st == "in_progress":
                state = "current"
            else:
                state = "pending"
            steps.append({
                "name": s.get("name", f"步骤 {len(steps) + 1}"),
                "state": state,
                "dur": _github_step_duration(s.get("started_at"), s.get("completed_at")),
            })
    return steps


async def _pipeline_run_steps(run: dict) -> list:
    """为单个 run 补充真实 steps（GitHub jobs）；排队中/取不到返回空，由前端回退推导"""
    if run.get("status") == "queued":
        return []
    try:
        return await asyncio.wait_for(_github_jobs_steps(run["id"]), timeout=3.0)
    except Exception:
        return []


@router.get("/pipeline/runs", response_model=ApiResponse)
async def pipeline_runs(
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """GitHub Actions workflow runs 列表（含真实步骤时间轴 steps）"""
    try:
        data = await _github_api("/actions/runs", json_body={"page": page, "per_page": per_page})
        items = []
        for r in data.get("workflow_runs", []):
            items.append({
                "id": r.get("id"),
                "name": r.get("name", ""),
                "head_branch": r.get("head_branch", ""),
                "head_commit": {
                    "id": r.get("head_commit", {}).get("id", ""),
                    "message": r.get("head_commit", {}).get("message", ""),
                },
                "event": r.get("event", ""),
                "status": r.get("status", ""),
                "conclusion": r.get("conclusion"),
                "html_url": r.get("html_url", ""),
                "created_at": r.get("created_at", ""),
                "updated_at": r.get("updated_at", ""),
                "run_started_at": r.get("run_started_at", ""),
                "steps": [],
            })

        # B 批：并发拉取每次运行的 GitHub jobs 作为真实步骤（限流 5，单次 3s 超时）
        if items:
            sem = asyncio.Semaphore(5)

            async def _with_steps(item: dict) -> dict:
                async with sem:
                    item["steps"] = await _pipeline_run_steps(item)
                return item

            items = await asyncio.gather(*(_with_steps(it) for it in items))

        return ApiResponse(data={
            "items": items,
            "total": data.get("total_count", 0),
            "page": page,
            "per_page": per_page,
        })
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"查询流水线失败: {e}")


@router.get("/pipeline/runs/{run_id}", response_model=ApiResponse)
async def pipeline_run_detail(
    run_id: int,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """单次 run 详情（含 jobs）"""
    try:
        run = await _github_api(f"/actions/runs/{run_id}")
        jobs = await _github_api(f"/actions/runs/{run_id}/jobs")
        return ApiResponse(data={"run": run, "jobs": jobs.get("jobs", [])})
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"查询流水线详情失败: {e}")


@router.post("/pipeline/runs/{run_id}/rerun", response_model=ApiResponse)
async def pipeline_rerun(
    run_id: int,
    current_user: dict = Depends(PermissionChecker(["ops:deploy"])),
):
    """触发重跑"""
    try:
        await _github_api(f"/actions/runs/{run_id}/rerun", method="POST")
        return ApiResponse(message="重跑已触发")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"重跑失败: {e}")


@router.post("/pipeline/deploy", response_model=ApiResponse)
async def trigger_deploy(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:deploy"])),
    db: AsyncSession = Depends(get_db),
):
    """触发部署（创建 DeployHistory 记录 + Celery 异步任务）"""
    env = payload.get("env", "dev")
    image_tag = payload.get("image_tag", "latest")
    if env not in ("dev", "staging", "prod"):
        raise HTTPException(status_code=400, detail="env 必须为 dev|staging|prod")

    deploy = DeployHistory(
        environment=env,
        image_tag=image_tag,
        triggered_by=uuid.UUID(current_user["user_id"]),
        status="pending",
    )
    db.add(deploy)
    await db.commit()
    await db.refresh(deploy)

    # 生产发布（上线）时，实时用发布版本替换基础配置版本号（登录页展示）
    if env == "prod":
        try:
            from app.api.v1.admin import DEFAULT_SYSTEM_CONFIG, _get_or_create_system_config
            cfg = await _get_or_create_system_config(db)
            merged = dict(DEFAULT_SYSTEM_CONFIG)
            merged.update(cfg.config or {})
            merged["version"] = image_tag
            cfg.config = merged
            await db.commit()
        except Exception as e:
            from app.core.logging import logger
            logger.warning(f"发布后更新基础配置版本号失败: {e}")

    # 异步任务触发（容错：Celery 不可用时仅记录）
    try:
        from app.workers.celery_app import celery_app
        celery_app.send_task("ops.deploy", args=[str(deploy.id)])
    except Exception as e:
        from app.core.logging import logger
        logger.warning(f"Celery 任务派发失败（部署将保持 pending）: {e}")

    return ApiResponse(data={"deploy_id": str(deploy.id), "status": deploy.status})


@router.get("/pipeline/deploy/history", response_model=ApiResponse)
async def deploy_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """部署历史"""
    count_q = select(func.count()).select_from(DeployHistory)
    total = (await db.execute(count_q)).scalar()

    rows = (
        await db.execute(
            select(DeployHistory)
            .order_by(DeployHistory.started_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [{
            "id": str(d.id),
            "environment": d.environment,
            "image_tag": d.image_tag,
            "triggered_by": str(d.triggered_by),
            "status": d.status,
            "log": d.log,
            "started_at": to_utc_iso(d.started_at),
            "finished_at": to_utc_iso(d.finished_at),
        } for d in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/dora", response_model=ApiResponse)
async def dora_metrics(
    days: int = Query(30, ge=7, le=180),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """DORA 四指标（对齐 SRE 高效能度量）

    数据源：ops_deploy_history 部署记录。窗口默认 30 天。
    - 部署频率(次/周)   = 成功部署数 / 窗口周数
    - 变更失败率(%)     = 失败数 / (成功+失败)
    - MTTR(分钟)        = 相邻「失败→成功」部署的间隔均值（恢复时长）
    - 变更前置时间(分钟) = 成功部署平均耗时（无提交→发布数据时作为代理估计，estimated=true）
    """
    window_start = datetime.utcnow() - timedelta(days=days)
    rows = (
        await db.execute(
            select(DeployHistory)
            .where(DeployHistory.started_at >= window_start)
            .order_by(DeployHistory.started_at.asc())
        )
    ).scalars().all()

    success = [r for r in rows if r.status == "success"]
    failed = [r for r in rows if r.status == "failed"]
    total = len(rows)

    weeks = days / 7.0
    deploy_freq = round(len(success) / weeks, 2) if weeks else 0.0
    change_failure_rate = round(len(failed) / total * 100, 2) if total else 0.0

    # MTTR：相邻「失败后成功」记录的时间间隔均值（分钟）
    mttr_pairs = []
    for i in range(1, len(rows)):
        if rows[i - 1].status == "failed" and rows[i].status == "success":
            if rows[i - 1].started_at and rows[i].started_at:
                mttr_pairs.append((rows[i].started_at - rows[i - 1].started_at).total_seconds() / 60)
    mttr = round(sum(mttr_pairs) / len(mttr_pairs), 1) if mttr_pairs else None

    # 变更前置时间：用成功部署的平均耗时作为代理估计
    durs = [
        (r.finished_at - r.started_at).total_seconds() / 60
        for r in success if r.started_at and r.finished_at
    ]
    lead_time = round(sum(durs) / len(durs), 1) if durs else None

    return ApiResponse(data={
        "window_days": days,
        "total_deploys": total,
        "deploy_frequency_per_week": deploy_freq,
        "change_failure_rate_pct": change_failure_rate,
        "mttr_minutes": mttr,
        "lead_time_minutes": lead_time,
        "estimated": True,   # lead_time 为代理估计，待接入提交→发布数据后替换
    })


# ==================== 3.1.3 自动化测试接口 ====================


@router.get("/tests/runs", response_model=ApiResponse)
async def test_runs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    scope: str | None = None,
    baseline_id: str | None = Query(None, description="按版本基线过滤执行历史"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """测试运行历史列表

    baseline_id 传入时，仅返回该基线自己的执行记录（支持多基线并存、互不继承）。
    """
    q = select(TestRun)
    count_q = select(func.count()).select_from(TestRun)
    if scope:
        q = q.where(TestRun.scope == scope)
        count_q = count_q.where(TestRun.scope == scope)
    if baseline_id:
        try:
            bid = uuid.UUID(baseline_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 baseline_id")
        q = q.where(TestRun.baseline_id == bid)
        count_q = count_q.where(TestRun.baseline_id == bid)

    cond = _tenant_where(TestRun, current_user)
    if cond is not None:
        q = q.where(cond)
        count_q = count_q.where(cond)

    total = (await db.execute(count_q)).scalar()
    rows = (
        await db.execute(
            q.order_by(TestRun.started_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [{
            "id": str(r.id),
            "scope": r.scope,
            "baseline_id": str(r.baseline_id) if r.baseline_id else None,
            "triggered_by": str(r.triggered_by),
            "status": r.status,
            "total": r.total,
            "passed": r.passed,
            "failed": r.failed,
            "skipped": r.skipped,
            "duration_ms": r.duration_ms,
            "started_at": to_utc_iso(r.started_at),
            "finished_at": to_utc_iso(r.finished_at),
        } for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/tests/runs/{run_id}", response_model=ApiResponse)
async def test_run_detail(
    run_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """单次测试详情"""
    try:
        rid = uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 run_id")
    q = select(TestRun).where(TestRun.id == rid)
    cond = _tenant_where(TestRun, current_user)
    if cond is not None:
        q = q.where(cond)
    r = (await db.execute(q)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="测试运行不存在")
    return ApiResponse(data={
        "id": str(r.id),
        "scope": r.scope,
        "status": r.status,
        "total": r.total,
        "passed": r.passed,
        "failed": r.failed,
        "skipped": r.skipped,
        "duration_ms": r.duration_ms,
        "report": r.report_json,
        "started_at": to_utc_iso(r.started_at),
        "finished_at": to_utc_iso(r.finished_at),
    })


@router.get("/tests/runs/{run_id}/report", response_model=ApiResponse)
async def test_run_report(
    run_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """测试报告（完整 JUnit 解析 JSON）"""
    try:
        rid = uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 run_id")
    q = select(TestRun).where(TestRun.id == rid)
    cond = _tenant_where(TestRun, current_user)
    if cond is not None:
        q = q.where(cond)
    r = (await db.execute(q)).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="测试运行不存在")
    return ApiResponse(data=r.report_json)


@router.post("/tests/run", response_model=ApiResponse)
async def run_tests(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:deploy"])),
    db: AsyncSession = Depends(get_db),
):
    """触发测试运行"""
    scope = payload.get("scope", "backend")
    if scope not in ("backend", "frontend", "all"):
        raise HTTPException(status_code=400, detail="scope 必须为 backend|frontend|all")

    run = TestRun(
        scope=scope,
        triggered_by=uuid.UUID(current_user["user_id"]),
        status="pending",
        tenant_id=_effective_tenant(current_user),
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)

    try:
        from app.workers.celery_app import celery_app
        celery_app.send_task("ops.run_tests", args=[str(run.id), scope])
    except Exception as e:
        from app.core.logging import logger
        logger.warning(f"Celery 任务派发失败（测试将保持 pending）: {e}")

    return ApiResponse(data={"test_run_id": str(run.id), "status": run.status})


@router.get("/tests/config", response_model=ApiResponse)
async def get_test_config(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取测试配置（租户覆盖 + 全局默认回退）"""
    scope_tid = _config_tenant_scope(current_user)
    rows = await _config_rows_for_scope(db, "tests", scope_tid)
    config = {r.key: r.value for r in rows}
    # 默认值
    config.setdefault("scope", ["backend", "frontend"])
    config.setdefault("concurrency", 1)
    config.setdefault("timeout", 600)
    # 读取 tests_schedule 配置（独立 category，避免与 tests 的 key-value 平铺冲突）
    schedule_rows = await _config_rows_for_scope(db, "tests_schedule", scope_tid)
    schedule_row = schedule_rows[0] if schedule_rows else None
    if schedule_row and schedule_row.value:
        config["schedule"] = schedule_row.value
    else:
        config["schedule"] = {"enabled": False, "cron": "0 2 * * *", "modules": [], "priorities": []}
    return ApiResponse(data=config)


@router.put("/tests/config", response_model=ApiResponse)
async def update_test_config(
    payload: dict,
    tenant_id: uuid.UUID | None = Query(None, description="super_admin 指定写入租户（省略=自身租户/全局）"),
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新测试配置（仅 admin/super_admin；写入当前租户，super_admin 可指定租户/全局）"""
    _require_config_admin(current_user)
    uid = uuid.UUID(current_user["user_id"])
    scope_tid = _config_target_tenant(current_user, tenant_id)
    # 防止前端把 tenant_id 当配置项平铺写入
    payload.pop("tenant_id", None)
    # schedule 单独存储到 tests_schedule category（值为完整 dict，不平铺到 tests key-value）
    schedule = payload.pop("schedule", None)
    for key, value in payload.items():
        existing = (
            await db.execute(
                select(OpsConfig).where(_config_upsert_where("tests", key, scope_tid))
            )
        ).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="tests", key=key, value=value, updated_by=uid, tenant_id=scope_tid))
    if schedule is not None:
        schedule_row = (
            await db.execute(
                select(OpsConfig).where(_config_upsert_where("tests_schedule", "schedule", scope_tid))
            )
        ).scalars().first()
        if not schedule_row:
            schedule_row = OpsConfig(category="tests_schedule", key="schedule", value={}, updated_by=uid, tenant_id=scope_tid)
            db.add(schedule_row)
        schedule_row.value = schedule
        schedule_row.updated_by = uid
    await db.commit()
    return ApiResponse(message="测试配置已更新")


# ------ 3.1.3.1 测试用例管理（TestCase CRUD + 批量执行 + 导入导出）------

# 允许的用例类型与模块（用于校验）
_VALID_CASE_TYPES = {"functional", "integration", "performance", "security", "smoke"}
_VALID_CASE_MODULES = {"chat", "knowledge", "approval", "rag", "audit", "ops", "auth", "general"}
_VALID_CASE_PRIORITY = {"P0", "P1", "P2", "P3"}
_VALID_CASE_STATUS = {"active", "disabled"}


def _serialize_test_case(tc: TestCase) -> dict:
    """TestCase 序列化"""
    return {
        "id": str(tc.id),
        "name": tc.name,
        "description": tc.description,
        "type": tc.type,
        "module": tc.module,
        "priority": tc.priority,
        "preconditions": tc.preconditions,
        "steps": tc.steps or [],
        "expected_result": tc.expected_result,
        "tags": tc.tags or [],
        "script_path": tc.script_path,
        "auto": tc.auto,
        "status": tc.status,
        "created_by": str(tc.created_by) if tc.created_by else None,
        "created_at": to_utc_iso(tc.created_at),
        "updated_at": to_utc_iso(tc.updated_at),
    }


@router.get("/test-cases", response_model=ApiResponse)
async def list_test_cases(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    type: str | None = Query(None, description="按类型筛选：functional/integration/performance/security/smoke"),
    module: str | None = Query(None, description="按模块筛选"),
    priority: str | None = Query(None, description="按优先级筛选：P0/P1/P2/P3"),
    status: str | None = Query(None, description="按状态筛选：active/disabled"),
    keyword: str | None = Query(None, description="关键词搜索（匹配 name/description）"),
    tag: str | None = Query(None, description="按标签筛选"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """测试用例列表（支持多维筛选 + 分页）

    返回 {items, total, page, page_size}
    """
    q = select(TestCase)
    count_q = select(func.count()).select_from(TestCase)

    conditions = []
    if type:
        if type not in _VALID_CASE_TYPES:
            raise HTTPException(status_code=400, detail=f"type 必须为: {sorted(_VALID_CASE_TYPES)}")
        conditions.append(TestCase.type == type)
    if module:
        if module not in _VALID_CASE_MODULES:
            raise HTTPException(status_code=400, detail=f"module 必须为: {sorted(_VALID_CASE_MODULES)}")
        conditions.append(TestCase.module == module)
    if priority:
        if priority not in _VALID_CASE_PRIORITY:
            raise HTTPException(status_code=400, detail=f"priority 必须为: {sorted(_VALID_CASE_PRIORITY)}")
        conditions.append(TestCase.priority == priority)
    if status:
        if status not in _VALID_CASE_STATUS:
            raise HTTPException(status_code=400, detail=f"status 必须为: {sorted(_VALID_CASE_STATUS)}")
        conditions.append(TestCase.status == status)
    if keyword:
        conditions.append(or_(
            TestCase.name.ilike(f"%{keyword}%"),
            TestCase.description.ilike(f"%{keyword}%"),
        ))
    if tag:
        # PostgreSQL JSON 数组包含查询
        conditions.append(TestCase.tags.contains([tag]))

    cond = _tenant_where(TestCase, current_user)
    if cond is not None:
        conditions.append(cond)

    if conditions:
        q = q.where(and_(*conditions))
        count_q = count_q.where(and_(*conditions))

    total = (await db.execute(count_q)).scalar() or 0
    rows = (
        await db.execute(
            q.order_by(TestCase.updated_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_serialize_test_case(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.post("/test-cases", response_model=ApiResponse)
async def create_test_case(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """创建测试用例"""
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 不能为空")
    module = payload.get("module", "general")
    if module not in _VALID_CASE_MODULES:
        raise HTTPException(status_code=400, detail=f"module 必须为: {sorted(_VALID_CASE_MODULES)}")
    type_ = payload.get("type", "functional")
    if type_ not in _VALID_CASE_TYPES:
        raise HTTPException(status_code=400, detail=f"type 必须为: {sorted(_VALID_CASE_TYPES)}")
    priority = payload.get("priority", "P1")
    if priority not in _VALID_CASE_PRIORITY:
        raise HTTPException(status_code=400, detail=f"priority 必须为: {sorted(_VALID_CASE_PRIORITY)}")
    status = payload.get("status", "active")
    if status not in _VALID_CASE_STATUS:
        raise HTTPException(status_code=400, detail=f"无效 status: {status}，可选 {sorted(_VALID_CASE_STATUS)}")

    # 检查 name+module 唯一
    existing_q = select(TestCase).where(and_(TestCase.name == name, TestCase.module == module))
    cond = _tenant_where(TestCase, current_user)
    if cond is not None:
        existing_q = existing_q.where(cond)
    existing = (await db.execute(existing_q)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail=f"用例已存在: name='{name}', module='{module}'")

    tc = TestCase(
        name=name,
        description=payload.get("description"),
        type=type_,
        module=module,
        priority=priority,
        preconditions=payload.get("preconditions"),
        steps=payload.get("steps", []),
        expected_result=payload.get("expected_result"),
        tags=payload.get("tags", []),
        script_path=payload.get("script_path"),
        auto=bool(payload.get("auto", False)),
        status=status,
        created_by=uuid.UUID(current_user["user_id"]),
        tenant_id=_effective_tenant(current_user),
    )
    db.add(tc)
    await db.commit()
    await db.refresh(tc)
    return ApiResponse(data=_serialize_test_case(tc), message="测试用例已创建")


@router.put("/test-cases/{case_id}", response_model=ApiResponse)
async def update_test_case(
    case_id: str,
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新测试用例"""
    try:
        cid = uuid.UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 case_id")
    tc_q = select(TestCase).where(TestCase.id == cid)
    _cond = _tenant_where(TestCase, current_user)
    if _cond is not None:
        tc_q = tc_q.where(_cond)
    tc = (await db.execute(tc_q)).scalar_one_or_none()
    if not tc:
        raise HTTPException(status_code=404, detail="测试用例不存在")

    # 校验与更新可变字段
    if "name" in payload:
        new_name = (payload["name"] or "").strip()
        if not new_name:
            raise HTTPException(status_code=400, detail="name 不能为空")
        # 唯一性校验（排除自身）
        dup_conds = [
            TestCase.name == new_name,
            TestCase.module == payload.get("module", tc.module),
            TestCase.id != cid,
        ]
        _cond = _tenant_where(TestCase, current_user)
        if _cond is not None:
            dup_conds.append(_cond)
        dup = (
            await db.execute(select(TestCase).where(and_(*dup_conds)))
        ).scalar_one_or_none()
        if dup:
            raise HTTPException(status_code=409, detail=f"用例已存在: name='{new_name}'")
        tc.name = new_name
    if "description" in payload:
        tc.description = payload["description"]
    if "type" in payload:
        if payload["type"] not in _VALID_CASE_TYPES:
            raise HTTPException(status_code=400, detail=f"type 必须为: {sorted(_VALID_CASE_TYPES)}")
        tc.type = payload["type"]
    if "module" in payload:
        if payload["module"] not in _VALID_CASE_MODULES:
            raise HTTPException(status_code=400, detail=f"module 必须为: {sorted(_VALID_CASE_MODULES)}")
        tc.module = payload["module"]
    if "priority" in payload:
        if payload["priority"] not in _VALID_CASE_PRIORITY:
            raise HTTPException(status_code=400, detail=f"priority 必须为: {sorted(_VALID_CASE_PRIORITY)}")
        tc.priority = payload["priority"]
    if "preconditions" in payload:
        tc.preconditions = payload["preconditions"]
    if "steps" in payload:
        tc.steps = payload["steps"] or []
    if "expected_result" in payload:
        tc.expected_result = payload["expected_result"]
    if "tags" in payload:
        tc.tags = payload["tags"] or []
    if "script_path" in payload:
        tc.script_path = payload["script_path"]
    if "auto" in payload:
        tc.auto = bool(payload["auto"])
    if "status" in payload:
        if payload["status"] not in _VALID_CASE_STATUS:
            raise HTTPException(status_code=400, detail=f"status 必须为: {sorted(_VALID_CASE_STATUS)}")
        tc.status = payload["status"]

    await db.commit()
    await db.refresh(tc)
    return ApiResponse(data=_serialize_test_case(tc), message="测试用例已更新")


@router.delete("/test-cases/{case_id}", response_model=ApiResponse)
async def delete_test_case(
    case_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除测试用例"""
    try:
        cid = uuid.UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 case_id")
    q = select(TestCase).where(TestCase.id == cid)
    _cond = _tenant_where(TestCase, current_user)
    if _cond is not None:
        q = q.where(_cond)
    tc = (await db.execute(q)).scalar_one_or_none()
    if not tc:
        raise HTTPException(status_code=404, detail="测试用例不存在")
    await db.delete(tc)
    await db.commit()
    return ApiResponse(message="测试用例已删除")


@router.post("/test-cases/batch-delete", response_model=ApiResponse)
async def batch_delete_test_cases(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """批量删除测试用例

    body: {"case_ids": ["uuid1", "uuid2", ...]}
    """
    case_ids = payload.get("case_ids") or []
    if not case_ids or not isinstance(case_ids, list):
        raise HTTPException(status_code=400, detail="case_ids 必须为非空数组")
    deleted = 0
    _cond = _tenant_where(TestCase, current_user)
    for cid_str in case_ids:
        try:
            cid = uuid.UUID(cid_str)
        except ValueError:
            continue
        q = select(TestCase).where(TestCase.id == cid)
        if _cond is not None:
            q = q.where(_cond)
        tc = (await db.execute(q)).scalar_one_or_none()
        if tc:
            await db.delete(tc)
            deleted += 1
    await db.commit()
    return ApiResponse(data={"deleted": deleted}, message=f"已删除 {deleted} 条")


@router.get("/test-cases/export")
async def export_test_cases(
    type: str | None = Query(None),
    module: str | None = Query(None),
    priority: str | None = Query(None),
    status: str | None = Query(None),
    keyword: str | None = Query(None),
    tag: str | None = Query(None),
    format: str = Query("json", description="导出格式：json/csv"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """导出测试用例（支持 JSON / CSV）

    不分页，导出全部符合条件的用例。
    """
    q = select(TestCase)
    conditions = []
    if type:
        conditions.append(TestCase.type == type)
    if module:
        conditions.append(TestCase.module == module)
    if priority:
        conditions.append(TestCase.priority == priority)
    if status:
        conditions.append(TestCase.status == status)
    if keyword:
        conditions.append(or_(
            TestCase.name.ilike(f"%{keyword}%"),
            TestCase.description.ilike(f"%{keyword}%"),
        ))
    if tag:
        conditions.append(TestCase.tags.contains([tag]))
    _cond = _tenant_where(TestCase, current_user)
    if _cond is not None:
        conditions.append(_cond)
    if conditions:
        q = q.where(and_(*conditions))
    rows = (await db.execute(q.order_by(TestCase.updated_at.desc()))).scalars().all()
    items = [_serialize_test_case(r) for r in rows]

    if format == "csv":
        # CSV 导出：扁平化字段（steps/tags 序列化为 JSON 字符串）
        output = io.StringIO()
        # 用 utf-8-sig BOM 便于 Excel 直接打开
        output.write("\ufeff")
        fieldnames = ["name", "description", "type", "module", "priority", "preconditions",
                      "steps", "expected_result", "tags", "script_path", "auto", "status"]
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        for it in items:
            writer.writerow({
                "name": it["name"],
                "description": it.get("description", ""),
                "type": it["type"],
                "module": it["module"],
                "priority": it["priority"],
                "preconditions": it.get("preconditions", "") or "",
                "steps": json.dumps(it.get("steps", []), ensure_ascii=False),
                "expected_result": it.get("expected_result", "") or "",
                "tags": json.dumps(it.get("tags", []), ensure_ascii=False),
                "script_path": it.get("script_path", "") or "",
                "auto": "true" if it["auto"] else "false",
                "status": it["status"],
            })
        csv_data = output.getvalue()
        return StreamingResponse(
            iter([csv_data.encode("utf-8")]),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=test_cases.csv"},
        )

    # JSON 导出（默认）：返回裸数组，便于前端直接消费与二次导入
    return JSONResponse(content=items)


@router.get("/test-cases/{case_id}", response_model=ApiResponse)
async def get_test_case(
    case_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """测试用例详情"""
    try:
        cid = uuid.UUID(case_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 case_id")
    q = select(TestCase).where(TestCase.id == cid)
    _cond = _tenant_where(TestCase, current_user)
    if _cond is not None:
        q = q.where(_cond)
    tc = (await db.execute(q)).scalar_one_or_none()
    if not tc:
        raise HTTPException(status_code=404, detail="测试用例不存在")
    return ApiResponse(data=_serialize_test_case(tc))


@router.post("/test-cases/import", response_model=ApiResponse)
async def import_test_cases(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """批量导入测试用例

    body: {"cases": [{...}, {...}], "overwrite": false}
    - overwrite=false（默认）：遇到 name+module 重复时跳过
    - overwrite=true：遇到 name+module 重复时覆盖（保留 id）
    """
    cases = payload.get("cases") or []
    overwrite = bool(payload.get("overwrite", False))
    if not cases or not isinstance(cases, list):
        raise HTTPException(status_code=400, detail="cases 必须为非空数组")

    uid = uuid.UUID(current_user["user_id"])
    case_cond = _tenant_where(TestCase, current_user)
    created = 0
    updated = 0
    skipped = 0
    errors = []

    for idx, c in enumerate(cases):
        try:
            name = (c.get("name") or "").strip()
            if not name:
                errors.append(f"第 {idx+1} 条：name 为空，跳过")
                continue
            module = c.get("module", "general")
            if module not in _VALID_CASE_MODULES:
                errors.append(f"第 {idx+1} 条：module '{module}' 非法，跳过")
                continue
            type_ = c.get("type", "functional")
            if type_ not in _VALID_CASE_TYPES:
                errors.append(f"第 {idx+1} 条：type '{type_}' 非法，跳过")
                continue
            priority = c.get("priority", "P1")
            if priority not in _VALID_CASE_PRIORITY:
                errors.append(f"第 {idx+1} 条：priority '{priority}' 非法，跳过")
                continue
            status = c.get("status", "active")
            if status not in _VALID_CASE_STATUS:
                errors.append(f"第 {idx+1} 条：status '{status}' 非法，跳过")
                continue

            existing_q = select(TestCase).where(and_(TestCase.name == name, TestCase.module == module))
            if case_cond is not None:
                existing_q = existing_q.where(case_cond)
            existing = (await db.execute(existing_q)).scalar_one_or_none()

            if existing:
                if overwrite:
                    existing.description = c.get("description")
                    existing.type = type_
                    existing.module = module
                    existing.priority = priority
                    existing.preconditions = c.get("preconditions")
                    existing.steps = c.get("steps", [])
                    existing.expected_result = c.get("expected_result")
                    existing.tags = c.get("tags", [])
                    existing.script_path = c.get("script_path")
                    existing.auto = bool(c.get("auto", False))
                    existing.status = status
                    updated += 1
                else:
                    skipped += 1
            else:
                tc = TestCase(
                    name=name,
                    description=c.get("description"),
                    type=type_,
                    module=module,
                    priority=priority,
                    preconditions=c.get("preconditions"),
                    steps=c.get("steps", []),
                    expected_result=c.get("expected_result"),
                    tags=c.get("tags", []),
                    script_path=c.get("script_path"),
                    auto=bool(c.get("auto", False)),
                    status=status,
                    created_by=uid,
                    tenant_id=_effective_tenant(current_user),
                )
                db.add(tc)
                created += 1
        except Exception as e:
            errors.append(f"第 {idx+1} 条：{str(e)}")

    await db.commit()
    return ApiResponse(data={
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
    }, message=f"导入完成：新增 {created} / 更新 {updated} / 跳过 {skipped} / 错误 {len(errors)}")


@router.post("/test-cases/batch-execute", response_model=ApiResponse)
async def batch_execute_test_cases(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:deploy"])),
    db: AsyncSession = Depends(get_db),
):
    """批量执行测试用例

    body: {"case_ids": ["uuid1", "uuid2", ...], "baseline_id": "可选"}
    """
    case_ids = payload.get("case_ids") or []
    if not case_ids or not isinstance(case_ids, list):
        raise HTTPException(status_code=400, detail="case_ids 必须为非空数组")

    # 解析基线归属（可选）：标记本次运行属于哪个版本基线（用于按基线隔离历史）
    baseline_uuid = None
    if payload.get("baseline_id"):
        try:
            baseline_uuid = uuid.UUID(payload["baseline_id"])
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 baseline_id")

    # 查询选中的用例
    cids = []
    for cid_str in case_ids:
        try:
            cids.append(uuid.UUID(cid_str))
        except ValueError:
            continue
    if not cids:
        raise HTTPException(status_code=400, detail="case_ids 中无有效 UUID")

    case_q = select(TestCase).where(TestCase.id.in_(cids))
    case_cond = _tenant_where(TestCase, current_user)
    if case_cond is not None:
        case_q = case_q.where(case_cond)
    rows = (await db.execute(case_q)).scalars().all()

    # 收集可执行的脚本路径（auto=true 且 script_path）
    scripts = []
    skipped_cases = []
    for tc in rows:
        if tc.auto and tc.script_path:
            scripts.append(tc.script_path)
        else:
            skipped_cases.append({"id": str(tc.id), "name": tc.name, "reason": "无脚本或非自动化用例"})

    # 创建 TestRun 记录
    run = TestRun(
        scope="test_cases",
        baseline_id=baseline_uuid,
        triggered_by=uuid.UUID(current_user["user_id"]),
        status="pending",
        skipped=len(skipped_cases),
        total=len(scripts),
        report_json={"scripts": scripts, "skipped_cases": skipped_cases, "case_ids": [str(c) for c in cids]},
        tenant_id=_effective_tenant(current_user),
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)

    # 异步派发 Celery 任务
    try:
        from app.workers.celery_app import celery_app
        celery_app.send_task("ops.run_tests", args=[str(run.id), "test_cases", scripts])
    except Exception as e:
        from app.core.logging import logger
        logger.warning(f"Celery 任务派发失败: {e}")

    return ApiResponse(data={
        "test_run_id": str(run.id),
        "status": run.status,
        "scripts_to_run": len(scripts),
        "skipped_cases": len(skipped_cases),
    }, message=f"已触发批量执行：{len(scripts)} 个脚本将运行，{len(skipped_cases)} 个用例无脚本跳过")


@router.post("/test-cases/{case_id}/execute", response_model=ApiResponse)
async def execute_single_test_case(
    case_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:deploy"])),
    db: AsyncSession = Depends(get_db),
):
    """单个测试用例执行（便捷接口，等同于 batch-execute 传单个 id）"""
    return await batch_execute_test_cases(
        {"case_ids": [case_id]}, current_user, db
    )


# ==================== 3.1.3.2 测试套件 + 版本基线（多基线并存） ====================

def _serialize_test_suite(s: TestSuite) -> dict:
    return {
        "id": str(s.id),
        "name": s.name,
        "description": s.description,
        "module": s.module,
        "case_ids": s.case_ids or [],
        "status": s.status,
        "created_at": to_utc_iso(s.created_at),
        "updated_at": to_utc_iso(s.updated_at),
    }


def _serialize_test_baseline(b: TestBaseLine, suite_name: str | None = None) -> dict:
    return {
        "id": str(b.id),
        "name": b.name,
        "description": b.description,
        "suite_id": str(b.suite_id) if b.suite_id else None,
        "suite_name": suite_name,
        "case_ids": b.case_ids or [],
        "status": b.status,
        "created_by": str(b.created_by) if b.created_by else None,
        "created_at": to_utc_iso(b.created_at),
        "updated_at": to_utc_iso(b.updated_at),
    }


@router.get("/test-suites", response_model=ApiResponse)
async def list_test_suites(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """测试套件列表"""
    q = select(TestSuite)
    cond = _tenant_where(TestSuite, current_user)
    if cond is not None:
        q = q.where(cond)
    rows = (await db.execute(q.order_by(TestSuite.created_at.desc()))).scalars().all()
    return ApiResponse(data={"items": [_serialize_test_suite(r) for r in rows], "total": len(rows)})


@router.post("/test-suites", response_model=ApiResponse)
async def create_test_suite(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """新建测试套件"""
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 不能为空")
    module = payload.get("module")
    if module and module not in _VALID_CASE_MODULES:
        raise HTTPException(status_code=400, detail=f"module 必须为: {sorted(_VALID_CASE_MODULES)}")
    case_ids = payload.get("case_ids") or []
    suite = TestSuite(
        name=name,
        description=payload.get("description"),
        module=module or None,
        case_ids=[str(c) for c in case_ids],
        status=payload.get("status", "active"),
        created_by=uuid.UUID(current_user["user_id"]),
        tenant_id=_effective_tenant(current_user),
    )
    db.add(suite)
    await db.commit()
    await db.refresh(suite)
    return ApiResponse(data=_serialize_test_suite(suite), message="测试套件已创建")


@router.put("/test-suites/{suite_id}", response_model=ApiResponse)
async def update_test_suite(
    suite_id: str,
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新测试套件（含重新圈定用例）"""
    try:
        sid = uuid.UUID(suite_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 suite_id")
    suite_q = select(TestSuite).where(TestSuite.id == sid)
    suite_cond = _tenant_where(TestSuite, current_user)
    if suite_cond is not None:
        suite_q = suite_q.where(suite_cond)
    suite = (await db.execute(suite_q)).scalar_one_or_none()
    if not suite:
        raise HTTPException(status_code=404, detail="测试套件不存在")
    if "name" in payload:
        n = (payload["name"] or "").strip()
        if not n:
            raise HTTPException(status_code=400, detail="name 不能为空")
        suite.name = n
    if "description" in payload:
        suite.description = payload["description"]
    if "module" in payload:
        m = payload.get("module")
        if m and m not in _VALID_CASE_MODULES:
            raise HTTPException(status_code=400, detail=f"module 必须为: {sorted(_VALID_CASE_MODULES)}")
        suite.module = m or None
    if "case_ids" in payload:
        suite.case_ids = [str(c) for c in (payload["case_ids"] or [])]
    if "status" in payload:
        suite.status = payload["status"]
    await db.commit()
    await db.refresh(suite)
    return ApiResponse(data=_serialize_test_suite(suite), message="测试套件已更新")


@router.delete("/test-suites/{suite_id}", response_model=ApiResponse)
async def delete_test_suite(
    suite_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除测试套件（不影响引用它的基线，基线退化为按 case_ids 执行）"""
    try:
        sid = uuid.UUID(suite_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 suite_id")
    suite_q = select(TestSuite).where(TestSuite.id == sid)
    suite_cond = _tenant_where(TestSuite, current_user)
    if suite_cond is not None:
        suite_q = suite_q.where(suite_cond)
    suite = (await db.execute(suite_q)).scalar_one_or_none()
    if not suite:
        raise HTTPException(status_code=404, detail="测试套件不存在")
    await db.delete(suite)
    await db.commit()
    return ApiResponse(message="测试套件已删除")


@router.get("/test-baselines", response_model=ApiResponse)
async def list_test_baselines(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """版本基线列表（多基线并存，各自独立）"""
    bl_q = select(TestBaseLine)
    bl_cond = _tenant_where(TestBaseLine, current_user)
    if bl_cond is not None:
        bl_q = bl_q.where(bl_cond)
    rows = (await db.execute(bl_q.order_by(TestBaseLine.created_at.desc()))).scalars().all()
    suites_q = select(TestSuite)
    suite_cond = _tenant_where(TestSuite, current_user)
    if suite_cond is not None:
        suites_q = suites_q.where(suite_cond)
    suites = {str(s.id): s for s in (await db.execute(suites_q)).scalars().all()}
    return ApiResponse(data={
        "items": [
            _serialize_test_baseline(b, suites.get(str(b.suite_id)) and suites[str(b.suite_id)].name)
            for b in rows
        ],
        "total": len(rows),
    })


@router.post("/test-baselines", response_model=ApiResponse)
async def create_test_baseline(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """新建版本基线（独立，无继承历史，可配置套件或用例）

    body: {"name", "description?", "suite_id"?, "case_ids"?}
    - suite_id 与 case_ids 二者其一提及其中一即可；新建时默认空用例范围。
    """
    name = (payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name 不能为空")
    baseline = TestBaseLine(
        name=name,
        description=payload.get("description"),
        suite_id=None,
        case_ids=[],
        status=payload.get("status", "active"),
        created_by=uuid.UUID(current_user["user_id"]),
        tenant_id=_effective_tenant(current_user),
    )
    if payload.get("suite_id"):
        try:
            baseline.suite_id = uuid.UUID(payload["suite_id"])
        except ValueError:
            pass
    if payload.get("case_ids"):
        baseline.case_ids = [str(c) for c in payload["case_ids"]]
    db.add(baseline)
    await db.commit()
    await db.refresh(baseline)
    return ApiResponse(data=_serialize_test_baseline(baseline), message="版本基线已创建（空基线，无历史执行记录）")


@router.put("/test-baselines/{baseline_id}", response_model=ApiResponse)
async def update_test_baseline(
    baseline_id: str,
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新版本基线（改名/改描述/改覆盖范围：套件或用例）"""
    try:
        bid = uuid.UUID(baseline_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 baseline_id")
    bl_q = select(TestBaseLine).where(TestBaseLine.id == bid)
    bl_cond = _tenant_where(TestBaseLine, current_user)
    if bl_cond is not None:
        bl_q = bl_q.where(bl_cond)
    bl = (await db.execute(bl_q)).scalar_one_or_none()
    if not bl:
        raise HTTPException(status_code=404, detail="版本基线不存在")
    if "name" in payload:
        n = (payload["name"] or "").strip()
        if not n:
            raise HTTPException(status_code=400, detail="name 不能为空")
        bl.name = n
    if "description" in payload:
        bl.description = payload["description"]
    if "suite_id" in payload:
        sid = payload.get("suite_id")
        if sid:
            try:
                bl.suite_id = uuid.UUID(sid)
            except ValueError:
                raise HTTPException(status_code=400, detail="无效的 suite_id")
        else:
            bl.suite_id = None
    if "case_ids" in payload:
        bl.case_ids = [str(c) for c in (payload["case_ids"] or [])]
    if "status" in payload:
        bl.status = payload["status"]
    await db.commit()
    await db.refresh(bl)
    return ApiResponse(data=_serialize_test_baseline(bl), message="版本基线已更新")


@router.delete("/test-baselines/{baseline_id}", response_model=ApiResponse)
async def delete_test_baseline(
    baseline_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除版本基线"""
    try:
        bid = uuid.UUID(baseline_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 baseline_id")
    bl_q = select(TestBaseLine).where(TestBaseLine.id == bid)
    bl_cond = _tenant_where(TestBaseLine, current_user)
    if bl_cond is not None:
        bl_q = bl_q.where(bl_cond)
    bl = (await db.execute(bl_q)).scalar_one_or_none()
    if not bl:
        raise HTTPException(status_code=404, detail="版本基线不存在")
    await db.delete(bl)
    await db.commit()
    return ApiResponse(message="版本基线已删除")


async def _resolve_baseline_cases(db: AsyncSession, bl: TestBaseLine) -> list:
    """解析基线覆盖范围对应的用例（auto+active 且带脚本的优先）。

    优先级：基线 case_ids > 套件(case_ids > 套件.module) > 全部。
    返回 [(case, script_path_or_None)]。
    """
    selected_ids = [c for c in (bl.case_ids or []) if c]
    suite = None
    if bl.suite_id and not selected_ids:
        suite = (await db.execute(select(TestSuite).where(TestSuite.id == bl.suite_id))).scalar_one_or_none()
    if suite and (suite.case_ids or []) and not selected_ids:
        selected_ids = [str(c) for c in suite.case_ids]

    q = select(TestCase)
    if selected_ids:
        try:
            cids = [uuid.UUID(c) for c in selected_ids]
            q = q.where(TestCase.id.in_(cids))
        except ValueError:
            q = q.where(TestCase.id.isnot(None))
    elif suite and suite.module:
        q = q.where(TestCase.module == suite.module)
    rows = (await db.execute(q)).scalars().all()
    return list(rows)


@router.post("/test-baselines/{baseline_id}/execute", response_model=ApiResponse)
async def execute_test_baseline(
    baseline_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:deploy"])),
    db: AsyncSession = Depends(get_db),
):
    """执行版本基线：解析该基线的覆盖范围 → 批量执行 → 记录 baseline_id 归属

    新建基线为空范围时返回 400 提示先配置套件或用例。
    """
    try:
        bid = uuid.UUID(baseline_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 baseline_id")
    bl_q = select(TestBaseLine).where(TestBaseLine.id == bid)
    bl_cond = _tenant_where(TestBaseLine, current_user)
    if bl_cond is not None:
        bl_q = bl_q.where(bl_cond)
    bl = (await db.execute(bl_q)).scalar_one_or_none()
    if not bl:
        raise HTTPException(status_code=404, detail="版本基线不存在")

    cases = await _resolve_baseline_cases(db, bl)
    if not cases:
        raise HTTPException(
            status_code=400,
            detail=f"基线「{bl.name}」尚未配置可执行的用例，请先配置测试套件或用例后再执行",
        )
    executable = [c for c in cases if c.auto and c.script_path]

    scripts = [c.script_path for c in executable]
    skipped_cases = [
        {"id": str(c.id), "name": c.name, "reason": "无脚本或非自动化用例"}
        for c in cases if not (c.auto and c.script_path)
    ]

    run = TestRun(
        scope="test_cases",
        baseline_id=bid,
        triggered_by=uuid.UUID(current_user["user_id"]),
        status="pending",
        skipped=len(skipped_cases),
        total=len(scripts),
        report_json={
            "scripts": scripts,
            "skipped_cases": skipped_cases,
            "case_ids": [str(c.id) for c in cases],
            "baseline_name": bl.name,
        },
        tenant_id=_effective_tenant(current_user),
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)

    try:
        from app.workers.celery_app import celery_app
        celery_app.send_task("ops.run_tests", args=[str(run.id), "test_cases", scripts])
    except Exception as e:
        from app.core.logging import logger
        logger.warning(f"Celery 任务派发失败: {e}")

    return ApiResponse(data={
        "test_run_id": str(run.id),
        "status": run.status,
        "scripts_to_run": len(scripts),
        "skipped_cases": len(skipped_cases),
        "baseline_id": str(bid),
    }, message=f"基线「{bl.name}」批量执行已触发：{len(scripts)} 个脚本运行，{len(skipped_cases)} 个跳过")


@router.get("/test-baselines/{baseline_id}/runs", response_model=ApiResponse)
async def test_baseline_runs(
    baseline_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """按基线查询其专属执行历史（新建基线无任何记录）"""
    return await test_runs(page, page_size, None, baseline_id, current_user, db)


# ==================== 3.1.4 配置中心接口 ====================


@router.get("/config/monitoring", response_model=ApiResponse)
async def get_monitoring_config(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取监控配置（租户覆盖 + 全局默认回退）"""
    scope_tid = _config_tenant_scope(current_user)
    rows = await _config_rows_for_scope(db, "monitoring", scope_tid)
    config = {r.key: r.value for r in rows}
    # 默认告警阈值
    config.setdefault("ttft_threshold_sec", 5)
    config.setdefault("error_rate_threshold", 0.05)
    config.setdefault("cache_hit_rate_threshold", 0.1)
    config.setdefault("celery_backlog_threshold", 100)
    config.setdefault("db_connections_threshold", 80)
    config.setdefault("collect_interval_sec", 30)
    return ApiResponse(data=config)


@router.put("/config/monitoring", response_model=ApiResponse)
async def update_monitoring_config(
    payload: dict,
    tenant_id: uuid.UUID | None = Query(None, description="super_admin 指定写入租户（省略=自身租户/全局）"),
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新监控配置（仅 admin/super_admin；写入当前租户，super_admin 可指定租户/全局）"""
    _require_config_admin(current_user)
    uid = uuid.UUID(current_user["user_id"])
    scope_tid = _config_target_tenant(current_user, tenant_id)
    payload.pop("tenant_id", None)
    for key, value in payload.items():
        existing = (
            await db.execute(
                select(OpsConfig).where(_config_upsert_where("monitoring", key, scope_tid))
            )
        ).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="monitoring", key=key, value=value, updated_by=uid, tenant_id=scope_tid))
    await db.commit()
    return ApiResponse(message="监控配置已更新")


@router.get("/config/pipeline", response_model=ApiResponse)
async def get_pipeline_config(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取流水线配置（租户覆盖 + 全局默认回退）"""
    scope_tid = _config_tenant_scope(current_user)
    rows = await _config_rows_for_scope(db, "pipeline", scope_tid)
    config = {r.key: r.value for r in rows}
    config.setdefault("docker_registry", settings.DOCKER_REGISTRY)
    config.setdefault("deploy_ssh_host", settings.DEPLOY_SSH_HOST)
    config.setdefault("deploy_ssh_user", settings.DEPLOY_SSH_USER)
    config.setdefault("env_vars", {})
    return ApiResponse(data=config)


@router.put("/config/pipeline", response_model=ApiResponse)
async def update_pipeline_config(
    payload: dict,
    tenant_id: uuid.UUID | None = Query(None, description="super_admin 指定写入租户（省略=自身租户/全局）"),
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新流水线配置（仅 admin/super_admin；写入当前租户，super_admin 可指定租户/全局）"""
    _require_config_admin(current_user)
    uid = uuid.UUID(current_user["user_id"])
    scope_tid = _config_target_tenant(current_user, tenant_id)
    payload.pop("tenant_id", None)
    for key, value in payload.items():
        existing = (
            await db.execute(
                select(OpsConfig).where(_config_upsert_where("pipeline", key, scope_tid))
            )
        ).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="pipeline", key=key, value=value, updated_by=uid, tenant_id=scope_tid))
    await db.commit()
    return ApiResponse(message="流水线配置已更新")


@router.get("/config/list", response_model=ApiResponse)
async def list_ops_config(
    category: str | None = Query(None, description="按分类筛选：monitoring|pipeline|tests|backup"),
    tenant_id: uuid.UUID | None = Query(None, description="super_admin 指定查看某租户配置（省略=自身租户视角/全局默认）"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """统一配置列表（B 批）：聚合各分类 OpsConfig 记录 → 配置项/分类/修改人/修改时间

    租户隔离：返回「当前租户配置（tenant 级）+ 全局默认（tenant_id NULL）」，
    同 key 租户级优先（scope="tenant"），全局项标记 scope="global"；
    super_admin（无归属租户）可经 tenant_id 参数查看指定租户，未传则只看全局默认。

    返回：
    - items: 配置项明细（按修改时间倒序，含 scope 字段）
    - stats: 各分类记录数 + 最近修改时间（按过滤后结果计算）
    """
    # 租户作用域：super_admin 显式指定优先；否则取当前用户视角（自身租户+全局 / 无租户则全局）
    scope_tid = tenant_id if (current_user.get("role") == "super_admin" and tenant_id is not None) else _config_tenant_scope(current_user)
    q = select(OpsConfig).where(_config_scope_filter(OpsConfig, scope_tid))
    if category:
        q = q.where(OpsConfig.category == category)
    q = q.order_by(OpsConfig.updated_at.desc())
    rows = (await db.execute(q)).scalars().all()
    # 租户覆盖全局：同 (category,key) 存在租户级记录时丢弃全局记录
    tenant_keys = {(r.category, r.key) for r in rows if r.tenant_id is not None}
    rows = [r for r in rows if not (r.tenant_id is None and (r.category, r.key) in tenant_keys)]

    # 关联修改人姓名
    user_ids = {r.updated_by for r in rows if r.updated_by}
    users: dict = {}
    if user_ids:
        us = (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()
        users = {u.id: u.username for u in us}

    category_labels = {
        "monitoring": "监控配置",
        "pipeline": "流水线配置",
        "tests": "测试配置",
        "backup": "备份配置",
    }

    items = []
    for r in rows:
        raw = r.value
        value = raw if not isinstance(raw, dict) else {k: str(v) for k, v in list(raw.items())[:5]}
        is_global = r.tenant_id is None
        updated_by = users.get(r.updated_by)
        items.append({
            "id": str(r.id),
            "category": r.category,
            "category_label": category_labels.get(r.category, r.category),
            "key": r.key,
            "value": value,
            # 全局默认配置项（tenant_id NULL 且无修改人）显示"系统默认/全局默认"
            "updated_by": updated_by or ("系统默认/全局默认" if is_global else "系统默认"),
            "scope": "global" if is_global else "tenant",
            "updated_at": to_utc_iso(r.updated_at) if r.updated_at else None,
        })

    stats = {}
    for cat in ("monitoring", "pipeline", "tests", "backup"):
        cat_rows = [r for r in rows if r.category == cat]
        last = None
        if cat_rows:
            last = max(r.updated_at for r in cat_rows)
        stats[cat] = {
            "count": len(cat_rows),
            "last_updated_at": to_utc_iso(last) if last else None,
        }

    return ApiResponse(data={"items": items, "total": len(items), "stats": stats})


# ==================== 3.1.4.1 Prompt 模板配置接口 ====================


class PromptPreviewRequest(BaseModel):
    """Prompt 预览请求体"""
    template: str
    variables: dict = {}


@router.get("/config/prompts", response_model=ApiResponse)
async def list_prompt_templates(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """列出所有 prompt 模板（含当前值 + 默认值 + 变量定义）"""
    from app.core.prompt_manager import PROMPT_DEFINITIONS, prompt_manager

    items = []
    for key, defn in PROMPT_DEFINITIONS.items():
        current_template = await prompt_manager.get_prompt(key)
        items.append({
            "key": key,
            "name": defn["name"],
            "description": defn["description"],
            "template": current_template,
            "default_template": prompt_manager._get_default_template(key),
            "required_vars": defn["required_vars"],
            "optional_vars": defn["optional_vars"],
        })
    return ApiResponse(data={"items": items})


@router.put("/config/prompts/{key}", response_model=ApiResponse)
async def update_prompt_template(
    key: str,
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """保存 prompt 模板（含语法 + 必需变量校验）"""
    from app.core.prompt_manager import PROMPT_DEFINITIONS, prompt_manager

    if key not in PROMPT_DEFINITIONS:
        raise HTTPException(status_code=404, detail=f"未知 prompt: {key}")

    template = (payload.get("template") or "").strip()
    if not template:
        raise HTTPException(status_code=400, detail="template 不能为空")

    # 校验
    result = prompt_manager.validate_template(key, template)
    if not result["valid"]:
        raise HTTPException(status_code=400, detail=result["error"])

    # 保存到 ops_config
    uid = uuid.UUID(current_user["user_id"])
    existing = (
        await db.execute(
            select(OpsConfig).where(
                and_(OpsConfig.category == "prompt", OpsConfig.key == key)
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.value = {"template": template}
        existing.updated_by = uid
    else:
        db.add(OpsConfig(category="prompt", key=key, value={"template": template}, updated_by=uid))
    await db.commit()

    # 清缓存立即生效
    prompt_manager.reload()
    return ApiResponse(message=f"prompt {key} 已保存并生效")


@router.post("/config/prompts/{key}/reset", response_model=ApiResponse)
async def reset_prompt_template(
    key: str,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """重置 prompt 为默认模板"""
    from app.core.prompt_manager import PROMPT_DEFINITIONS, prompt_manager

    if key not in PROMPT_DEFINITIONS:
        raise HTTPException(status_code=404, detail=f"未知 prompt: {key}")

    # 删除 DB 记录（回退到代码默认值）
    existing = (
        await db.execute(
            select(OpsConfig).where(
                and_(OpsConfig.category == "prompt", OpsConfig.key == key)
            )
        )
    ).scalar_one_or_none()
    if existing:
        await db.delete(existing)
        await db.commit()

    prompt_manager.reload()
    default_tpl = prompt_manager._get_default_template(key)
    return ApiResponse(data={"template": default_tpl}, message=f"prompt {key} 已重置为默认")


@router.post("/config/prompts/{key}/preview", response_model=ApiResponse)
async def preview_prompt_template(
    key: str,
    payload: PromptPreviewRequest,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """预览渲染 prompt（不保存）

    复用 prompt_manager.render_prompt 的兜底逻辑：referenced 变量先兜底空串再覆盖用户值，
    避免可选变量未传时 StrictUndefined 报错。
    """
    from app.core.prompt_manager import PROMPT_DEFINITIONS, prompt_manager

    if key not in PROMPT_DEFINITIONS:
        raise HTTPException(status_code=404, detail=f"未知 prompt: {key}")

    template = payload.template
    variables = payload.variables or {}

    # 校验模板语法 + 必需变量引用
    result = prompt_manager.validate_template(key, template)
    if not result["valid"]:
        raise HTTPException(status_code=400, detail=result["error"])

    # 校验必需变量是否提供（与运行时 render_prompt 一致）
    required = PROMPT_DEFINITIONS.get(key, {}).get("required_vars", [])
    missing = [v for v in required if v not in variables]
    if missing:
        raise HTTPException(status_code=400, detail=f"缺失必需变量: {missing}")

    # 复用 prompt_manager 的兜底逻辑：referenced 变量先兜底空串再覆盖用户值
    from jinja2 import Environment, StrictUndefined, meta
    env = Environment(autoescape=False, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    try:
        ast = env.parse(template)
        referenced = meta.find_undeclared_variables(ast)
        render_vars = {k: "" for k in referenced}
        render_vars.update(variables)
        tpl = env.from_string(template)
        rendered = tpl.render(**render_vars)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"渲染失败: {e}")

    return ApiResponse(data={"rendered": rendered})


# ==================== 3.1.5 审计日志接口 ====================


def _parse_iso_datetime(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        # 支持 ISO 8601 带时区或不带时区
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        # audit_logs.created_at 列为 WITHOUT TIME ZONE，统一转换为 naive UTC
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


@router.get("/audit/logs", response_model=ApiResponse)
async def audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    start_time: str | None = None,
    end_time: str | None = None,
    user_id: str | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    ip_address: str | None = None,
    keyword: str | None = None,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """审计日志列表（多维度筛选）"""
    q = select(AuditLog)
    count_q = select(func.count()).select_from(AuditLog)

    conditions = []
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditLog.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditLog.created_at <= et)
    if user_id:
        try:
            conditions.append(AuditLog.user_id == uuid.UUID(user_id))
        except ValueError:
            pass
    if action:
        conditions.append(AuditLog.action == action)
    if resource_type:
        conditions.append(AuditLog.resource_type == resource_type)
    if ip_address:
        conditions.append(AuditLog.ip_address.ilike(f"%{ip_address}%"))
    if keyword:
        # detail JSON 全文检索（PostgreSQL）
        conditions.append(AuditLog.detail.cast(__import__("sqlalchemy").Text).ilike(f"%{keyword}%"))

    if conditions:
        q = q.where(and_(*conditions))
        count_q = count_q.where(and_(*conditions))

    total = (await db.execute(count_q)).scalar()
    rows = (
        await db.execute(
            q.order_by(AuditLog.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [{
            "id": str(log.id),
            "user_id": str(log.user_id) if log.user_id else None,
            "tenant_id": str(log.tenant_id) if log.tenant_id else None,
            "action": log.action,
            "resource_type": log.resource_type,
            "resource_id": str(log.resource_id) if log.resource_id else None,
            "detail": log.detail,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent,
            "created_at": to_utc_iso(log.created_at),
        } for log in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/audit/logs/{log_id}", response_model=ApiResponse)
async def audit_log_detail(
    log_id: str,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """单条审计日志详情"""
    try:
        lid = uuid.UUID(log_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 log_id")
    log = (await db.execute(select(AuditLog).where(AuditLog.id == lid))).scalar_one_or_none()
    if not log:
        raise HTTPException(status_code=404, detail="审计日志不存在")
    return ApiResponse(data={
        "id": str(log.id),
        "user_id": str(log.user_id) if log.user_id else None,
        "tenant_id": str(log.tenant_id) if log.tenant_id else None,
        "action": log.action,
        "resource_type": log.resource_type,
        "resource_id": str(log.resource_id) if log.resource_id else None,
        "detail": log.detail,
        "ip_address": log.ip_address,
        "user_agent": log.user_agent,
        "created_at": to_utc_iso(log.created_at),
    })


@router.get("/audit/stats", response_model=ApiResponse)
async def audit_stats(
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """审计日志统计（按用户/操作类型/时间分布）

    注意：audit_logs.created_at 列为 WITHOUT TIME ZONE，需用 naive datetime 比较，
    避免asyncpg 抛 "can't subtract offset-naive and offset-aware datetimes"。
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    thirty_days_ago = now - timedelta(days=30)

    # 按用户统计 TOP 10
    by_user_rows = (
        await db.execute(
            select(
                AuditLog.user_id,
                func.count().label("cnt"),
                func.max(AuditLog.created_at).label("last_op"),
            )
            .where(AuditLog.user_id.isnot(None))
            .group_by(AuditLog.user_id)
            .order_by(func.count().desc())
            .limit(10)
        )
    ).all()
    by_user = []
    for r in by_user_rows:
        # join users 表取 display_name
        u = (await db.execute(select(User).where(User.id == r.user_id))).scalar_one_or_none()
        by_user.append({
            "user_id": str(r.user_id),
            "display_name": u.display_name if u else "(unknown)",
            "username": u.username if u else "",
            "count": r.cnt,
            "last_op": to_utc_iso(r.last_op),
        })

    # 按操作类型统计
    by_action_rows = (
        await db.execute(
            select(AuditLog.action, func.count().label("cnt"))
            .group_by(AuditLog.action)
            .order_by(func.count().desc())
        )
    ).all()
    by_action = [{"action": r.action, "count": r.cnt} for r in by_action_rows]

    # 按资源类型统计
    by_resource_rows = (
        await db.execute(
            select(AuditLog.resource_type, func.count().label("cnt"))
            .group_by(AuditLog.resource_type)
            .order_by(func.count().desc())
        )
    ).all()
    by_resource = [{"resource_type": r.resource_type, "count": r.cnt} for r in by_resource_rows]

    # 按日期统计（近 30 天）
    by_day_rows = (
        await db.execute(
            select(
                func.date_trunc("day", AuditLog.created_at).label("day"),
                func.count().label("cnt"),
            )
            .where(AuditLog.created_at >= thirty_days_ago)
            .group_by("day")
            .order_by("day")
        )
    ).all()
    by_day = [
        {"day": to_utc_iso(r.day) or "", "count": r.cnt}
        for r in by_day_rows
    ]

    # 失败操作统计（detail.status >= 400）
    # detail 是 JSON，需先用 as_string() 转 TEXT（即 PostgreSQL ->>），再 cast 为 INTEGER
    # 注意：JSON 路径访问在某些情况会失败，用 savepoint 保护，避免污染事务
    failed_count = 0
    try:
        async with db.begin_nested():
            failed_count = (
                await db.execute(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(
                        func.cast(AuditLog.detail["status"].as_string(), Integer) >= 400
                    )
                )
            ).scalar() or 0
    except Exception:
        # SQLite 或不支持 JSON 路径访问时降级
        pass

    # 今日统计（naive datetime，匹配 audit_logs.created_at 列类型）
    today_start = datetime.now(UTC).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    today_total = (
        await db.execute(
            select(func.count()).select_from(AuditLog).where(AuditLog.created_at >= today_start)
        )
    ).scalar() or 0
    today_users = (
        await db.execute(
            select(func.count(func.distinct(AuditLog.user_id)))
            .where(and_(AuditLog.created_at >= today_start, AuditLog.user_id.isnot(None)))
        )
    ).scalar() or 0
    today_failed = 0
    try:
        async with db.begin_nested():
            today_failed = (
                await db.execute(
                    select(func.count())
                    .select_from(AuditLog)
                    .where(
                        and_(
                            AuditLog.created_at >= today_start,
                            func.cast(AuditLog.detail["status"].as_string(), Integer) >= 400,
                        )
                    )
                )
            ).scalar() or 0
    except Exception:
        pass
    today_ips = (
        await db.execute(
            select(func.count(func.distinct(AuditLog.ip_address)))
            .where(and_(AuditLog.created_at >= today_start, AuditLog.ip_address.isnot(None)))
        )
    ).scalar() or 0

    return ApiResponse(data={
        "by_user": by_user,
        "by_action": by_action,
        "by_resource": by_resource,
        "by_day": by_day,
        "failed_count": failed_count,
        "today_total": today_total,
        "today_users": today_users,
        "today_failed": today_failed,
        "today_ips": today_ips,
    })


@router.get("/audit/export")
async def audit_export(
    format: str = Query("csv", regex="^(csv|json)$"),
    start_time: str | None = None,
    end_time: str | None = None,
    user_id: str | None = None,
    action: str | None = None,
    resource_type: str | None = None,
    ip_address: str | None = None,
    keyword: str | None = None,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """导出审计日志（CSV/JSON，流式输出）"""
    q = select(AuditLog)
    conditions = []
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditLog.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditLog.created_at <= et)
    if user_id:
        try:
            conditions.append(AuditLog.user_id == uuid.UUID(user_id))
        except ValueError:
            pass
    if action:
        conditions.append(AuditLog.action == action)
    if resource_type:
        conditions.append(AuditLog.resource_type == resource_type)
    if ip_address:
        conditions.append(AuditLog.ip_address.ilike(f"%{ip_address}%"))
    if keyword:
        conditions.append(AuditLog.detail.cast(__import__("sqlalchemy").Text).ilike(f"%{keyword}%"))
    if conditions:
        q = q.where(and_(*conditions))

    rows = (await db.execute(q.order_by(AuditLog.created_at.desc()).limit(10000))).scalars().all()

    if format == "json":
        data = [{
            "id": str(log.id),
            "user_id": str(log.user_id) if log.user_id else None,
            "action": log.action,
            "resource_type": log.resource_type,
            "resource_id": str(log.resource_id) if log.resource_id else None,
            "detail": log.detail,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent,
            "created_at": to_utc_iso(log.created_at),
        } for log in rows]
        content = json.dumps(data, ensure_ascii=False, indent=2)
        return StreamingResponse(
            iter([content.encode("utf-8")]),
            media_type="application/json",
            headers={"Content-Disposition": "attachment; filename=audit_logs.json"},
        )

    # CSV
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "id", "created_at", "user_id", "action", "resource_type",
        "resource_id", "ip_address", "status", "method", "path", "duration_ms",
    ])
    for log in rows:
        detail = log.detail or {}
        writer.writerow([
            str(log.id),
            to_utc_iso(log.created_at) or "",
            str(log.user_id) if log.user_id else "",
            log.action or "",
            log.resource_type or "",
            str(log.resource_id) if log.resource_id else "",
            log.ip_address or "",
            detail.get("status", ""),
            detail.get("method", ""),
            detail.get("path", ""),
            detail.get("duration_ms", ""),
        ])
    content = output.getvalue().encode("utf-8-sig")  # BOM 以便 Excel 正确识别中文
    return StreamingResponse(
        iter([content]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit_logs.csv"},
    )


# ==================== 3.1.6 审计日志增强（Phase 14-16） ====================


# ---------- SSE 实时监控端点 ----------


@router.get("/audit/stream")
async def audit_stream(
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
):
    """SSE 端点：实时推送新审计事件（订阅 Redis ops:audit:events 通道）

    连接建立后先发送最近 50 条历史事件，再订阅 pubsub 接收新事件。
    """
    async def event_generator():
        import redis.asyncio as aioredis

        from app.core.database import async_session_factory

        # 1. 先发送最近 50 条历史事件（避免订阅前产生的事件丢失）
        try:
            async with async_session_factory() as db:
                rows = (
                    await db.execute(
                        select(AuditLog).order_by(AuditLog.created_at.desc()).limit(50)
                    )
                ).scalars().all()
                for log in reversed(rows):  # 时间正序发送
                    event = {
                        "id": str(log.id),
                        "user_id": str(log.user_id) if log.user_id else None,
                        "action": log.action,
                        "resource_type": log.resource_type,
                        "ip_address": log.ip_address,
                        "status": (log.detail or {}).get("status"),
                        "duration_ms": (log.detail or {}).get("duration_ms"),
                        "path": (log.detail or {}).get("path"),
                        "method": (log.detail or {}).get("method"),
                        "created_at": to_utc_iso(log.created_at),
                    }
                    yield f"event: history\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"event: error\ndata: {json.dumps({'msg': f'加载历史失败: {e}'})}\n\n"

        # 2. 发送 hello 事件确认连接
        yield f"event: hello\ndata: {json.dumps({'connected': True, 'ts': datetime.now(UTC).isoformat()})}\n\n"

        # 3. 订阅 Redis pubsub
        r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        pubsub = r.pubsub()
        try:
            await pubsub.subscribe("ops:audit:events")
            async for message in pubsub.listen():
                if message["type"] == "message":
                    yield f"event: audit\ndata: {message['data']}\n\n"
        finally:
            try:
                await pubsub.unsubscribe("ops:audit:events")
            except Exception:
                pass
            await r.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # nginx 不缓冲
        },
    )


@router.get("/audit/alerts/stream")
async def audit_alerts_stream(
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
):
    """SSE 端点：实时推送异常告警（订阅 Redis ops:audit:alerts 通道）"""
    async def event_generator():
        import redis.asyncio as aioredis

        yield f"event: hello\ndata: {json.dumps({'connected': True, 'ts': datetime.now(UTC).isoformat()})}\n\n"

        r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        pubsub = r.pubsub()
        try:
            await pubsub.subscribe("ops:audit:alerts")
            async for message in pubsub.listen():
                if message["type"] == "message":
                    yield f"event: alert\ndata: {message['data']}\n\n"
        finally:
            try:
                await pubsub.unsubscribe("ops:audit:alerts")
            except Exception:
                pass
            await r.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------- 异常检测规则 CRUD ----------


@router.get("/audit/rules", response_model=ApiResponse)
async def list_audit_rules(
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """异常检测规则列表"""
    rows = (await db.execute(
        select(AuditRule).order_by(AuditRule.created_at.desc())
    )).scalars().all()
    return ApiResponse(data={"items": [_rule_to_dict(r) for r in rows], "total": len(rows)})


@router.post("/audit/rules", response_model=ApiResponse)
async def create_audit_rule(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """新建异常检测规则"""
    name = payload.get("name", "").strip()
    rule_type = payload.get("rule_type", "").strip()
    if not name or not rule_type:
        raise HTTPException(status_code=400, detail="name 和 rule_type 必填")
    if rule_type not in (
        "failure_rate_spike", "ip_concentration",
        "user_frequency_spike", "off_hours_sensitive",
        # M7: 密级维度高危规则
        "secret_retrieve_spike", "secret_403_storm",
        "combination_attack", "off_hours_secret",
    ):
        raise HTTPException(status_code=400, detail=f"不支持的 rule_type: {rule_type}")

    rule = AuditRule(
        name=name,
        rule_type=rule_type,
        enabled=payload.get("enabled", True),
        config=payload.get("config", {}),
        created_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return ApiResponse(data=_rule_to_dict(rule), message="规则已创建")


@router.put("/audit/rules/{rule_id}", response_model=ApiResponse)
async def update_audit_rule(
    rule_id: str,
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新异常检测规则"""
    try:
        rid = uuid.UUID(rule_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 rule_id")

    rule = (await db.execute(select(AuditRule).where(AuditRule.id == rid))).scalar_one_or_none()
    if not rule:
        raise HTTPException(status_code=404, detail="规则不存在")

    if "name" in payload:
        rule.name = payload["name"]
    if "enabled" in payload:
        rule.enabled = payload["enabled"]
    if "config" in payload:
        rule.config = payload["config"]
    await db.commit()
    await db.refresh(rule)
    return ApiResponse(data=_rule_to_dict(rule), message="规则已更新")


@router.delete("/audit/rules/{rule_id}", response_model=ApiResponse)
async def delete_audit_rule(
    rule_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除异常检测规则"""
    try:
        rid = uuid.UUID(rule_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 rule_id")

    rule = (await db.execute(select(AuditRule).where(AuditRule.id == rid))).scalar_one_or_none()
    if not rule:
        raise HTTPException(status_code=404, detail="规则不存在")
    await db.delete(rule)
    await db.commit()
    return ApiResponse(message="规则已删除")


@router.post("/audit/rules/{rule_id}/test", response_model=ApiResponse)
async def test_audit_rule(
    rule_id: str,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """dry-run 测试规则（返回最近 24h 命中数）

    简化实现：直接调用 audit_task._check_rule 逻辑（同步转异步）。
    """
    try:
        rid = uuid.UUID(rule_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 rule_id")

    rule = (await db.execute(select(AuditRule).where(AuditRule.id == rid))).scalar_one_or_none()
    if not rule:
        raise HTTPException(status_code=404, detail="规则不存在")

    # 在独立线程中执行同步检测函数（避免阻塞 event loop）
    import asyncio

    from app.workers import audit_task
    from app.workers.db import SyncSessionLocal

    def _run_sync_test():
        with SyncSessionLocal() as sync_db:
            try:
                alerts = audit_task._check_rule(sync_db, rule)
                return alerts
            finally:
                sync_db.close()

    try:
        alerts_data = await asyncio.to_thread(_run_sync_test)
        return ApiResponse(data={
            "matched_count": len(alerts_data),
            "sample_alerts": alerts_data[:5],  # 最多返回 5 条样本
        })
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"规则测试失败: {e}")


def _rule_to_dict(r: AuditRule) -> dict:
    return {
        "id": str(r.id),
        "name": r.name,
        "rule_type": r.rule_type,
        "enabled": r.enabled,
        "config": r.config,
        "last_triggered_at": to_utc_iso(r.last_triggered_at),
        "created_by": str(r.created_by) if r.created_by else None,
        "created_at": to_utc_iso(r.created_at),
        "updated_at": to_utc_iso(r.updated_at),
    }


# ---------- 异常告警查询 ----------


@router.get("/audit/alerts", response_model=ApiResponse)
async def list_audit_alerts(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: str | None = Query(None, alias="status"),
    severity: str | None = None,
    rule_id: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """异常告警列表（分页 + 多维筛选）"""
    q = select(AuditAlert)
    count_q = select(func.count()).select_from(AuditAlert)
    conditions = []
    if status_filter:
        conditions.append(AuditAlert.status == status_filter)
    if severity:
        conditions.append(AuditAlert.severity == severity)
    if rule_id:
        try:
            conditions.append(AuditAlert.rule_id == uuid.UUID(rule_id))
        except ValueError:
            pass
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditAlert.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditAlert.created_at <= et)
    if conditions:
        q = q.where(and_(*conditions))
        count_q = count_q.where(and_(*conditions))

    total = (await db.execute(count_q)).scalar() or 0
    rows = (
        await db.execute(
            q.order_by(AuditAlert.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_alert_to_dict(a) for a in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/audit/alerts/{alert_id}", response_model=ApiResponse)
async def get_audit_alert(
    alert_id: str,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """异常告警详情"""
    try:
        aid = uuid.UUID(alert_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 alert_id")
    alert = (await db.execute(select(AuditAlert).where(AuditAlert.id == aid))).scalar_one_or_none()
    if not alert:
        raise HTTPException(status_code=404, detail="告警不存在")
    return ApiResponse(data=_alert_to_dict(alert))


@router.post("/audit/alerts/{alert_id}/ack", response_model=ApiResponse)
async def ack_audit_alert(
    alert_id: str,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """确认告警（写 acknowledged_by/at + status='acknowledged'）"""
    try:
        aid = uuid.UUID(alert_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 alert_id")
    alert = (await db.execute(select(AuditAlert).where(AuditAlert.id == aid))).scalar_one_or_none()
    if not alert:
        raise HTTPException(status_code=404, detail="告警不存在")
    alert.status = "acknowledged"
    alert.acknowledged_by = uuid.UUID(current_user["user_id"])
    alert.acknowledged_at = datetime.utcnow()
    await db.commit()
    await db.refresh(alert)
    return ApiResponse(data=_alert_to_dict(alert), message="告警已确认")


def _alert_to_dict(a: AuditAlert) -> dict:
    return {
        "id": str(a.id),
        "rule_id": str(a.rule_id) if a.rule_id else None,
        "rule_name": a.rule_name,
        "severity": a.severity,
        "title": a.title,
        "description": a.description,
        "context": a.context,
        "status": a.status,
        "acknowledged_by": str(a.acknowledged_by) if a.acknowledged_by else None,
        "acknowledged_at": to_utc_iso(a.acknowledged_at),
        "created_at": to_utc_iso(a.created_at),
    }


# ---------- 操作回放 ----------


@router.get("/audit/replay/user/{user_id}", response_model=ApiResponse)
async def replay_by_user(
    user_id: str,
    start_time: str | None = None,
    end_time: str | None = None,
    limit: int = Query(500, ge=1, le=5000),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """按用户回放操作序列"""
    try:
        uid = uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 user_id")

    conditions = [AuditLog.user_id == uid]
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditLog.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditLog.created_at <= et)

    rows = (
        await db.execute(
            select(AuditLog)
            .where(and_(*conditions))
            .order_by(AuditLog.created_at.asc())
            .limit(limit)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_replay_item(log) for log in rows],
        "total": len(rows),
        "user_id": user_id,
    })


@router.get("/audit/replay/recent", response_model=ApiResponse)
async def replay_recent(
    limit: int = Query(500, ge=1, le=5000),
    start_time: str | None = None,
    end_time: str | None = None,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """最近操作回放（不限 user_id，按时间倒序）

    给前端"最近操作"快捷入口用，复用 _replay_item 序列化。
    """
    conditions = []
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditLog.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditLog.created_at <= et)

    q = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
    if conditions:
        q = q.where(and_(*conditions))

    rows = (await db.execute(q)).scalars().all()

    return ApiResponse(data={
        "items": [_replay_item(log) for log in rows],
        "total": len(rows),
    })


@router.get("/audit/replay/active-users", response_model=ApiResponse)
async def replay_active_users(
    limit: int = Query(50, ge=1, le=500),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """返回最近 30 天内有 audit_logs 的 distinct user_id 列表

    LEFT JOIN users 表带出 display_name/username，给前端用户下拉用。
    """
    now_naive = datetime.now(UTC).replace(tzinfo=None)
    since = now_naive - timedelta(days=30)

    rows = (
        await db.execute(
            select(
                AuditLog.user_id,
                func.max(AuditLog.created_at).label("last_op"),
                func.count().label("op_count"),
                User.display_name,
                User.username,
                User.email,
            )
            .outerjoin(User, User.id == AuditLog.user_id)
            .where(
                and_(
                    AuditLog.user_id.isnot(None),
                    AuditLog.created_at >= since,
                )
            )
            .group_by(AuditLog.user_id, User.display_name, User.username, User.email)
            .order_by(func.max(AuditLog.created_at).desc())
            .limit(limit)
        )
    ).all()

    items = [
        {
            "user_id": str(r.user_id),
            "display_name": r.display_name,
            "username": r.username,
            "email": r.email,
            "op_count": int(r.op_count),
            "last_op": to_utc_iso(r.last_op),
        }
        for r in rows
    ]

    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/audit/replay/sessions", response_model=ApiResponse)
async def replay_sessions(
    start_time: str | None = None,
    end_time: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """会话列表（按 IP + UA 聚合，30 分钟窗口）

    简化实现：按 IP + UA 分组，统计起止时间 + 操作数。
    真正的会话切分需要窗口函数，此处提供基础聚合。

    默认时间范围：未传 start_time/end_time 时查询最近 30 天。
    """
    # 默认时间范围：最近 30 天
    now_naive = datetime.now(UTC).replace(tzinfo=None)
    if not start_time:
        start_time = (now_naive - timedelta(days=30)).isoformat()
    if not end_time:
        end_time = now_naive.isoformat()

    conditions = [AuditLog.ip_address.isnot(None)]
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditLog.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditLog.created_at <= et)

    # 子查询：按 ip+ua 聚合
    rows = (
        await db.execute(
            select(
                AuditLog.ip_address,
                AuditLog.user_agent,
                func.count().label("op_count"),
                func.min(AuditLog.created_at).label("first_op"),
                func.max(AuditLog.created_at).label("last_op"),
                func.count(func.distinct(AuditLog.user_id)).label("user_count"),
            )
            .where(and_(*conditions))
            .group_by(AuditLog.ip_address, AuditLog.user_agent)
            .order_by(func.max(AuditLog.created_at).desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    # 生成会话 ID（ip+ua 的简单 hash）
    import hashlib
    items = []
    for r in rows:
        session_key = f"{r.ip_address}|{(r.user_agent or '')[:100]}"
        session_id = hashlib.md5(session_key.encode()).hexdigest()[:16]
        items.append({
            "session_id": session_id,
            "ip_address": r.ip_address,
            "user_agent": (r.user_agent or "")[:200],
            "op_count": int(r.op_count),
            "user_count": int(r.user_count),
            "first_op": to_utc_iso(r.first_op),
            "last_op": to_utc_iso(r.last_op),
        })

    return ApiResponse(data={
        "items": items,
        "page": page,
        "page_size": page_size,
    })


@router.get("/audit/replay/session/{session_id}", response_model=ApiResponse)
async def replay_by_session(
    session_id: str,
    limit: int = Query(500, ge=1, le=5000),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """按会话回放操作序列

    session_id 由 ip+ua 的 md5 hash 前 16 位生成（见 /replay/sessions）。
    此处需先反查 ip+ua，再查日志。
    """
    # 由于 session_id 是 hash，无法直接反查。简化方案：要求前端附带 ip+ua，
    # 或扩展为查询参数。此处先返回 400 提示。
    # 实际实现：前端应通过 /replay/sessions 列表点击进入，传递 ip_address + user_agent 查询参数。
    raise HTTPException(
        status_code=400,
        detail="请通过 /replay/by-ipua 接口查询，传递 ip_address 与 user_agent 参数",
    )


@router.get("/audit/replay/by-ipua", response_model=ApiResponse)
async def replay_by_ipua(
    ip_address: str = Query(..., description="IP 地址"),
    user_agent: str | None = Query(None, description="User-Agent"),
    start_time: str | None = None,
    end_time: str | None = None,
    limit: int = Query(500, ge=1, le=5000),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """按 IP + UA 回放操作序列（用于点击 /replay/sessions 中的会话）"""
    conditions = [AuditLog.ip_address == ip_address]
    if user_agent:
        conditions.append(AuditLog.user_agent == user_agent)
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditLog.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditLog.created_at <= et)

    rows = (
        await db.execute(
            select(AuditLog)
            .where(and_(*conditions))
            .order_by(AuditLog.created_at.asc())
            .limit(limit)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_replay_item(log) for log in rows],
        "total": len(rows),
        "ip_address": ip_address,
    })


def _replay_item(log: AuditLog) -> dict:
    detail = log.detail or {}
    return {
        "id": str(log.id),
        "created_at": to_utc_iso(log.created_at),
        "user_id": str(log.user_id) if log.user_id else None,
        "action": log.action,
        "resource_type": log.resource_type,
        "resource_id": str(log.resource_id) if log.resource_id else None,
        "ip_address": log.ip_address,
        "user_agent": log.user_agent,
        "path": detail.get("path"),
        "method": detail.get("method"),
        "status": detail.get("status"),
        "duration_ms": detail.get("duration_ms"),
        "query_params": detail.get("query_params"),
        # Task 3.1: 返回 before/after diff 字段（PUT/PATCH 资源修改快照，可能为 null）
        "before_value": log.before_value,
        "after_value": log.after_value,
    }


# ---------- 合规报表 ----------


@router.get("/audit/reports", response_model=ApiResponse)
async def list_audit_reports(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    period_type: str | None = None,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """报表列表（含归档记录）"""
    q = select(AuditReport)
    count_q = select(func.count()).select_from(AuditReport)
    if period_type:
        q = q.where(AuditReport.period_type == period_type)
        count_q = count_q.where(AuditReport.period_type == period_type)

    total = (await db.execute(count_q)).scalar() or 0
    rows = (
        await db.execute(
            q.order_by(AuditReport.generated_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_report_to_dict(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/audit/reports/{report_id}", response_model=ApiResponse)
async def get_audit_report(
    report_id: str,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """报表详情"""
    try:
        rid = uuid.UUID(report_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 report_id")
    report = (await db.execute(
        select(AuditReport).where(AuditReport.id == rid)
    )).scalar_one_or_none()
    if not report:
        raise HTTPException(status_code=404, detail="报表不存在")
    return ApiResponse(data=_report_to_dict(report))


def _read_archive_sha256(file_path: str) -> str | None:
    """读取归档文件同名 .sha256 签名文件中的哈希值

    .sha256 文件首行格式："sha256:<hex>  <filename>"，提取冒号后的哈希部分。
    文件不存在或格式异常时返回 None。
    """
    if not file_path:
        return None
    sha_path = f"{file_path}.sha256"
    if not os.path.exists(sha_path):
        return None
    try:
        with open(sha_path, encoding="utf-8") as f:
            first_line = f.readline().strip()
        # 格式："sha256:<hash>  <filename>" 或 "<hash>  <filename>"
        if first_line.startswith("sha256:"):
            return first_line.split("sha256:", 1)[1].split()[0].strip()
        return first_line.split()[0].strip() or None
    except Exception:
        return None


@router.get("/audit/reports/{report_id}/download")
async def download_audit_report(
    report_id: str,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """下载报表归档文件（文件不存在时从 summary 重建）

    若归档文件存在同名 .sha256 签名文件，响应头返回 X-Archive-Sha256 供客户端校验完整性。
    """
    try:
        rid = uuid.UUID(report_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 report_id")
    report = (await db.execute(
        select(AuditReport).where(AuditReport.id == rid)
    )).scalar_one_or_none()
    if not report:
        raise HTTPException(status_code=404, detail="报表不存在")

    # 文件存在：直接返回
    if report.file_path and os.path.exists(report.file_path):
        filename = os.path.basename(report.file_path)
        headers = {}
        sha = _read_archive_sha256(report.file_path)
        if sha:
            headers["X-Archive-Sha256"] = sha
        return FileResponse(
            report.file_path,
            media_type="application/json",
            filename=filename,
            headers=headers,
        )

    # 文件不存在但有 summary：从 summary 重建文件
    if report.summary:
        import json
        content = json.dumps({
            "report_id": str(report.id),
            "period_type": report.period_type,
            "period_start": to_utc_iso(report.period_start),
            "period_end": to_utc_iso(report.period_end),
            "summary": report.summary,
            "generated_at": to_utc_iso(report.generated_at),
            "generated_by": str(report.generated_by) if report.generated_by else None,
        }, ensure_ascii=False, indent=2, default=str)

        # 写入临时文件
        output_dir = settings.AUDIT_REPORT_OUTPUT_DIR
        os.makedirs(output_dir, exist_ok=True)
        filename = f"audit_report_{report.period_type}_{report.id}.json"
        temp_path = os.path.join(output_dir, filename)
        with open(temp_path, "w", encoding="utf-8") as f:
            f.write(content)

        # 更新 DB 中的 file_path
        report.file_path = temp_path
        await db.commit()

        headers = {}
        sha = _read_archive_sha256(temp_path)
        if sha:
            headers["X-Archive-Sha256"] = sha
        return FileResponse(
            temp_path,
            media_type="application/json",
            filename=filename,
            headers=headers,
        )

    raise HTTPException(status_code=404, detail="报表文件不存在且无摘要数据可重建")


def _report_period_label(period_type: str) -> str:
    """周期类型 → 中文标签"""
    return {
        "daily": "日报",
        "weekly": "周报",
        "monthly": "月报",
        "archive": "归档",
    }.get(period_type, period_type or "报表")


# 北京时区（UTC+8），用于报表时间显示
BEIJING_TZ = timezone(timedelta(hours=8))


def _to_beijing_str(dt, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """将 UTC datetime 转换为北京时间字符串

    数据库 datetime 列存 UTC 但无时区信息（naive），这里显式补 UTC 时区标记后转北京。
    已带时区的 datetime 保留原时区转换。
    """
    if dt is None:
        return "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(BEIJING_TZ).strftime(fmt)


def _build_report_docx(report: AuditReport, generated_by_name: str | None = None) -> bytes:
    """生成 Word（.docx）合规报表，返回二进制内容

    结构：标题 → 元信息表 → 摘要章节 → by_action → by_resource → top_users →
          by_business_entity（可选）→ by_day → 页脚
    """
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    doc = Document()
    summary = report.summary or {}

    # 标题
    title = doc.add_heading(f"审计合规{_report_period_label(report.period_type)}", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # 元信息表
    meta = doc.add_table(rows=5, cols=2)
    meta.style = "Light Grid Accent 1"
    meta_rows = [
        ("周期类型", _report_period_label(report.period_type)),
        ("生成时间", _to_beijing_str(report.generated_at)),
        ("起始时间", _to_beijing_str(report.period_start)),
        ("结束时间", _to_beijing_str(report.period_end)),
        ("生成人", generated_by_name or ("系统自动" if not report.generated_by else str(report.generated_by))),
    ]
    for i, (k, v) in enumerate(meta_rows):
        meta.cell(i, 0).text = k
        meta.cell(i, 1).text = str(v)

    # 摘要章节
    doc.add_heading("一、摘要", level=1)
    p = doc.add_paragraph()
    p.add_run(f"总操作数：{summary.get('total', 0)}\n")
    p.add_run(f"失败操作数：{summary.get('failed', 0)}\n")
    p.add_run(f"活跃用户数：{summary.get('active_users', 0)}\n")
    p.add_run(f"异常告警数：{summary.get('anomaly_count', 0)}")

    def _add_kv_table(title: str, items: list, headers: list, key_fields: list):
        doc.add_heading(title, level=1)
        if not items:
            doc.add_paragraph("（无数据）")
            return
        t = doc.add_table(rows=len(items) + 1, cols=len(headers))
        t.style = "Light Grid Accent 1"
        for i, h in enumerate(headers):
            t.cell(0, i).text = str(h)
        for r_idx, item in enumerate(items, start=1):
            for c_idx, f in enumerate(key_fields):
                t.cell(r_idx, c_idx).text = str(item.get(f, ""))

    # by_action
    _add_kv_table(
        "二、按操作类型分布（TOP10）",
        summary.get("by_action", []),
        ["操作类型", "次数"],
        ["action", "count"],
    )
    # by_resource
    _add_kv_table(
        "三、按资源类型分布（TOP10）",
        summary.get("by_resource", []),
        ["资源类型", "次数"],
        ["resource_type", "count"],
    )
    # top_users
    _add_kv_table(
        "四、TOP10 活跃用户",
        summary.get("top_users", []),
        ["用户 ID", "操作数", "失败数"],
        ["user_id", "op_count", "failed_count"],
    )
    # by_business_entity（仅当存在时）
    if summary.get("by_business_entity"):
        _add_kv_table(
            "五、业务实体维度（TOP10）",
            summary.get("by_business_entity", []),
            ["资源类型", "资源 ID", "操作次数"],
            ["resource_type", "resource_id", "count"],
        )
    # by_day
    _add_kv_table(
        "六、按日分布",
        summary.get("by_day", []),
        ["日期", "操作数"],
        ["day", "count"],
    )

    # 页脚
    doc.add_paragraph()
    footer = doc.add_paragraph()
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = footer.add_run(
        f"本报告由 RAG 知识库系统自动生成 | 生成时间："
        f"{_to_beijing_str(datetime.now(UTC))} (北京时间)"
    )
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _build_report_pdf(report: AuditReport, generated_by_name: str | None = None) -> bytes:
    """生成 PDF 合规报表，返回二进制内容（reportlab platypus）"""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    from app.core.logging import logger

    # 注册中文字体（WenQuanYi Zen Hei，Debian fonts-wqy-zenhei 包，TrueType 格式）
    # reportlab 不支持 NotoCJK 的 PostScript 轮廓 (.ttc CFF)，必须用 TrueType 字体
    # 默认 Helvetica 不含 CJK 字形，中文会显示为黑块/缺字
    CJK_FONT_PATHS = [
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    ]
    CJK_FONT_NAME = "Helvetica"  # 降级默认值
    for font_path in CJK_FONT_PATHS:
        try:
            pdfmetrics.registerFont(TTFont("WQYZenHei", font_path))
            CJK_FONT_NAME = "WQYZenHei"
            break
        except Exception as e:
            logger.warning(f"[report] 注册中文字体失败 ({font_path}): {e}")
    if CJK_FONT_NAME == "Helvetica":
        logger.warning("[report] 所有中文字体注册失败，PDF 中文将显示为黑块")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=1.5 * cm, bottomMargin=1.5 * cm)
    styles = getSampleStyleSheet()
    summary = report.summary or {}

    story = []
    title_style = ParagraphStyle(
        "TitleCN", parent=styles["Title"], fontName=CJK_FONT_NAME,
        fontSize=20, leading=26, alignment=1,
    )
    h1_style = ParagraphStyle(
        "H1CN", parent=styles["Heading1"], fontName=CJK_FONT_NAME,
        fontSize=14, leading=18, spaceBefore=10, spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "BodyCN", parent=styles["BodyText"], fontName=CJK_FONT_NAME,
        fontSize=10, leading=16,
    )
    footer_style = ParagraphStyle(
        "FooterCN", parent=styles["BodyText"], fontName=CJK_FONT_NAME,
        fontSize=9, leading=12,
        textColor=colors.HexColor("#999999"), alignment=1,
    )

    # 标题
    story.append(Paragraph(f"审计合规{_report_period_label(report.period_type)}", title_style))
    story.append(Spacer(1, 12))

    # 元信息表
    meta_data = [
        ["周期类型", _report_period_label(report.period_type)],
        ["生成时间", _to_beijing_str(report.generated_at)],
        ["起始时间", _to_beijing_str(report.period_start)],
        ["结束时间", _to_beijing_str(report.period_end)],
        ["生成人", generated_by_name or ("系统自动" if not report.generated_by else str(report.generated_by))],
    ]
    meta_table = Table(meta_data, colWidths=[3 * cm, 12 * cm])
    meta_table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f0f5ff")),
        ("FONTNAME", (0, 0), (-1, -1), CJK_FONT_NAME),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(meta_table)
    story.append(Spacer(1, 16))

    # 摘要章节
    story.append(Paragraph("一、摘要", h1_style))
    story.append(Paragraph(
        f"总操作数：{summary.get('total', 0)}<br/>"
        f"失败操作数：{summary.get('failed', 0)}<br/>"
        f"活跃用户数：{summary.get('active_users', 0)}<br/>"
        f"异常告警数：{summary.get('anomaly_count', 0)}",
        body_style,
    ))
    story.append(Spacer(1, 8))

    def _add_kv_section(title: str, items: list, headers: list, key_fields: list, colWidths=None):  # noqa: N803
        story.append(Paragraph(title, h1_style))
        if not items:
            story.append(Paragraph("（无数据）", body_style))
            story.append(Spacer(1, 6))
            return
        data = [headers]
        for item in items:
            data.append([str(item.get(f, "")) for f in key_fields])
        t = Table(data, colWidths=colWidths, repeatRows=1)
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f5ff")),
            ("FONTNAME", (0, 0), (-1, -1), CJK_FONT_NAME),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(t)
        story.append(Spacer(1, 8))

    # by_action
    _add_kv_section(
        "二、按操作类型分布（TOP10）",
        summary.get("by_action", []),
        ["操作类型", "次数"],
        ["action", "count"],
        colWidths=[10 * cm, 5 * cm],
    )
    # by_resource
    _add_kv_section(
        "三、按资源类型分布（TOP10）",
        summary.get("by_resource", []),
        ["资源类型", "次数"],
        ["resource_type", "count"],
        colWidths=[10 * cm, 5 * cm],
    )
    # top_users
    _add_kv_section(
        "四、TOP10 活跃用户",
        summary.get("top_users", []),
        ["用户 ID", "操作数", "失败数"],
        ["user_id", "op_count", "failed_count"],
        colWidths=[8 * cm, 4 * cm, 3 * cm],
    )
    # by_business_entity
    if summary.get("by_business_entity"):
        _add_kv_section(
            "五、业务实体维度（TOP10）",
            summary.get("by_business_entity", []),
            ["资源类型", "资源 ID", "操作次数"],
            ["resource_type", "resource_id", "count"],
            colWidths=[5 * cm, 6 * cm, 4 * cm],
        )
    # by_day
    _add_kv_section(
        "六、按日分布",
        summary.get("by_day", []),
        ["日期", "操作数"],
        ["day", "count"],
        colWidths=[10 * cm, 5 * cm],
    )

    # 页脚
    story.append(Spacer(1, 16))
    story.append(Paragraph(
        f"本报告由 RAG 知识库系统自动生成 | 生成时间："
        f"{_to_beijing_str(datetime.now(UTC))} (北京时间)",
        footer_style,
    ))

    doc.build(story)
    return buf.getvalue()


@router.get("/audit/reports/{report_id}/export")
async def export_audit_report(
    report_id: str,
    format: str = Query("word", regex="^(word|pdf)$"),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """导出合规报表为 Word（.docx）或 PDF 文件

    复用现有 AuditReport 记录的 summary 字段。生成失败返回 500，不影响 JSON 下载。
    """
    try:
        rid = uuid.UUID(report_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 report_id")
    report = (await db.execute(
        select(AuditReport).where(AuditReport.id == rid)
    )).scalar_one_or_none()
    if not report:
        raise HTTPException(status_code=404, detail="报表不存在")
    if not report.summary:
        raise HTTPException(status_code=400, detail="报表无摘要数据，无法导出")

    # 解析生成人显示名
    generated_by_name: str | None = None
    if report.generated_by:
        u = (await db.execute(
            select(User.display_name, User.username).where(User.id == report.generated_by)
        )).first()
        if u:
            generated_by_name = u.display_name or u.username

    # 文件名（不带扩展名）
    period_tag = report.period_start.strftime("%Y%m%d") if report.period_start else str(report.id)
    base_name = f"audit_report_{report.period_type}_{period_tag}"

    import asyncio
    try:
        if format == "word":
            content = await asyncio.to_thread(_build_report_docx, report, generated_by_name)
            ext = "docx"
            media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:  # pdf
            content = await asyncio.to_thread(_build_report_pdf, report, generated_by_name)
            ext = "pdf"
            media = "application/pdf"
    except Exception as e:
        from app.core.logging import logger
        logger.exception(f"[audit] 导出报表失败 report_id={report_id} format={format}")
        raise HTTPException(status_code=500, detail=f"导出失败: {e}")

    filename = f"{base_name}.{ext}"
    return StreamingResponse(
        io.BytesIO(content),
        media_type=media,
        headers={
            "Content-Type": "application/octet-stream",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.post("/audit/reports/generate", response_model=ApiResponse)
async def generate_audit_report(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """手动触发报表生成（同步执行 + 容错派发 Celery）

    payload: {period_type: daily|weekly|monthly|secret_access_weekly, period_start?, period_end?}
    """
    period_type = payload.get("period_type")
    if period_type not in ("daily", "weekly", "monthly", "secret_access_weekly"):
        raise HTTPException(status_code=400, detail="period_type 必须为 daily|weekly|monthly|secret_access_weekly")

    # 默认时间范围
    now_naive = datetime.now(UTC).replace(tzinfo=None)
    period_end = _parse_iso_datetime(payload.get("period_end")) if payload.get("period_end") else None
    period_start = _parse_iso_datetime(payload.get("period_start")) if payload.get("period_start") else None

    if not period_end or not period_start:
        if period_type == "daily":
            period_end = now_naive.replace(hour=0, minute=0, second=0, microsecond=0)
            period_start = period_end - timedelta(days=1)
        elif period_type in ("weekly", "secret_access_weekly"):
            period_end = now_naive.replace(hour=0, minute=0, second=0, microsecond=0)
            period_start = period_end - timedelta(days=7)
        else:  # monthly
            period_end = now_naive.replace(hour=0, minute=0, second=0, microsecond=0)
            if now_naive.month == 1:
                period_start = now_naive.replace(year=now_naive.year - 1, month=12, day=1,
                                                  hour=0, minute=0, second=0, microsecond=0)
            else:
                period_start = now_naive.replace(month=now_naive.month - 1, day=1,
                                                  hour=0, minute=0, second=0, microsecond=0)

    # 在独立线程中执行同步报表生成（复用 audit_task._build_report_summary）
    import asyncio

    from app.workers import audit_task
    from app.workers.db import SyncSessionLocal

    def _run_sync_generate():
        with SyncSessionLocal() as sync_db:
            try:
                if period_type == "secret_access_weekly":
                    summary = audit_task._build_secret_access_weekly_summary(sync_db, period_start, period_end)
                else:
                    summary = audit_task._build_report_summary(sync_db, period_start, period_end)
                report = AuditReport(
                    period_type=period_type,
                    period_start=period_start,
                    period_end=period_end,
                    summary=summary,
                    generated_by=uuid.UUID(current_user["user_id"]),
                )
                sync_db.add(report)
                sync_db.commit()
                sync_db.refresh(report)

                # 归档文件
                os.makedirs(settings.AUDIT_REPORT_OUTPUT_DIR, exist_ok=True)
                file_path = os.path.join(
                    settings.AUDIT_REPORT_OUTPUT_DIR,
                    f"report_{period_type}_{period_start.strftime('%Y%m%d_%H%M%S')}.json",
                )
                with open(file_path, "w", encoding="utf-8") as f:
                    json.dump({
                        "report_id": str(report.id),
                        "period_type": period_type,
                        "period_start": to_utc_iso(period_start),
                        "period_end": to_utc_iso(period_end),
                        "summary": summary,
                        "generated_at": to_utc_iso(report.generated_at),
                        "generated_by": current_user["user_id"],
                    }, f, ensure_ascii=False, indent=2, default=str)
                report.file_path = file_path
                sync_db.commit()
                sync_db.refresh(report)
                return report
            finally:
                sync_db.close()

    try:
        report = await asyncio.to_thread(_run_sync_generate)
        return ApiResponse(data=_report_to_dict(report), message="报表已生成")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"报表生成失败: {e}")


@router.get("/audit/reports/schedule", response_model=ApiResponse)
async def get_report_schedule(
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """查询报表邮件订阅配置"""
    rows = (await db.execute(
        select(OpsConfig).where(OpsConfig.category == "audit")
    )).scalars().all()
    config = {r.key: r.value for r in rows}

    # 报表订阅配置默认值
    schedule = {
        "daily_enabled": config.get("report_daily_enabled", False),
        "weekly_enabled": config.get("report_weekly_enabled", False),
        "monthly_enabled": config.get("report_monthly_enabled", False),
        "email_recipients": config.get("report_email_recipients", []),
    }
    return ApiResponse(data=schedule)


@router.put("/audit/reports/schedule", response_model=ApiResponse)
async def update_report_schedule(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新报表邮件订阅配置"""
    uid = uuid.UUID(current_user["user_id"])
    updates = {
        "report_daily_enabled": payload.get("daily_enabled"),
        "report_weekly_enabled": payload.get("weekly_enabled"),
        "report_monthly_enabled": payload.get("monthly_enabled"),
        "report_email_recipients": payload.get("email_recipients"),
    }

    for key, value in updates.items():
        if value is None:
            continue
        existing = (await db.execute(
            select(OpsConfig).where(
                and_(OpsConfig.category == "audit", OpsConfig.key == key)
            )
        )).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="audit", key=key, value=value, updated_by=uid))
    await db.commit()
    return ApiResponse(message="报表订阅配置已更新")


@router.get("/audit/risk-users", response_model=ApiResponse)
async def get_risk_users(
    start_time: str | None = None,
    end_time: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """TOP 风险用户

    风险评分 = 失败操作数 × failed_weight + 非工作时间操作数 × off_hours_weight + 删除操作数 × delete_weight
    权重从 ops_config.audit.risk_score_weights 读取（默认 2.0 / 1.5 / 1.0）
    """
    # 读取权重配置
    rows = (await db.execute(
        select(OpsConfig.value).where(
            and_(OpsConfig.category == "audit", OpsConfig.key == "risk_score_weights")
        )
    )).scalar_one_or_none()
    weights = rows or {"failed": 2.0, "off_hours": 1.5, "delete": 1.0}
    failed_w = float(weights.get("failed", 2.0))
    off_hours_w = float(weights.get("off_hours", 1.5))
    delete_w = float(weights.get("delete", 1.0))

    # 读取非工作时间
    off_start = (await db.execute(
        select(OpsConfig.value).where(
            and_(OpsConfig.category == "audit", OpsConfig.key == "off_hours_start")
        )
    )).scalar_one_or_none() or "22:00"
    off_end = (await db.execute(
        select(OpsConfig.value).where(
            and_(OpsConfig.category == "audit", OpsConfig.key == "off_hours_end")
        )
    )).scalar_one_or_none() or "06:00"

    # 时间范围
    conditions = [AuditLog.user_id.isnot(None)]
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(AuditLog.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(AuditLog.created_at <= et)

    # 查询所有相关日志（限制 10000 条避免内存爆炸）
    rows = (
        await db.execute(
            select(AuditLog).where(and_(*conditions)).order_by(AuditLog.created_at.desc()).limit(10000)
        )
    ).scalars().all()

    # 内存聚合
    from collections import defaultdict
    stats = defaultdict(lambda: {"failed": 0, "off_hours": 0, "delete": 0, "total": 0})

    def _is_off_hours(dt_str: str) -> bool:
        """检查时间字符串是否在非工作时间"""
        try:
            # dt_str 可能是 ISO 格式，提取 HH:MM
            dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
            local_hour_min = dt.strftime("%H:%M")
            if off_start <= off_end:
                return off_start <= local_hour_min <= off_end
            return local_hour_min >= off_start or local_hour_min <= off_end
        except Exception:
            return False

    for log in rows:
        uid_str = str(log.user_id)
        stats[uid_str]["total"] += 1
        detail = log.detail or {}
        status = detail.get("status", 0)
        if status and status >= 400:
            stats[uid_str]["failed"] += 1
        if log.action == "delete":
            stats[uid_str]["delete"] += 1
        if log.created_at and _is_off_hours(log.created_at.isoformat()):
            stats[uid_str]["off_hours"] += 1

    # 计算评分并排序
    user_scores = []
    for uid_str, s in stats.items():
        score = s["failed"] * failed_w + s["off_hours"] * off_hours_w + s["delete"] * delete_w
        user_scores.append({
            "user_id": uid_str,
            "score": round(score, 2),
            "failed": s["failed"],
            "off_hours": s["off_hours"],
            "delete": s["delete"],
            "total": s["total"],
        })

    user_scores.sort(key=lambda x: x["score"], reverse=True)
    return ApiResponse(data={"items": user_scores[:limit], "total": len(user_scores)})


def _report_to_dict(r: AuditReport) -> dict:
    return {
        "id": str(r.id),
        "period_type": r.period_type,
        "period_start": to_utc_iso(r.period_start),
        "period_end": to_utc_iso(r.period_end),
        "summary": r.summary,
        "generated_at": to_utc_iso(r.generated_at),
        "generated_by": str(r.generated_by) if r.generated_by else None,
        "file_path": r.file_path,
    }


# ---------- 保留策略 ----------


@router.get("/audit/retention", response_model=ApiResponse)
async def get_retention(
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """查询保留策略配置"""
    rows = (await db.execute(
        select(OpsConfig).where(OpsConfig.category == "audit")
    )).scalars().all()
    config = {r.key: r.value for r in rows}

    return ApiResponse(data={
        "retention_days": config.get("retention_days", 90),
        "realtime_push_enabled": config.get("realtime_push_enabled", True),
        "anomaly_check_enabled": config.get("anomaly_check_enabled", True),
        "off_hours_start": config.get("off_hours_start", "22:00"),
        "off_hours_end": config.get("off_hours_end", "06:00"),
        "report_email_recipients": config.get("report_email_recipients", []),
        "risk_score_weights": config.get(
            "risk_score_weights", {"failed": 2.0, "off_hours": 1.5, "delete": 1.0}
        ),
        "permanent_resource_types": config.get("permanent_resource_types", []),
    })


@router.put("/audit/retention", response_model=ApiResponse)
async def update_retention(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新保留策略配置

    新增 permanent_resource_types（list[str]）：被列入的资源类型永久保留，不被清理任务归档删除。
    """
    uid = uuid.UUID(current_user["user_id"])
    allowed_keys = {
        "retention_days", "realtime_push_enabled", "anomaly_check_enabled",
        "off_hours_start", "off_hours_end", "report_email_recipients",
        "risk_score_weights", "permanent_resource_types",
    }
    for key, value in payload.items():
        if key not in allowed_keys:
            continue
        # permanent_resource_types 必须为字符串列表
        if key == "permanent_resource_types":
            if not isinstance(value, list):
                raise HTTPException(
                    status_code=400,
                    detail="permanent_resource_types 必须为字符串列表",
                )
            value = [str(v) for v in value]
        existing = (await db.execute(
            select(OpsConfig).where(
                and_(OpsConfig.category == "audit", OpsConfig.key == key)
            )
        )).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="audit", key=key, value=value, updated_by=uid))
    await db.commit()
    return ApiResponse(message="保留策略已更新")


@router.post("/audit/retention/archive-now", response_model=ApiResponse)
async def archive_now(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """立即触发归档（参数：before_date）

    派发 Celery 任务执行（简化：直接派发 audit.retention_cleanup，并临时调整 cutoff）
    """
    before_date_str = payload.get("before_date")
    if not before_date_str:
        raise HTTPException(status_code=400, detail="before_date 必填（ISO 8601）")

    # 派发 Celery 任务（容错）
    try:
        from app.workers.celery_app import celery_app
        celery_app.send_task(
            "audit.retention_cleanup",
            kwargs={"before_date_override": before_date_str},
        )
        return ApiResponse(message=f"归档任务已派发（before_date={before_date_str}）")
    except Exception as e:
        from app.core.logging import logger
        logger.warning(f"归档任务派发失败: {e}")
        raise HTTPException(status_code=500, detail=f"归档任务派发失败: {e}")


# ---------- 诉讼保留（Legal Hold） ----------


def _hold_to_dict(h: AuditRetentionHold) -> dict:
    return {
        "id": str(h.id),
        "user_id": str(h.user_id) if h.user_id else None,
        "resource_type": h.resource_type,
        "resource_id": str(h.resource_id) if h.resource_id else None,
        "hold_type": h.hold_type,
        "reason": h.reason,
        "expires_at": to_utc_iso(h.expires_at),
        "created_by": str(h.created_by) if h.created_by else None,
        "created_at": to_utc_iso(h.created_at),
    }


@router.get("/audit/holds", response_model=ApiResponse)
async def list_audit_holds(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    hold_type: str | None = Query(None, description="按 hold_type 筛选：user|resource"),
    user_id: str | None = Query(None, description="按 user_id 筛选"),
    resource_type: str | None = Query(None, description="按 resource_type 筛选"),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """诉讼保留列表（支持 hold_type / user_id / resource_type 筛选 + 分页）"""
    q = select(AuditRetentionHold)
    count_q = select(func.count()).select_from(AuditRetentionHold)

    if hold_type:
        q = q.where(AuditRetentionHold.hold_type == hold_type)
        count_q = count_q.where(AuditRetentionHold.hold_type == hold_type)
    if user_id:
        try:
            uid_filter = uuid.UUID(user_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 user_id")
        q = q.where(AuditRetentionHold.user_id == uid_filter)
        count_q = count_q.where(AuditRetentionHold.user_id == uid_filter)
    if resource_type:
        q = q.where(AuditRetentionHold.resource_type == resource_type)
        count_q = count_q.where(AuditRetentionHold.resource_type == resource_type)

    total = (await db.execute(count_q)).scalar() or 0
    rows = (
        await db.execute(
            q.order_by(AuditRetentionHold.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_hold_to_dict(h) for h in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.post("/audit/holds", response_model=ApiResponse)
async def create_audit_hold(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """创建诉讼保留标记

    body 字段：
    - hold_type: user | resource（必填）
    - user_id: hold_type=user 时必填
    - resource_type + resource_id: hold_type=resource 时必填
    - reason: 保留原因（可选）
    - expires_at: ISO 8601 过期时间（可选，null 表示永久）
    """
    hold_type = payload.get("hold_type")
    if hold_type not in ("user", "resource"):
        raise HTTPException(status_code=400, detail="hold_type 必须为 user 或 resource")

    user_id_val = None
    resource_type_val = None
    resource_id_val = None

    if hold_type == "user":
        uid_str = payload.get("user_id")
        if not uid_str:
            raise HTTPException(status_code=400, detail="hold_type=user 时 user_id 必填")
        try:
            user_id_val = uuid.UUID(uid_str)
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 user_id")
    else:  # resource
        resource_type_val = payload.get("resource_type")
        rid_str = payload.get("resource_id")
        if not resource_type_val or not rid_str:
            raise HTTPException(
                status_code=400,
                detail="hold_type=resource 时 resource_type 和 resource_id 必填",
            )
        try:
            resource_id_val = uuid.UUID(rid_str)
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 resource_id")

    reason = payload.get("reason")
    expires_at = None
    expires_at_str = payload.get("expires_at")
    if expires_at_str:
        expires_at = _parse_iso_datetime(expires_at_str)
        if not expires_at:
            raise HTTPException(status_code=400, detail="无效的 expires_at（需 ISO 8601）")

    hold = AuditRetentionHold(
        user_id=user_id_val,
        resource_type=resource_type_val,
        resource_id=resource_id_val,
        hold_type=hold_type,
        reason=reason,
        expires_at=expires_at,
        created_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(hold)
    await db.commit()
    await db.refresh(hold)
    return ApiResponse(data=_hold_to_dict(hold), message="诉讼保留已创建")


@router.delete("/audit/holds/{hold_id}", response_model=ApiResponse)
async def delete_audit_hold(
    hold_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除（解除）诉讼保留标记"""
    try:
        hid = uuid.UUID(hold_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 hold_id")
    hold = (await db.execute(
        select(AuditRetentionHold).where(AuditRetentionHold.id == hid)
    )).scalar_one_or_none()
    if not hold:
        raise HTTPException(status_code=404, detail="诉讼保留不存在")
    await db.delete(hold)
    await db.commit()
    return ApiResponse(message="诉讼保留已解除")


@router.get("/audit/holds/active-check", response_model=ApiResponse)
async def check_active_hold(
    user_id: str | None = Query(None, description="查询该用户是否被 hold"),
    resource_type: str | None = Query(None, description="资源类型（与 resource_id 一起使用）"),
    resource_id: str | None = Query(None, description="资源 ID（与 resource_type 一起使用）"),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """查询指定 user 或 (resource_type, resource_id) 是否处于活跃 hold 状态

    仅返回未过期的 hold（expires_at 为 null 或 > 当前时间）。
    """
    now_naive = datetime.now(UTC).replace(tzinfo=None)
    conditions = [
        or_(
            AuditRetentionHold.expires_at.is_(None),
            AuditRetentionHold.expires_at > now_naive,
        ),
    ]
    has_filter = False

    if user_id:
        try:
            uid_filter = uuid.UUID(user_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 user_id")
        conditions.append(AuditRetentionHold.user_id == uid_filter)
        has_filter = True

    if resource_type and resource_id:
        try:
            rid_filter = uuid.UUID(resource_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 resource_id")
        conditions.append(AuditRetentionHold.resource_type == resource_type)
        conditions.append(AuditRetentionHold.resource_id == rid_filter)
        has_filter = True

    if not has_filter:
        raise HTTPException(
            status_code=400,
            detail="需提供 user_id 或 (resource_type + resource_id) 查询参数",
        )

    rows = (await db.execute(
        select(AuditRetentionHold).where(and_(*conditions))
    )).scalars().all()

    return ApiResponse(data={
        "held": len(rows) > 0,
        "holds": [_hold_to_dict(h) for h in rows],
    })


# ==================== 3.1.6 对话链路追踪接口 ====================


@router.get("/traces", response_model=ApiResponse)
async def list_chat_traces(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session_id: str | None = None,
    message_id: str | None = None,
    trace_id: str | None = None,
    status: str | None = Query(None, description="按节点状态筛选：success/failed/skipped"),
    start_time: str | None = None,
    end_time: str | None = None,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """对话链路追踪列表（按 trace_id 聚合分页）

    返回每个 trace 的汇总信息：trace_id/session_id/message_id/节点数/失败数/跳过数/总耗时/状态分布
    """
    from app.models.chat import ChatTrace

    # 构建基础筛选条件
    conditions = []
    if session_id:
        try:
            conditions.append(ChatTrace.session_id == uuid.UUID(session_id))
        except ValueError:
            pass
    if message_id:
        try:
            conditions.append(ChatTrace.message_id == uuid.UUID(message_id))
        except ValueError:
            pass
    if trace_id:
        try:
            conditions.append(ChatTrace.trace_id == uuid.UUID(trace_id))
        except ValueError:
            pass
    if start_time:
        st = _parse_iso_datetime(start_time)
        if st:
            conditions.append(ChatTrace.created_at >= st)
    if end_time:
        et = _parse_iso_datetime(end_time)
        if et:
            conditions.append(ChatTrace.created_at <= et)
    cond = _tenant_where(ChatTrace, current_user)
    if cond is not None:
        conditions.append(cond)

    # 按 trace_id 聚合的子查询
    # status 筛选：若有 status，则只返回包含该状态节点的 trace
    base_filter = and_(*conditions) if conditions else None

    # 先查出符合条件的 trace_id 列表（按首次创建时间倒序）
    # 使用 GROUP BY + MIN(created_at) 实现按 trace 首次出现时间倒序
    trace_id_q = (
        select(ChatTrace.trace_id, func.min(ChatTrace.created_at).label("first_created"))
        .group_by(ChatTrace.trace_id)
    )
    if base_filter is not None:
        trace_id_q = trace_id_q.where(base_filter)
    if status:
        # HAVING bool_or：trace 中至少一个节点匹配该状态
        trace_id_q = trace_id_q.having(func.bool_or(ChatTrace.status == status))
    trace_id_q = trace_id_q.order_by(func.min(ChatTrace.created_at).desc())

    # 分页：先对 trace_id 分页
    total_result = await db.execute(
        select(func.count()).select_from(trace_id_q.subquery())
    )
    total = total_result.scalar() or 0
    page_trace_ids_result = await db.execute(
        trace_id_q.offset((page - 1) * page_size).limit(page_size)
    )
    page_trace_ids = [row[0] for row in page_trace_ids_result.all()]

    if not page_trace_ids:
        return ApiResponse(data={"items": [], "total": total, "page": page, "page_size": page_size,
                                 "total_pages": max(1, (total + page_size - 1) // page_size)})

    # 查这些 trace_id 的所有节点
    nodes_q = select(ChatTrace).where(ChatTrace.trace_id.in_(page_trace_ids))
    if base_filter is not None:
        nodes_q = nodes_q.where(base_filter)
    nodes_q = nodes_q.order_by(ChatTrace.trace_id.desc(), ChatTrace.node_order.asc())
    nodes_result = await db.execute(nodes_q)
    all_nodes = nodes_result.scalars().all()

    # 按 trace_id 分组聚合
    from collections import defaultdict
    grouped = defaultdict(list)
    for n in all_nodes:
        grouped[n.trace_id].append(n)

    # 保持分页顺序
    items = []
    for tid in page_trace_ids:
        nodes = grouped.get(tid, [])
        if not nodes:
            continue
        status_summary = {"success": 0, "failed": 0, "skipped": 0}
        total_duration = 0
        message_id_val = None
        session_id_val = str(nodes[0].session_id)
        first_created = nodes[0].created_at
        user_query_val = None
        intent_val = None
        for n in nodes:
            status_summary[n.status] = status_summary.get(n.status, 0) + 1
            if n.duration_ms:
                total_duration += n.duration_ms
            if n.message_id:
                message_id_val = str(n.message_id)
            if n.created_at and (first_created is None or n.created_at < first_created):
                first_created = n.created_at
            # user_query 和 intent 对同一 trace 的所有节点相同，取首个非空值
            if user_query_val is None and n.user_query:
                user_query_val = n.user_query
            if intent_val is None and n.intent:
                intent_val = n.intent
        items.append({
            "trace_id": str(tid),
            "session_id": session_id_val,
            "message_id": message_id_val,
            "user_query": user_query_val,
            "intent": intent_val,
            "node_count": len(nodes),
            "failed_count": status_summary.get("failed", 0),
            "skipped_count": status_summary.get("skipped", 0),
            "success_count": status_summary.get("success", 0),
            "total_duration_ms": total_duration,
            "first_created_at": to_utc_iso(first_created),
            "status_summary": status_summary,
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.get("/traces/{trace_id}", response_model=ApiResponse)
async def get_chat_trace(
    trace_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """单次追踪详情（含所有节点，按 node_order 排序）"""
    from app.models.chat import ChatTrace
    try:
        tid = uuid.UUID(trace_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 trace_id")

    q = select(ChatTrace).where(ChatTrace.trace_id == tid)
    cond = _tenant_where(ChatTrace, current_user)
    if cond is not None:
        q = q.where(cond)
    result = await db.execute(q.order_by(ChatTrace.node_order.asc()))
    nodes = result.scalars().all()
    if not nodes:
        raise HTTPException(status_code=404, detail="追踪记录不存在")

    message_id_val = None
    for n in nodes:
        if n.message_id:
            message_id_val = str(n.message_id)
            break

    return ApiResponse(data={
        "trace_id": str(tid),
        "session_id": str(nodes[0].session_id),
        "message_id": message_id_val,
        "nodes": [
            {
                "id": str(n.id),
                "node_name": n.node_name,
                "node_label": n.node_label,
                "node_order": n.node_order,
                "status": n.status,
                "duration_ms": n.duration_ms,
                "error_message": n.error_message,
                "node_metadata": n.node_metadata,
                "created_at": to_utc_iso(n.created_at),
            }
            for n in nodes
        ],
    })


@router.get("/traces/{trace_id}/nodes", response_model=ApiResponse)
async def get_chat_trace_nodes(
    trace_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """仅节点列表（供前端节点图渲染）"""
    from app.models.chat import ChatTrace
    try:
        tid = uuid.UUID(trace_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 trace_id")

    q = select(ChatTrace).where(ChatTrace.trace_id == tid)
    cond = _tenant_where(ChatTrace, current_user)
    if cond is not None:
        q = q.where(cond)
    result = await db.execute(q.order_by(ChatTrace.node_order.asc()))
    nodes = result.scalars().all()
    if not nodes:
        raise HTTPException(status_code=404, detail="追踪记录不存在")

    return ApiResponse(data={
        "nodes": [
            {
                "id": str(n.id),
                "node_name": n.node_name,
                "node_label": n.node_label,
                "node_order": n.node_order,
                "status": n.status,
                "duration_ms": n.duration_ms,
                "error_message": n.error_message,
                "node_metadata": n.node_metadata,
            }
            for n in nodes
        ]
    })


@router.get("/traces/{trace_id}/nodes/{node_name}/diagnose")
async def diagnose_trace_node(
    trace_id: str,
    node_name: str,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """AI 诊断失败节点（本地 LLM 流式输出）

    流程：查 ChatTrace 获取节点信息 → 构造诊断 prompt → 调用本地 Qwen2.5-1.5B 流式输出
    SSE 事件：meta → 多个 chunk → done/error
    """
    from app.core.logging import logger
    from app.models.chat import ChatTrace

    try:
        tid = uuid.UUID(trace_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 trace_id")

    # 查目标节点
    target_q = select(ChatTrace).where(
        and_(ChatTrace.trace_id == tid, ChatTrace.node_name == node_name)
    )
    cond = _tenant_where(ChatTrace, current_user)
    if cond is not None:
        target_q = target_q.where(cond)
    target_result = await db.execute(target_q)
    target_node = target_result.scalar_one_or_none()
    if not target_node:
        raise HTTPException(status_code=404, detail=f"追踪记录中未找到节点: {node_name}")

    # 查所有节点（供 prompt 上下文）
    all_nodes_q = select(ChatTrace).where(ChatTrace.trace_id == tid)
    if cond is not None:
        all_nodes_q = all_nodes_q.where(cond)
    all_nodes_result = await db.execute(all_nodes_q.order_by(ChatTrace.node_order.asc()))
    all_nodes = all_nodes_result.scalars().all()

    # 构造诊断 prompt
    node_label = target_node.node_label
    node_status = target_node.status
    node_duration = target_node.duration_ms
    node_error = target_node.error_message or "无错误信息"
    node_meta = target_node.node_metadata or {}

    # 上下游节点上下文
    upstream_nodes = [n for n in all_nodes if n.node_order < target_node.node_order]
    downstream_nodes = [n for n in all_nodes if n.node_order > target_node.node_order]
    upstream_text = "\n".join([
        f"  - {n.node_label}（{n.status}, {n.duration_ms}ms）" +
        (f": {n.error_message}" if n.error_message else "")
        for n in upstream_nodes
    ]) or "  无"
    downstream_text = "\n".join([
        f"  - {n.node_label}（{n.status}, {n.duration_ms}ms）"
        for n in downstream_nodes
    ]) or "  无"

    # system_prompt 走可配置模板（prompt_manager 未配置时回退到代码默认值）
    from app.core.prompt_manager import prompt_manager as _pm
    system_prompt = await _pm.render_prompt("trace_diagnose", {"node_name": node_name})
    user_prompt = (
        f"## 目标节点\n"
        f"节点名称: {node_name}（{node_label}）\n"
        f"节点状态: {node_status}\n"
        f"耗时: {node_duration}ms\n"
        f"错误信息: {node_error}\n"
        f"节点元数据: {json.dumps(node_meta, ensure_ascii=False, default=str)}\n\n"
        f"## 上游节点\n{upstream_text}\n\n"
        f"## 下游节点\n{downstream_text}\n\n"
        f"请分析该节点{'失败' if node_status == 'failed' else '异常'}的原因并给出诊断建议。"
        f"如果该节点状态为 success/skipped，请说明该节点正常运行，但仍可分析潜在风险。"
    )

    # SSE 流式输出（复用 diagnose_service 的 LLM 调用模式）
    async def event_generator():
        # 先发送节点元信息
        meta = {
            "trace_id": str(tid),
            "node_name": node_name,
            "node_label": node_label,
            "node_status": node_status,
            "duration_ms": node_duration,
            "error_message": node_error,
        }
        yield f"data: {json.dumps({'type': 'meta', 'data': meta}, ensure_ascii=False)}\n\n"

        # 调用 LLM
        try:
            import httpx as _httpx

            from app.rag.llm_router import TASK_AGENT_DIAGNOSE, get_task_llm_config
            _cfg = get_task_llm_config(TASK_AGENT_DIAGNOSE)
            base_url = _cfg["base_url"]
            api_key = _cfg["api_key"]
            model = _cfg["model"]

            async with _httpx.AsyncClient(timeout=120.0) as client:
                async with client.stream(
                    "POST",
                    f"{base_url}/chat/completions",
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0.2,
                        "max_tokens": 1024,
                        "stream": True,
                    },
                    headers={"Authorization": f"Bearer {api_key}"},
                ) as response:
                    if response.status_code != 200:
                        body = await response.aread()
                        err_msg = f"LLM 调用失败 (HTTP {response.status_code}): {body.decode('utf-8', errors='ignore')[:500]}"
                        logger.error(f"[trace-diagnose] {err_msg}")
                        yield f"data: {json.dumps({'type': 'error', 'data': err_msg}, ensure_ascii=False)}\n\n"
                        return
                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        payload = line[6:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            chunk = json.loads(payload)
                            delta = chunk.get("choices", [{}])[0].get("delta", {})
                            content = delta.get("content")
                            if content:
                                yield f"data: {json.dumps({'type': 'chunk', 'data': content}, ensure_ascii=False)}\n\n"
                        except json.JSONDecodeError:
                            continue
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
        except Exception as e:
            err_msg = f"LLM 调用异常: {str(e)}"
            logger.error(f"[trace-diagnose] {err_msg}")
            yield f"data: {json.dumps({'type': 'error', 'data': err_msg}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # nginx 不缓冲
        },
    )


# ==================== P1-23: 日志聚合搜索 ====================


@router.get("/logs/search", response_model=ApiResponse)
async def search_logs(
    keyword: str = Query("", description="搜索关键词"),
    container: str = Query("", description="容器名称过滤（支持部分匹配）"),
    level: str = Query("", description="日志级别过滤 ERROR/WARNING/INFO/DEBUG"),
    tail: int = Query(500, ge=50, le=5000, description="每个容器取最近 N 行"),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """跨容器日志聚合搜索

    支持：
    - 关键词搜索（支持正则表达式）
    - 容器名称过滤
    - 日志级别过滤（ERROR/WARNING/INFO/DEBUG）
    - 控制每个容器拉取行数

    返回按时间倒序排列的日志条目列表。
    """
    import re

    from app.core.docker_client import get_container_logs, list_containers

    try:
        containers = await list_containers(include_all=True)
    except Exception as e:
        return ApiResponse(data={"items": [], "total": 0, "error": f"Docker 查询失败: {str(e)}"})

    # 过滤容器
    if container:
        containers = [c for c in containers if container.lower() in c["name"].lower()]

    # 排除无关容器（如 exporter、grafana、prometheus 等辅助服务）
    skip_patterns = ["exporter", "grafana", "prometheus", "alertmanager", "node_exporter"]
    containers = [
        c for c in containers
        if not any(p in c["name"].lower() for p in skip_patterns)
    ]

    # 日志级别正则
    level_pattern = re.compile(
        r"(ERROR|WARNING|WARN|INFO|DEBUG|CRITICAL|FATAL|TRACE)",
        re.IGNORECASE,
    )

    all_entries = []
    for c in containers:
        try:
            logs = await get_container_logs(c["name"], tail=tail)
        except Exception:
            continue

        for line in logs.split("\n"):
            line = line.strip()
            if not line:
                continue

            # 关键词过滤
            if keyword and keyword.lower() not in line.lower():
                continue

            # 日志级别过滤
            line_level = ""
            level_match = level_pattern.search(line)
            if level_match:
                line_level = level_match.group(1).upper()
                if line_level == "WARN":
                    line_level = "WARNING"

            if level and line_level.upper() != level.upper():
                continue

            all_entries.append({
                "container": c["name"],
                "service": c.get("service", ""),
                "level": line_level or "INFO",
                "message": line[:500],
                "timestamp": "",
            })

    # 限制返回数量
    all_entries = all_entries[:200]

    return ApiResponse(data={
        "items": all_entries,
        "total": len(all_entries),
        "containers_searched": len(containers),
    })


# ==================== P1-24: 服务依赖拓扑图 ====================


@router.get("/monitoring/topology", response_model=ApiResponse)
async def get_topology(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """服务依赖拓扑图：返回节点和边的 JSON 描述

    节点：各 Docker 容器服务
    边：基于服务间依赖关系推断（nginx → backend → postgres/redis/milvus/elasticsearch 等）
    """
    from app.core.docker_client import list_containers

    try:
        containers = await list_containers(include_all=True)
    except Exception as e:
        return ApiResponse(data={"nodes": [], "edges": [], "error": f"Docker 查询失败: {str(e)}"})

    # 构建节点
    nodes = []
    for c in containers:
        health = c.get("health", "unknown")
        status = c.get("status", "unknown")
        # 节点颜色
        if health == "healthy" or status == "running":
            color = "#52c41a"
        elif health == "unhealthy" or status == "exited":
            color = "#ff4d4f"
        elif status == "restarting":
            color = "#faad14"
        else:
            color = "#d9d9d9"

        nodes.append({
            "id": c["name"],
            "label": c.get("service", c["name"]),
            "image": c.get("image", ""),
            "status": c.get("status", ""),
            "health": health,
            "color": color,
            "group": _get_topology_group(c["name"]),
        })

    # 定义已知的服务依赖关系
    edges = _build_topology_edges(containers)

    return ApiResponse(data={"nodes": nodes, "edges": edges})


def _get_topology_group(name: str) -> str:
    """根据容器名称归类到拓扑分组"""
    name_lower = name.lower()
    if "nginx" in name_lower:
        return "gateway"
    if "backend" in name_lower:
        return "application"
    if "frontend" in name_lower:
        return "frontend"
    if "celery" in name_lower or "worker" in name_lower:
        return "worker"
    if "postgres" in name_lower:
        return "database"
    if "redis" in name_lower:
        return "cache"
    if "milvus" in name_lower:
        return "vector"
    if "elasticsearch" in name_lower:
        return "search"
    if "neo4j" in name_lower:
        return "graph"
    if "minio" in name_lower:
        return "storage"
    if "ollama" in name_lower:
        return "llm"
    if "prometheus" in name_lower:
        return "monitoring"
    if "grafana" in name_lower:
        return "monitoring"
    if "alertmanager" in name_lower:
        return "monitoring"
    if "etcd" in name_lower:
        return "infrastructure"
    return "other"


def _build_topology_edges(containers: list) -> list:
    """基于容器名称推断服务依赖边"""
    edges = []
    names = {c["name"] for c in containers}

    # 定义已知依赖关系：源 → 目标
    known_deps = [
        ("nginx", "backend"),
        ("nginx", "frontend"),
        ("backend", "postgres"),
        ("backend", "redis"),
        ("backend", "milvus"),
        ("backend", "elasticsearch"),
        ("backend", "neo4j"),
        ("backend", "minio"),
        ("backend", "ollama"),
        ("celery", "postgres"),
        ("celery", "redis"),
        ("celery", "milvus"),
        ("celery", "elasticsearch"),
        ("prometheus", "postgres"),
        ("prometheus", "redis"),
        ("prometheus", "backend"),
        ("grafana", "prometheus"),
        ("alertmanager", "prometheus"),
        ("milvus", "etcd"),
        ("milvus", "minio"),
    ]

    for src_key, dst_key in known_deps:
        src_names = [n for n in names if src_key in n.lower()]
        dst_names = [n for n in names if dst_key in n.lower()]
        for s in src_names:
            for d in dst_names:
                if s != d:
                    edges.append({"source": s, "target": d})

    return edges


# ==================== P1-25: 一键诊断报告 ====================


@router.post("/monitoring/diagnose-report", response_model=ApiResponse)
async def generate_diagnose_report(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """一键诊断报告：汇总健康/告警/日志/资源/审计生成综合诊断报告

    返回结构：
    - health: 服务健康状态汇总
    - alerts: 活跃告警
    - resources: 资源使用
    - audit: 审计异常
    - summary: 综合评分和建议
    - generated_at: 生成时间
    """
    from app.core.docker_client import list_containers

    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "health": {},
        "alerts": {},
        "resources": {},
        "audit": {},
        "summary": {"score": 100, "issues": [], "suggestions": []},
    }

    # 1. 健康状态
    try:
        containers = await list_containers(include_all=True)
        healthy = sum(1 for c in containers if c.get("health") == "healthy" or c.get("status") == "running")
        unhealthy = sum(1 for c in containers if c.get("health") == "unhealthy" or c.get("status") == "exited")
        warning = len(containers) - healthy - unhealthy

        report["health"] = {
            "total": len(containers),
            "healthy": healthy,
            "unhealthy": unhealthy,
            "warning": warning,
            "status": "critical" if unhealthy > 0 else ("warning" if warning > 0 else "good"),
            "details": [
                {
                    "name": c["name"],
                    "status": c.get("status", ""),
                    "health": c.get("health", "unknown"),
                }
                for c in containers
            ],
        }
        if unhealthy > 0:
            report["summary"]["score"] -= 30
            report["summary"]["issues"].append(f"{unhealthy} 个服务不健康")
            report["summary"]["suggestions"].append("检查不健康服务的日志，必要时重启服务")
    except Exception as e:
        report["health"] = {"error": str(e)}
        report["summary"]["score"] -= 10

    # 2. 活跃告警（Alertmanager v2 state 为 active/suppressed，按 severity 评估综合分数）
    try:
        alerts, alerts_err = await _alertmanager_alerts()
        active = [a for a in alerts if a.get("status", {}).get("state") in ("active", "unprocessed", "firing")]
        critical = sum(1 for a in active if a.get("labels", {}).get("severity") == "critical")
        warning = sum(1 for a in active if a.get("labels", {}).get("severity") == "warning")
        info = sum(1 for a in active if a.get("labels", {}).get("severity") == "info")
        report["alerts"] = {
            "total": len(alerts),
            "active": len(active),
            "critical": critical,
            "warning": warning,
            "info": info,
            "error": alerts_err,
            "status": "critical" if critical > 0 else ("warning" if warning > 0 else ("info" if info > 0 else "good")),
        }
        if critical > 0:
            report["summary"]["score"] -= 25
            report["summary"]["issues"].append(f"{critical} 个严重告警")
            report["summary"]["suggestions"].append("立即处理严重告警，查看 Alertmanager 详情")
        elif warning > 0:
            report["summary"]["score"] -= 10
            report["summary"]["issues"].append(f"{warning} 个警告级告警")
            report["summary"]["suggestions"].append("关注警告级告警，及时排查潜在风险")
        elif info > 0:
            report["summary"]["score"] -= 3
            report["summary"]["issues"].append(f"{info} 个信息级告警")
    except Exception as e:
        report["alerts"] = {"error": str(e)}
        report["summary"]["score"] -= 5

    # 3. 资源使用
    try:
        cpu_query = '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)'
        mem_query = '(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100'
        disk_query = '(1 - (node_filesystem_avail_bytes{fstype!=""} / node_filesystem_size_bytes{fstype!=""})) * 100'

        cpu_results = await _prometheus_query(cpu_query)
        mem_results = await _prometheus_query(mem_query)
        disk_results = await _prometheus_query(disk_query)

        cpu_val = round(float(cpu_results[0]["value"][1]) if cpu_results else 0, 2)
        mem_val = round(float(mem_results[0]["value"][1]) if mem_results else 0, 2)
        disk_val = round(float(disk_results[0]["value"][1]) if disk_results else 0, 2)

        report["resources"] = {
            "cpu_percent": cpu_val,
            "memory_percent": mem_val,
            "disk_percent": disk_val,
            "status": "critical" if cpu_val > 90 or mem_val > 90 else ("warning" if cpu_val > 70 or mem_val > 70 else "good"),
        }

        if cpu_val > 90:
            report["summary"]["score"] -= 20
            report["summary"]["issues"].append(f"CPU 使用率 {cpu_val}%（超过90%）")
            report["summary"]["suggestions"].append("检查高 CPU 使用率进程，考虑扩容")
        elif cpu_val > 70:
            report["summary"]["score"] -= 5
            report["summary"]["issues"].append(f"CPU 使用率 {cpu_val}%（超过70%）")

        if mem_val > 90:
            report["summary"]["score"] -= 20
            report["summary"]["issues"].append(f"内存使用率 {mem_val}%（超过90%）")
            report["summary"]["suggestions"].append("检查内存泄漏，考虑增加内存或扩容")
        elif mem_val > 70:
            report["summary"]["score"] -= 5
            report["summary"]["issues"].append(f"内存使用率 {mem_val}%（超过70%）")
    except Exception as e:
        report["resources"] = {"error": str(e)}
        report["summary"]["score"] -= 5

    # 4. 审计异常
    try:
        one_hour_ago = datetime.utcnow() - timedelta(hours=1)
        anomaly_q = select(func.count(AuditLog.id)).where(
            AuditLog.created_at >= one_hour_ago,
            AuditLog.action_type.in_(["login_failed", "permission_denied", "delete", "config_change"]),
        )
        anomaly_count = (await db.execute(anomaly_q)).scalar() or 0

        report["audit"] = {
            "anomaly_count_1h": anomaly_count,
            "status": "warning" if anomaly_count > 10 else "good",
        }

        if anomaly_count > 10:
            report["summary"]["score"] -= 10
            report["summary"]["issues"].append(f"近1小时 {anomaly_count} 条异常审计记录")
            report["summary"]["suggestions"].append("审查审计日志，排查异常操作")
    except Exception as e:
        report["audit"] = {"error": str(e)}

    # 5. 综合评分
    report["summary"]["score"] = max(0, min(100, report["summary"]["score"]))
    if report["summary"]["score"] >= 90:
        report["summary"]["level"] = "good"
    elif report["summary"]["score"] >= 60:
        report["summary"]["level"] = "warning"
    else:
        report["summary"]["level"] = "critical"

    if not report["summary"]["issues"]:
        report["summary"]["issues"].append("系统运行正常，未发现明显问题")
        report["summary"]["suggestions"].append("继续保持监控，建议定期巡检")

    return ApiResponse(data=report)


# ========== P2-36: 备份管理 ==========

DEFAULT_BACKUP_CONFIG = {
    "enabled": False,
    "frequency": "daily",   # daily|weekly|monthly
    "hour": 2,
    "minute": 0,
    "weekday": 0,           # 0-6，frequency=weekly 时生效
    "day_of_month": 1,      # 1-31，frequency=monthly 时生效
    "scope": "full",        # "full" 或表名列表
    "backup_type": "sql",   # sql(plain SQL) | custom(压缩快照，pg_restore 恢复)
    "include_minio": False, # 是否同时备份 MinIO 对象存储
    "auto_cleanup": True,   # 是否自动删除过期备份
    "retention": 10,        # 保留最近份数（最多 10 份）
}


def _backup_size_display(size: int) -> str:
    if size > 1024 * 1024:
        return f"{size / 1024 / 1024:.2f} MB"
    if size > 1024:
        return f"{size / 1024:.2f} KB"
    return f"{size} B"


def _backup_record_to_dict(rec) -> dict:
    return {
        "id": str(rec.id),
        "task_type": rec.task_type,
        "name": rec.file_name,
        "scope": rec.scope or "full",
        "status": rec.status,
        "progress": rec.progress,
        "message": rec.message,
        "backup_type": rec.backup_type or "sql",
        "storage": list(rec.storage or ["postgres"]),
        "file_name": rec.file_name,
        "file_size": rec.file_size or 0,
        "size_display": _backup_size_display(rec.file_size or 0),
        "minio_file_name": rec.minio_file_name,
        "minio_file_size": rec.minio_file_size or 0,
        "minio_size_display": _backup_size_display(rec.minio_file_size or 0),
        "duration_ms": rec.duration_ms or 0,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
        "started_at": rec.started_at.isoformat() if rec.started_at else None,
        "finished_at": rec.finished_at.isoformat() if rec.finished_at else None,
    }


async def _get_backup_config(db: AsyncSession, current_user: dict | None = None) -> dict:
    """读取定时备份配置（租户覆盖 + 全局默认回退；未传 current_user 时按全局默认读取）"""
    scope_tid = _config_tenant_scope(current_user) if current_user else None
    rows = await _config_rows_for_scope(db, "backup", scope_tid)
    row = next((r for r in rows if r.key == "schedule"), None)
    cfg = DEFAULT_BACKUP_CONFIG.copy()
    if row and row.value:
        cfg.update({k: v for k, v in row.value.items() if k != "last_run_key"})
    return cfg


class BackupTriggerRequest(BaseModel):
    scope: Any = "full"  # "full" 或表名列表
    backup_type: str = "sql"  # sql | custom(压缩快照)
    include_minio: bool = False  # 是否同时备份 MinIO 对象存储


class BackupConfigRequest(BaseModel):
    enabled: bool = False
    frequency: str = "daily"
    hour: int = 2
    minute: int = 0
    weekday: int = 0
    day_of_month: int = 1
    scope: Any = "full"
    backup_type: str = "sql"  # sql | custom(压缩快照)
    include_minio: bool = False  # 是否同时备份 MinIO
    auto_cleanup: bool = True
    retention: int = 10


class BackupRestoreRequest(BaseModel):
    targets: list[str] = ["postgres"]  # 恢复目标：["postgres"] / ["minio"] / ["postgres","minio"]
    rebuild: list[str] = []  # 恢复后重建派生数据：["embeddings"]（Milvus/ES）/ ["graph"]（Neo4j）


@router.get("/backup", response_model=ApiResponse)
async def list_backups(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取备份配置与备份记录（含历史 .sql 文件）"""
    from datetime import datetime
    from pathlib import Path

    config = await _get_backup_config(db)

    rows = (
        await db.execute(
            select(BackupRecord).order_by(BackupRecord.created_at.desc()).limit(100)
        )
    ).scalars().all()
    records = [_backup_record_to_dict(r) for r in rows]

    # 合并目录中尚未入库的历史备份文件
    known = {r["name"] for r in records if r.get("name")}
    backup_dir = Path("/app/backups")
    legacy = []
    if backup_dir.exists():
        legacy_files = (
            sorted(backup_dir.glob("*.sql"), key=lambda x: x.stat().st_mtime, reverse=True)
            + sorted(backup_dir.glob("*.dump"), key=lambda x: x.stat().st_mtime, reverse=True)
            + sorted(backup_dir.glob("*.tar.gz"), key=lambda x: x.stat().st_mtime, reverse=True)
        )
        for f in legacy_files:
            if f.name in known:
                continue
            stat = f.stat()
            legacy.append({
                "id": f"legacy_{f.name}",
                "task_type": "legacy",
                "name": f.name,
                "scope": "full",
                "status": "success",
                "progress": 100,
                "message": None,
                "backup_type": "custom" if f.name.endswith(".dump") else "sql",
                "storage": ["postgres"],
                "file_name": f.name,
                "file_size": stat.st_size,
                "size_display": _backup_size_display(stat.st_size),
                "minio_file_name": None,
                "minio_file_size": 0,
                "minio_size_display": "-",
                "duration_ms": 0,
                "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                "started_at": None,
                "finished_at": None,
            })

    items = legacy + records

    # B 批：备份统计（全量口径，含历史文件），供顶部统计卡
    stats = {
        "total": len(items),
        "success": sum(1 for it in items if it.get("status") == "success"),
        "failed": sum(1 for it in items if it.get("status") == "failed"),
        "running": sum(1 for it in items if it.get("status") in ("running", "pending")),
        "total_size_bytes": sum(int(it.get("file_size") or 0) for it in items),
        "total_size_display": _backup_size_display(
            sum(int(it.get("file_size") or 0) for it in items)
        ),
    }

    return ApiResponse(data={"items": items, "total": len(items), "config": config, "stats": stats})


@router.post("/backup/trigger", response_model=ApiResponse)
async def trigger_backup(
    req: BackupTriggerRequest | None = None,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """触发手动备份：创建记录并派发异步备份任务（支持指定备份范围/类型/MinIO）"""
    scope = req.scope if req and req.scope else "full"
    backup_type = (req.backup_type if req and req.backup_type else "sql").lower()
    if backup_type not in ("sql", "custom"):
        raise HTTPException(status_code=400, detail="backup_type 必须为 sql 或 custom")
    include_minio = bool(req.include_minio) if req else False
    storage = ["postgres"] + (["minio"] if include_minio else [])

    record = BackupRecord(
        task_type="manual",
        scope=scope,
        status="pending",
        progress=0,
        backup_type=backup_type,
        storage=storage,
        triggered_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)

    # 派发异步备份任务
    from app.workers.backup_task import manual_backup_task
    manual_backup_task.delay(str(record.id))

    # 审计日志
    db.add(AuditLog(
        user_id=uuid.UUID(current_user["user_id"]),
        action="backup_trigger",
        resource_type="backup",
        detail={"record_id": str(record.id), "scope": scope, "backup_type": backup_type, "storage": storage},
        ip_address=current_user.get("ip_address"),
    ))
    await db.commit()

    return ApiResponse(message="备份任务已触发", data=_backup_record_to_dict(record))


@router.post("/backup/{record_id}/restore", response_model=ApiResponse)
async def restore_backup(
    record_id: str,
    req: BackupRestoreRequest,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """从备份记录恢复数据（PostgreSQL / MinIO），可选重建 Milvus/ES 向量与 Neo4j 图谱

    targets: ["postgres"] / ["minio"] / ["postgres","minio"]
    rebuild: ["embeddings"]（Milvus/ES 向量重建）/ ["graph"]（Neo4j 图谱全量重建）
    """
    try:
        rid = uuid.UUID(record_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 record_id")
    rec = (await db.execute(select(BackupRecord).where(BackupRecord.id == rid))).scalar_one_or_none()
    if not rec:
        raise HTTPException(status_code=404, detail="备份记录不存在")
    if rec.status != "success":
        raise HTTPException(status_code=400, detail="仅成功的备份记录可恢复")

    targets = [t for t in (req.targets or ["postgres"]) if t in ("postgres", "minio")]
    if not targets:
        raise HTTPException(status_code=400, detail="targets 必须包含 postgres 或 minio")
    rebuild = [r for r in (req.rebuild or []) if r in ("embeddings", "graph")]

    # 校验备份文件存在
    from pathlib import Path
    backup_dir = Path("/app/backups")
    if "postgres" in targets and (not rec.file_name or not (backup_dir / rec.file_name).exists()):
        raise HTTPException(status_code=400, detail="数据库备份文件不存在，无法恢复")
    if "minio" in targets and (not rec.minio_file_name or not (backup_dir / rec.minio_file_name).exists()):
        raise HTTPException(status_code=400, detail="MinIO 备份文件不存在，无法恢复")

    from app.workers.backup_task import restore_backup_task
    result = restore_backup_task.delay(str(rec.id), targets=targets, rebuild=rebuild)

    db.add(AuditLog(
        user_id=uuid.UUID(current_user["user_id"]),
        action="backup_restore",
        resource_type="backup",
        detail={"record_id": str(rec.id), "targets": targets, "rebuild": rebuild, "task_id": result.id},
        ip_address=current_user.get("ip_address"),
    ))
    await db.commit()

    return ApiResponse(
        message="恢复任务已派发，恢复完成后建议刷新页面查看结果",
        data={"task_id": result.id, "record_id": str(rec.id), "targets": targets, "rebuild": rebuild},
    )


@router.get("/backup/{record_id}/download")
async def download_backup(
    record_id: str,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """下载备份文件（支持 DB 记录与 legacy 历史文件）

    权限：ops:view 即可下载（与查看备份列表同级）
    """
    from pathlib import Path
    backup_dir = Path("/app/backups")

    # legacy 记录 id 形如 legacy_{filename}
    if record_id.startswith("legacy_"):
        filename = record_id[len("legacy_"):]
        file_path = backup_dir / filename
    else:
        try:
            rid = uuid.UUID(record_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="无效的 record_id")
        rec = (await db.execute(select(BackupRecord).where(BackupRecord.id == rid))).scalar_one_or_none()
        if not rec:
            raise HTTPException(status_code=404, detail="备份记录不存在")
        if not rec.file_name:
            raise HTTPException(status_code=400, detail="该备份未保存本地文件（可能仅存于 MinIO），暂不支持下载")
        file_path = backup_dir / rec.file_name

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="备份文件不存在或已被清理")

    db.add(AuditLog(
        user_id=uuid.UUID(current_user["user_id"]),
        action="backup_download",
        resource_type="backup",
        detail={"record_id": record_id, "file_name": file_path.name},
        ip_address=current_user.get("ip_address"),
    ))
    await db.commit()

    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        media_type="application/octet-stream",
    )


@router.get("/backup/config", response_model=ApiResponse)
async def get_backup_config(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取定时备份配置（租户覆盖 + 全局默认回退）"""
    config = await _get_backup_config(db, current_user)
    return ApiResponse(data=config)


@router.put("/backup/config", response_model=ApiResponse)
async def update_backup_config(
    payload: BackupConfigRequest,
    tenant_id: uuid.UUID | None = Query(None, description="super_admin 指定写入租户（省略=自身租户/全局）"),
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """保存定时备份配置（仅 admin/super_admin；写入当前租户，super_admin 可指定租户/全局）"""
    _require_config_admin(current_user)
    uid = uuid.UUID(current_user["user_id"])
    scope_tid = _config_target_tenant(current_user, tenant_id)
    row = (
        await db.execute(
            select(OpsConfig).where(_config_upsert_where("backup", "schedule", scope_tid))
        )
    ).scalars().first()
    value = payload.model_dump()
    if not row:
        row = OpsConfig(category="backup", key="schedule", value=value, updated_by=uid, tenant_id=scope_tid)
        db.add(row)
    else:
        prev = dict(row.value or {})
        prev.update(value)
        prev.pop("last_run_key", None)  # 修改配置后重置已运行标记
        row.value = prev
        row.updated_by = uid
    await db.commit()

    db.add(AuditLog(
        user_id=uid,
        action="backup_config_update",
        resource_type="backup",
        detail={"config": value},
        ip_address=current_user.get("ip_address"),
    ))
    await db.commit()
    return ApiResponse(message="备份配置已保存", data=value)


@router.get("/backup/tables", response_model=ApiResponse)
async def list_backup_tables(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取可备份的数据表列表（用于选择备份范围）"""
    try:
        result = await db.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        ))
        tables = [row[0] for row in result.all()]
    except Exception:
        tables = []
    return ApiResponse(data={"tables": tables})



# ========== P2-37: 事件管理 ==========

@router.get("/incidents", response_model=ApiResponse)
async def list_incidents(
    status: str | None = Query(None, description="按状态筛选"),
    severity: str | None = Query(None, description="按严重程度筛选"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取事件列表"""
    conditions = []
    if status:
        conditions.append(Incident.status == status)
    if severity:
        conditions.append(Incident.severity == severity)

    count_q = select(func.count()).select_from(Incident).where(*conditions)
    total = (await db.execute(count_q)).scalar() or 0

    query = (
        select(Incident)
        .where(*conditions)
        .order_by(Incident.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    incidents = result.scalars().all()

    user_ids = set()
    for inc in incidents:
        if inc.reported_by:
            user_ids.add(inc.reported_by)
        if inc.assigned_to:
            user_ids.add(inc.assigned_to)
    user_map = {}
    if user_ids:
        users_result = await db.execute(select(User).where(User.id.in_(list(user_ids))))
        user_map = {u.id: u for u in users_result.scalars().all()}

    items = []
    for inc in incidents:
        item = IncidentResponse.model_validate(inc).model_dump(mode="json")
        if inc.reported_by and inc.reported_by in user_map:
            item["reported_by_name"] = user_map[inc.reported_by].display_name or user_map[inc.reported_by].username
        if inc.assigned_to and inc.assigned_to in user_map:
            item["assigned_to_name"] = user_map[inc.assigned_to].display_name or user_map[inc.assigned_to].username
        items.append(item)

    return ApiResponse(data={"items": items, "total": total, "page": page, "page_size": page_size})


@router.post("/incidents", response_model=ApiResponse)
async def create_incident(
    data: IncidentCreateRequest,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """创建事件"""
    incident = Incident(
        title=data.title,
        description=data.description,
        severity=data.severity,
        source=data.source or "manual",
        affected_services=data.affected_services,
        reported_by=uuid.UUID(current_user["user_id"]),
        assigned_to=data.assigned_to,
        timeline=[{
            "time": datetime.now(UTC).isoformat(),
            "action": "事件创建",
            "operator": current_user.get("display_name") or current_user.get("username", ""),
        }],
    )
    db.add(incident)
    await db.commit()
    await db.refresh(incident)
    return ApiResponse(data=IncidentResponse.model_validate(incident).model_dump(mode="json"), message="事件创建成功")


@router.get("/incidents/stats", response_model=ApiResponse)
async def get_incident_stats(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取事件统计"""
    # 按状态统计
    status_q = await db.execute(
        select(Incident.status, func.count()).group_by(Incident.status)
    )
    status_stats = {row[0]: row[1] for row in status_q.all()}

    # 按严重程度统计
    severity_q = await db.execute(
        select(Incident.severity, func.count()).group_by(Incident.severity)
    )
    severity_stats = {row[0]: row[1] for row in severity_q.all()}

    # 近30天事件趋势（数据库列为 TIMESTAMP WITHOUT TIME ZONE，使用 naive datetime 避免时区冲突）
    thirty_days_ago = datetime.utcnow() - timedelta(days=30)
    trend_q = await db.execute(
        select(func.date(Incident.created_at), func.count())
        .where(Incident.created_at >= thirty_days_ago)
        .group_by(func.date(Incident.created_at))
        .order_by(func.date(Incident.created_at))
    )
    trend = [{"date": str(row[0]), "count": row[1]} for row in trend_q.all()]

    return ApiResponse(data={
        "by_status": status_stats,
        "by_severity": severity_stats,
        "trend": trend,
        "total": sum(status_stats.values()),
    })


@router.get("/incidents/{incident_id}", response_model=ApiResponse)
async def get_incident(
    incident_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取事件详情"""
    incident = await db.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="事件不存在")
    return ApiResponse(data=IncidentResponse.model_validate(incident).model_dump(mode="json"))


@router.put("/incidents/{incident_id}", response_model=ApiResponse)
async def update_incident(
    incident_id: uuid.UUID,
    data: IncidentUpdateRequest,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """更新事件"""
    incident = await db.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="事件不存在")

    changed = False
    if data.title is not None:
        incident.title = data.title
        changed = True
    if data.description is not None:
        incident.description = data.description
        changed = True
    if data.severity is not None:
        incident.severity = data.severity
        changed = True
    if data.status is not None:
        old_status = incident.status
        incident.status = data.status
        changed = True
        if data.status == "resolved" and old_status != "resolved":
            incident.resolved_at = datetime.utcnow()
    if data.affected_services is not None:
        incident.affected_services = data.affected_services
        changed = True
    if data.assigned_to is not None:
        incident.assigned_to = data.assigned_to
        changed = True
    if data.root_cause is not None:
        incident.root_cause = data.root_cause
        changed = True
    if data.resolution is not None:
        incident.resolution = data.resolution
        changed = True
    if data.postmortem is not None:
        incident.postmortem = data.postmortem
        changed = True

    if changed:
        timeline = list(incident.timeline) if incident.timeline else []
        timeline.append({
            "time": datetime.now(UTC).isoformat(),
            "action": f"事件更新 (状态: {incident.status})",
            "operator": current_user.get("display_name") or current_user.get("username", ""),
        })
        incident.timeline = timeline

    await db.commit()
    await db.refresh(incident)
    return ApiResponse(data=IncidentResponse.model_validate(incident).model_dump(mode="json"), message="事件更新成功")


@router.post("/incidents/{incident_id}/timeline", response_model=ApiResponse)
async def add_incident_timeline(
    incident_id: uuid.UUID,
    data: IncidentAddTimelineRequest,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """添加事件处理时间线条目"""
    incident = await db.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="事件不存在")

    timeline = list(incident.timeline) if incident.timeline else []
    timeline.append({
        "time": datetime.now(UTC).isoformat(),
        "action": data.action,
        "operator": current_user.get("display_name") or current_user.get("username", ""),
    })
    incident.timeline = timeline
    await db.commit()
    await db.refresh(incident)
    return ApiResponse(data=IncidentResponse.model_validate(incident).model_dump(mode="json"), message="时间线已添加")


@router.delete("/incidents/{incident_id}", response_model=ApiResponse)
async def delete_incident(
    incident_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """删除事件"""
    incident = await db.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="事件不存在")
    await db.delete(incident)
    await db.commit()
    return ApiResponse(message="事件已删除")


# ========== P2-38: 自定义监控面板 ==========

@router.get("/monitor-panels", response_model=ApiResponse)
async def list_monitor_panels(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取自定义监控面板列表"""
    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(MonitorPanel)
        .where(MonitorPanel.owner_id == user_id)
        .order_by(MonitorPanel.updated_at.desc())
    )
    panels = result.scalars().all()
    items = [MonitorPanelResponse.model_validate(p).model_dump(mode="json") for p in panels]
    return ApiResponse(data={"items": items, "total": len(items)})


@router.post("/monitor-panels", response_model=ApiResponse)
async def create_monitor_panel(
    data: MonitorPanelCreateRequest,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """创建自定义监控面板"""
    if data.is_default:
        # 清除其他默认面板
        user_id = uuid.UUID(current_user["user_id"])
        existing = await db.execute(
            select(MonitorPanel).where(
                MonitorPanel.owner_id == user_id,
                MonitorPanel.is_default == True,
            )
        )
        for p in existing.scalars().all():
            p.is_default = False

    panel = MonitorPanel(
        name=data.name,
        owner_id=uuid.UUID(current_user["user_id"]),
        layout=data.layout,
        widgets=data.widgets,
        is_default=data.is_default,
    )
    db.add(panel)
    await db.commit()
    await db.refresh(panel)
    return ApiResponse(data=MonitorPanelResponse.model_validate(panel).model_dump(mode="json"), message="面板创建成功")


@router.put("/monitor-panels/{panel_id}", response_model=ApiResponse)
async def update_monitor_panel(
    panel_id: uuid.UUID,
    data: MonitorPanelUpdateRequest,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """更新自定义监控面板"""
    panel = await db.get(MonitorPanel, panel_id)
    if not panel:
        raise HTTPException(status_code=404, detail="面板不存在")
    if panel.owner_id != uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权修改他人面板")

    if data.name is not None:
        panel.name = data.name
    if data.layout is not None:
        panel.layout = data.layout
    if data.widgets is not None:
        panel.widgets = data.widgets
    if data.is_default is not None and data.is_default:
        user_id = uuid.UUID(current_user["user_id"])
        existing = await db.execute(
            select(MonitorPanel).where(
                MonitorPanel.owner_id == user_id,
                MonitorPanel.is_default == True,
                MonitorPanel.id != panel_id,
            )
        )
        for p in existing.scalars().all():
            p.is_default = False
        panel.is_default = True

    await db.commit()
    await db.refresh(panel)
    return ApiResponse(data=MonitorPanelResponse.model_validate(panel).model_dump(mode="json"), message="面板更新成功")


@router.delete("/monitor-panels/{panel_id}", response_model=ApiResponse)
async def delete_monitor_panel(
    panel_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["ops:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """删除自定义监控面板"""
    panel = await db.get(MonitorPanel, panel_id)
    if not panel:
        raise HTTPException(status_code=404, detail="面板不存在")
    if panel.owner_id != uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权删除他人面板")
    await db.delete(panel)
    await db.commit()
    return ApiResponse(message="面板已删除")
