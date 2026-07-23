"""
运维管控平台 API：监控 / CI-CD / 测试 / 配置 / 审计日志
"""
import csv
import io
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Any
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Header
from fastapi.responses import StreamingResponse, FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_, and_, text, Integer
import httpx

from app.core.config import settings
from app.core.database import get_db
from app.core.security import PermissionChecker
from app.models.analytics import AuditLog
from app.models.audit import AuditRule, AuditAlert, AuditReport
from app.models.ops import DeployHistory, TestRun, OpsConfig, TestCase
from app.models.user import User
from app.schemas import ApiResponse

router = APIRouter()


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


async def _alertmanager_alerts() -> tuple[list, Optional[str]]:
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
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """关键指标概览：聚合 Prometheus 多个 PromQL 查询"""
    try:
        # 服务健康：up 指标
        up_result = await _prometheus_query("up")
        services_up = sum(1 for r in up_result if r.get("value", [0, "0"])[1] == "1")
        services_total = len(up_result)

        # TTFT P95（秒）→ 毫秒
        ttft_result = await _prometheus_query(
            'histogram_quantile(0.95, sum by (le) (rate(rag_ttft_seconds_bucket[5m])))'
        )
        ttft_p95_ms = 0
        if ttft_result:
            try:
                ttft_p95_ms = float(ttft_result[0]["value"][1]) * 1000
            except (KeyError, IndexError, ValueError):
                pass

        # 缓存命中率
        hits_result = await _prometheus_query("sum(rate(chat_cache_hits_total[5m]))")
        reqs_result = await _prometheus_query("sum(rate(chat_cache_requests_total[5m]))")
        hits = float(hits_result[0]["value"][1]) if hits_result else 0
        reqs = float(reqs_result[0]["value"][1]) if reqs_result else 0
        cache_hit_rate = (hits / reqs) if reqs > 0 else 0.0

        # Celery 队列积压
        celery_result = await _prometheus_query("sum(celery_queue_length)")
        celery_backlog = int(float(celery_result[0]["value"][1])) if celery_result else 0

        # DB 活跃连接数
        db_result = await _prometheus_query("db_active_connections")
        db_connections = int(float(db_result[0]["value"][1])) if db_result else 0

        # 待审批电子流
        approval_result = await _prometheus_query("sum(approval_pending_count)")
        approval_pending = int(float(approval_result[0]["value"][1])) if approval_result else 0

        # 活跃告警
        alerts, alerts_err = await _alertmanager_alerts()
        active_alerts = len(alerts)
        critical_alerts = sum(1 for a in alerts if a.get("labels", {}).get("severity") == "critical")

        return ApiResponse(data={
            "services": {"up": services_up, "total": services_total},
            "ttft_p95_ms": round(ttft_p95_ms, 2),
            "cache_hit_rate": round(cache_hit_rate, 4),
            "celery_backlog": celery_backlog,
            "db_connections": db_connections,
            "approval_pending": approval_pending,
            "active_alerts": active_alerts,
            "critical_alerts": critical_alerts,
            "alerts_error": alerts_err,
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
        now_dt = datetime.now(timezone.utc)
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
                    iso_ts = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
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
    authorization: Optional[str] = Header(None),
    token: Optional[str] = Query(None, description="短期文件访问 token（浏览器 a 标签下载时使用）"),
):
    """下载服务实例运行日志（纯文本流）

    鉴权双模式：Authorization Bearer header 优先，否则 ?token= 短期文件访问 token
    返回 Content-Disposition: attachment，浏览器直接下载 .log 文件
    """
    # 鉴权：复用与 download_item_file 一致的双模式逻辑（header / 短期 token）
    from app.core.security import get_current_user, verify_file_access_token
    from app.models.user import User
    from app.core.database import async_session_factory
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
    from app.core.docker_client import get_container_logs, get_container_by_name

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

    system_prompt = (
        "你是一位资深的 DevOps 工程师和系统排障专家。"
        "请基于提供的服务容器日志，分析可能存在的问题，并给出处理建议。\n"
        "输出请使用 Markdown 格式，包含以下章节：\n"
        "## 问题摘要\n（简明扼要描述日志中暴露的核心问题，2-3 句话）\n\n"
        "## 关键错误日志\n（引用 1-3 条最关键的错误/警告日志原文，用 ``` 包裹）\n\n"
        "## 可能原因\n（分点列出可能的原因，每点 1 句话）\n\n"
        "## 处理建议\n（分点列出可执行的处理步骤，按优先级排序）\n\n"
        "## 预防措施\n（可选，1-2 条预防同类问题的建议）"
    )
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
    from app.core.config import settings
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
            base_url = settings.LLM_BASE_URL or "http://localhost:11434/v1"
            api_key = settings.LLM_API_KEY or "ollama"
            model = settings.LLM_MODEL or "qwen2.5:1.5b-instruct-q4_K_M"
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


@router.post("/monitoring/test-alert", response_model=ApiResponse)
async def test_alert(
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
):
    """触发测试告警（真正推送一条 alert 到 Alertmanager，验证告警链路）

    Alertmanager v2 API：POST /api/v2/alerts，body 为告警数组。
    推送后约 1-2 秒可在 /monitoring/alerts 列表看到该告警。
    告警自动过期（ttl 60s），不会长期占用列表。
    """
    from app.core.logging import logger
    from datetime import datetime, timezone, timedelta
    try:
        # 构造 Alertmanager v2 告警载荷
        now = datetime.now(timezone.utc)
        starts_at = now.isoformat().replace("+00:00", "Z")
        ends_at = (now + timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
        payload = [{
            "labels": {
                "alertname": "TestAlert",
                "severity": "warning",
                "source": "ops-console",
                "triggered_by": str(current_user.get("sub", "unknown")),
            },
            "annotations": {
                "summary": "运维控制台触发的测试告警",
                "description": f"用于验证告警链路（Alertmanager → 后端 → 前端）是否正常。由用户 {current_user.get('username', 'unknown')} 触发。",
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


# ==================== 3.1.2 CI/CD 流水线接口 ====================


async def _github_api(path: str, method: str = "GET", json_body: Optional[dict] = None) -> Any:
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


@router.get("/pipeline/runs", response_model=ApiResponse)
async def pipeline_runs(
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
):
    """GitHub Actions workflow runs 列表"""
    try:
        data = await _github_api(f"/actions/runs", json_body={"page": page, "per_page": per_page})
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
                "status": r.get("status", ""),
                "conclusion": r.get("conclusion"),
                "html_url": r.get("html_url", ""),
                "created_at": r.get("created_at", ""),
                "updated_at": r.get("updated_at", ""),
                "run_started_at": r.get("run_started_at", ""),
            })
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
            "started_at": d.started_at.isoformat() if d.started_at else None,
            "finished_at": d.finished_at.isoformat() if d.finished_at else None,
        } for d in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


# ==================== 3.1.3 自动化测试接口 ====================


@router.get("/tests/runs", response_model=ApiResponse)
async def test_runs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    scope: Optional[str] = None,
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """测试运行历史列表"""
    q = select(TestRun)
    count_q = select(func.count()).select_from(TestRun)
    if scope:
        q = q.where(TestRun.scope == scope)
        count_q = count_q.where(TestRun.scope == scope)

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
            "triggered_by": str(r.triggered_by),
            "status": r.status,
            "total": r.total,
            "passed": r.passed,
            "failed": r.failed,
            "skipped": r.skipped,
            "duration_ms": r.duration_ms,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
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
    r = (await db.execute(select(TestRun).where(TestRun.id == rid))).scalar_one_or_none()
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
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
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
    r = (await db.execute(select(TestRun).where(TestRun.id == rid))).scalar_one_or_none()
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
    """获取测试配置"""
    rows = (
        await db.execute(
            select(OpsConfig).where(OpsConfig.category == "tests")
        )
    ).scalars().all()
    config = {r.key: r.value for r in rows}
    # 默认值
    config.setdefault("scope", ["backend", "frontend"])
    config.setdefault("concurrency", 1)
    config.setdefault("timeout", 600)
    return ApiResponse(data=config)


@router.put("/tests/config", response_model=ApiResponse)
async def update_test_config(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新测试配置"""
    uid = uuid.UUID(current_user["user_id"])
    for key, value in payload.items():
        existing = (
            await db.execute(
                select(OpsConfig).where(
                    and_(OpsConfig.category == "tests", OpsConfig.key == key)
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="tests", key=key, value=value, updated_by=uid))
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
        "created_at": tc.created_at.isoformat() if tc.created_at else None,
        "updated_at": tc.updated_at.isoformat() if tc.updated_at else None,
    }


@router.get("/test-cases", response_model=ApiResponse)
async def list_test_cases(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    type: Optional[str] = Query(None, description="按类型筛选：functional/integration/performance/security/smoke"),
    module: Optional[str] = Query(None, description="按模块筛选"),
    priority: Optional[str] = Query(None, description="按优先级筛选：P0/P1/P2/P3"),
    status: Optional[str] = Query(None, description="按状态筛选：active/disabled"),
    keyword: Optional[str] = Query(None, description="关键词搜索（匹配 name/description）"),
    tag: Optional[str] = Query(None, description="按标签筛选"),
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
    tc = (await db.execute(select(TestCase).where(TestCase.id == cid))).scalar_one_or_none()
    if not tc:
        raise HTTPException(status_code=404, detail="测试用例不存在")
    return ApiResponse(data=_serialize_test_case(tc))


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

    # 检查 name+module 唯一
    existing = (
        await db.execute(select(TestCase).where(and_(TestCase.name == name, TestCase.module == module)))
    ).scalar_one_or_none()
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
        status=payload.get("status", "active"),
        created_by=uuid.UUID(current_user["user_id"]),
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
    tc = (await db.execute(select(TestCase).where(TestCase.id == cid))).scalar_one_or_none()
    if not tc:
        raise HTTPException(status_code=404, detail="测试用例不存在")

    # 校验与更新可变字段
    if "name" in payload:
        new_name = (payload["name"] or "").strip()
        if not new_name:
            raise HTTPException(status_code=400, detail="name 不能为空")
        # 唯一性校验（排除自身）
        dup = (
            await db.execute(
                select(TestCase).where(
                    and_(
                        TestCase.name == new_name,
                        TestCase.module == payload.get("module", tc.module),
                        TestCase.id != cid,
                    )
                )
            )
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
    tc = (await db.execute(select(TestCase).where(TestCase.id == cid))).scalar_one_or_none()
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
    for cid_str in case_ids:
        try:
            cid = uuid.UUID(cid_str)
        except ValueError:
            continue
        tc = (await db.execute(select(TestCase).where(TestCase.id == cid))).scalar_one_or_none()
        if tc:
            await db.delete(tc)
            deleted += 1
    await db.commit()
    return ApiResponse(data={"deleted": deleted}, message=f"已删除 {deleted} 条")


@router.get("/test-cases/export", response_model=ApiResponse)
async def export_test_cases(
    type: Optional[str] = Query(None),
    module: Optional[str] = Query(None),
    priority: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    keyword: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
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

    # JSON 导出（默认）
    return ApiResponse(data={"items": items, "total": len(items), "exported_at": datetime.now(timezone.utc).isoformat()})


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

            existing = (
                await db.execute(
                    select(TestCase).where(and_(TestCase.name == name, TestCase.module == module))
                )
            ).scalar_one_or_none()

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
                    existing.status = c.get("status", "active")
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
                    status=c.get("status", "active"),
                    created_by=uid,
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

    body: {"case_ids": ["uuid1", "uuid2", ...]}

    执行策略：
    - 仅 auto=true 且 script_path 不为空的用例才会真正执行（调用 pytest）
    - auto=false 的用例标记为 skipped（无脚本可执行）
    - 创建一个 TestRun 记录（scope=test_cases），异步执行后回写结果

    返回 test_run_id，前端可轮询 /ops/tests/runs/{run_id} 获取执行状态
    """
    case_ids = payload.get("case_ids") or []
    if not case_ids or not isinstance(case_ids, list):
        raise HTTPException(status_code=400, detail="case_ids 必须为非空数组")

    # 查询选中的用例
    cids = []
    for cid_str in case_ids:
        try:
            cids.append(uuid.UUID(cid_str))
        except ValueError:
            continue
    if not cids:
        raise HTTPException(status_code=400, detail="case_ids 中无有效 UUID")

    rows = (
        await db.execute(select(TestCase).where(TestCase.id.in_(cids)))
    ).scalars().all()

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
        triggered_by=uuid.UUID(current_user["user_id"]),
        status="pending",
        skipped=len(skipped_cases),
        total=len(scripts),
        report_json={"scripts": scripts, "skipped_cases": skipped_cases, "case_ids": [str(c) for c in cids]},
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


# ==================== 3.1.4 配置中心接口 ====================


@router.get("/config/monitoring", response_model=ApiResponse)
async def get_monitoring_config(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取监控配置"""
    rows = (
        await db.execute(
            select(OpsConfig).where(OpsConfig.category == "monitoring")
        )
    ).scalars().all()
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
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新监控配置"""
    uid = uuid.UUID(current_user["user_id"])
    for key, value in payload.items():
        existing = (
            await db.execute(
                select(OpsConfig).where(
                    and_(OpsConfig.category == "monitoring", OpsConfig.key == key)
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="monitoring", key=key, value=value, updated_by=uid))
    await db.commit()
    return ApiResponse(message="监控配置已更新")


@router.get("/config/pipeline", response_model=ApiResponse)
async def get_pipeline_config(
    current_user: dict = Depends(PermissionChecker(["ops:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取流水线配置"""
    rows = (
        await db.execute(
            select(OpsConfig).where(OpsConfig.category == "pipeline")
        )
    ).scalars().all()
    config = {r.key: r.value for r in rows}
    config.setdefault("docker_registry", settings.DOCKER_REGISTRY)
    config.setdefault("deploy_ssh_host", settings.DEPLOY_SSH_HOST)
    config.setdefault("deploy_ssh_user", settings.DEPLOY_SSH_USER)
    config.setdefault("env_vars", {})
    return ApiResponse(data=config)


@router.put("/config/pipeline", response_model=ApiResponse)
async def update_pipeline_config(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新流水线配置"""
    uid = uuid.UUID(current_user["user_id"])
    for key, value in payload.items():
        existing = (
            await db.execute(
                select(OpsConfig).where(
                    and_(OpsConfig.category == "pipeline", OpsConfig.key == key)
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing.value = value
            existing.updated_by = uid
        else:
            db.add(OpsConfig(category="pipeline", key=key, value=value, updated_by=uid))
    await db.commit()
    return ApiResponse(message="流水线配置已更新")


# ==================== 3.1.5 审计日志接口 ====================


def _parse_iso_datetime(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        # 支持 ISO 8601 带时区或不带时区
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        # audit_logs.created_at 列为 WITHOUT TIME ZONE，统一转换为 naive UTC
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


@router.get("/audit/logs", response_model=ApiResponse)
async def audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    user_id: Optional[str] = None,
    action: Optional[str] = None,
    resource_type: Optional[str] = None,
    ip_address: Optional[str] = None,
    keyword: Optional[str] = None,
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
            "created_at": log.created_at.isoformat() if log.created_at else None,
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
        "created_at": log.created_at.isoformat() if log.created_at else None,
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
    now = datetime.now(timezone.utc).replace(tzinfo=None)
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
            "last_op": r.last_op.isoformat() if r.last_op else None,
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
        {"day": r.day.isoformat() if r.day else "", "count": r.cnt}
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
    today_start = datetime.now(timezone.utc).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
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
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    user_id: Optional[str] = None,
    action: Optional[str] = None,
    resource_type: Optional[str] = None,
    ip_address: Optional[str] = None,
    keyword: Optional[str] = None,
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
            "created_at": log.created_at.isoformat() if log.created_at else None,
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
            log.created_at.isoformat() if log.created_at else "",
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
                        "created_at": log.created_at.isoformat() if log.created_at else None,
                    }
                    yield f"event: history\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"event: error\ndata: {json.dumps({'msg': f'加载历史失败: {e}'})}\n\n"

        # 2. 发送 hello 事件确认连接
        yield f"event: hello\ndata: {json.dumps({'connected': True, 'ts': datetime.now(timezone.utc).isoformat()})}\n\n"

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

        yield f"event: hello\ndata: {json.dumps({'connected': True, 'ts': datetime.now(timezone.utc).isoformat()})}\n\n"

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
        "last_triggered_at": r.last_triggered_at.isoformat() if r.last_triggered_at else None,
        "created_by": str(r.created_by) if r.created_by else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


# ---------- 异常告警查询 ----------


@router.get("/audit/alerts", response_model=ApiResponse)
async def list_audit_alerts(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = None,
    rule_id: Optional[str] = None,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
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
    alert.acknowledged_at = datetime.now(timezone.utc)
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
        "acknowledged_at": a.acknowledged_at.isoformat() if a.acknowledged_at else None,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


# ---------- 操作回放 ----------


@router.get("/audit/replay/user/{user_id}", response_model=ApiResponse)
async def replay_by_user(
    user_id: str,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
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


@router.get("/audit/replay/sessions", response_model=ApiResponse)
async def replay_sessions(
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """会话列表（按 IP + UA 聚合，30 分钟窗口）

    简化实现：按 IP + UA 分组，统计起止时间 + 操作数。
    真正的会话切分需要窗口函数，此处提供基础聚合。
    """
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
            "first_op": r.first_op.isoformat() if r.first_op else None,
            "last_op": r.last_op.isoformat() if r.last_op else None,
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
    user_agent: Optional[str] = Query(None, description="User-Agent"),
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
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
        "created_at": log.created_at.isoformat() if log.created_at else None,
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
    }


# ---------- 合规报表 ----------


@router.get("/audit/reports", response_model=ApiResponse)
async def list_audit_reports(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    period_type: Optional[str] = None,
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


@router.get("/audit/reports/{report_id}/download")
async def download_audit_report(
    report_id: str,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """下载报表归档文件（文件不存在时从 summary 重建）"""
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
        return FileResponse(
            report.file_path,
            media_type="application/json",
            filename=filename,
        )

    # 文件不存在但有 summary：从 summary 重建文件
    if report.summary:
        import json
        import tempfile
        content = json.dumps({
            "report_id": str(report.id),
            "period_type": report.period_type,
            "period_start": report.period_start.isoformat() if report.period_start else None,
            "period_end": report.period_end.isoformat() if report.period_end else None,
            "summary": report.summary,
            "generated_at": report.generated_at.isoformat() if report.generated_at else None,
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

        return FileResponse(
            temp_path,
            media_type="application/json",
            filename=filename,
        )

    raise HTTPException(status_code=404, detail="报表文件不存在且无摘要数据可重建")


@router.post("/audit/reports/generate", response_model=ApiResponse)
async def generate_audit_report(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),
    db: AsyncSession = Depends(get_db),
):
    """手动触发报表生成（同步执行 + 容错派发 Celery）

    payload: {period_type: daily|weekly|monthly, period_start?, period_end?}
    """
    period_type = payload.get("period_type")
    if period_type not in ("daily", "weekly", "monthly"):
        raise HTTPException(status_code=400, detail="period_type 必须为 daily|weekly|monthly")

    # 默认时间范围
    now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
    period_end = _parse_iso_datetime(payload.get("period_end")) if payload.get("period_end") else None
    period_start = _parse_iso_datetime(payload.get("period_start")) if payload.get("period_start") else None

    if not period_end or not period_start:
        if period_type == "daily":
            period_end = now_naive.replace(hour=0, minute=0, second=0, microsecond=0)
            period_start = period_end - timedelta(days=1)
        elif period_type == "weekly":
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
                        "period_start": period_start.isoformat(),
                        "period_end": period_end.isoformat(),
                        "summary": summary,
                        "generated_at": report.generated_at.isoformat() if report.generated_at else None,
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
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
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
        "period_start": r.period_start.isoformat() if r.period_start else None,
        "period_end": r.period_end.isoformat() if r.period_end else None,
        "summary": r.summary,
        "generated_at": r.generated_at.isoformat() if r.generated_at else None,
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
    })


@router.put("/audit/retention", response_model=ApiResponse)
async def update_retention(
    payload: dict,
    current_user: dict = Depends(PermissionChecker(["ops:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新保留策略配置"""
    uid = uuid.UUID(current_user["user_id"])
    allowed_keys = {
        "retention_days", "realtime_push_enabled", "anomaly_check_enabled",
        "off_hours_start", "off_hours_end", "report_email_recipients",
        "risk_score_weights",
    }
    for key, value in payload.items():
        if key not in allowed_keys:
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


# ==================== 3.1.6 对话链路追踪接口 ====================


@router.get("/traces", response_model=ApiResponse)
async def list_chat_traces(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session_id: Optional[str] = None,
    message_id: Optional[str] = None,
    trace_id: Optional[str] = None,
    status: Optional[str] = Query(None, description="按节点状态筛选：success/failed/skipped"),
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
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
    from collections import defaultdict, OrderedDict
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
            "first_created_at": first_created.isoformat() if first_created else None,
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

    result = await db.execute(
        select(ChatTrace).where(ChatTrace.trace_id == tid).order_by(ChatTrace.node_order.asc())
    )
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
                "created_at": n.created_at.isoformat() if n.created_at else None,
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

    result = await db.execute(
        select(ChatTrace).where(ChatTrace.trace_id == tid).order_by(ChatTrace.node_order.asc())
    )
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
    from app.models.chat import ChatTrace
    from app.core.logging import logger

    try:
        tid = uuid.UUID(trace_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 trace_id")

    # 查目标节点
    target_result = await db.execute(
        select(ChatTrace).where(
            and_(ChatTrace.trace_id == tid, ChatTrace.node_name == node_name)
        )
    )
    target_node = target_result.scalar_one_or_none()
    if not target_node:
        raise HTTPException(status_code=404, detail=f"追踪记录中未找到节点: {node_name}")

    # 查所有节点（供 prompt 上下文）
    all_nodes_result = await db.execute(
        select(ChatTrace).where(ChatTrace.trace_id == tid).order_by(ChatTrace.node_order.asc())
    )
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

    system_prompt = (
        "你是一位资深的 RAG 系统排障专家。"
        "请基于提供的对话链路追踪节点信息，分析该节点失败的可能原因，并给出处理建议。\n"
        "输出请使用 Markdown 格式，包含以下章节：\n"
        "## 节点信息\n（节点名称、状态、耗时等）\n\n"
        "## 错误详情\n（引用错误信息原文）\n\n"
        "## 可能原因\n（分点列出可能的原因，每点 1 句话）\n\n"
        "## 处理建议\n（分点列出可执行的处理步骤，按优先级排序）\n\n"
        "## 上下游影响\n（分析上下游节点的状态，判断故障范围）\n\n"
        "## 预防措施\n（1-2 条预防同类问题的建议）"
    )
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
            base_url = settings.LLM_BASE_URL or "http://localhost:11434/v1"
            api_key = settings.LLM_API_KEY or "ollama"
            model = settings.LLM_MODEL or "qwen2.5:1.5b-instruct-q4_K_M"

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
