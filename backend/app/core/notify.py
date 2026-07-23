"""告警通知工具

封装 Alertmanager v2 API 推送，复用现有 email_configs 路由 + severity 分流。
无需新建 SMTP 工具，所有邮件/IM 推送由 Alertmanager 配置侧处理。
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

from app.core.config import settings
from app.core.logging import logger


async def push_alert_to_alertmanager(
    alertname: str,
    severity: str,
    summary: str,
    description: str = "",
    labels: Optional[dict] = None,
    annotations: Optional[dict] = None,
    expires_in_seconds: int = 3600,
) -> bool:
    """POST Alertmanager v2 API /api/v2/alerts 推送告警

    Alertmanager 接到后按 severity 路由到 email-critical/email-warning/email-default，
    复用现有 SMTP 配置，无需新建邮件发送工具。

    Args:
        alertname: 告警名（如 AuditFailureRateSpike）
        severity: critical | warning | info
        summary: 简短摘要（邮件标题）
        description: 详细描述（邮件正文）
        labels: 额外 labels（如 rule_id, user_id）
        annotations: 额外 annotations
        expires_in_seconds: 告警有效期（秒），过期后 Alertmanager 自动标记 resolved

    Returns:
        True 推送成功，False 推送失败（已吞异常仅日志）
    """
    url = f"{settings.ALERTMANAGER_URL}/api/v2/alerts"
    starts_at = datetime.now(timezone.utc)
    ends_at = starts_at + timedelta(seconds=expires_in_seconds)

    payload = [
        {
            "labels": {
                "alertname": alertname,
                "severity": severity,
                "source": "audit-engine",
                **(labels or {}),
            },
            "annotations": {
                "summary": summary,
                "description": description,
                **(annotations or {}),
            },
            "startsAt": starts_at.isoformat(),
            "endsAt": ends_at.isoformat(),
        }
    ]

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                logger.info(
                    f"[notify] 告警推送成功 alertname={alertname} severity={severity}"
                )
                return True
            logger.warning(
                f"[notify] 告警推送失败 status={resp.status_code} body={resp.text[:200]}"
            )
            return False
    except Exception as e:
        logger.warning(f"[notify] 告警推送异常 alertname={alertname}: {e}")
        return False


async def push_audit_alert(
    rule_name: str,
    severity: str,
    title: str,
    description: str,
    context: Optional[dict] = None,
) -> bool:
    """审计异常告警专用推送包装

    将 audit 类告警统一打上 alertname=AuditAnomaly + rule_name label，
    便于 Alertmanager 路由与前端筛选。
    """
    labels = {"rule_name": rule_name}
    annotations = {}
    if context:
        # 将 context 关键字段塞入 annotations，便于邮件正文展示
        for k in ("user_id", "ip_address", "count", "window"):
            if k in context:
                annotations[k] = str(context[k])

    return await push_alert_to_alertmanager(
        alertname="AuditAnomaly",
        severity=severity,
        summary=title,
        description=description,
        labels=labels,
        annotations=annotations,
    )


async def push_report_notification(
    period_type: str,
    period_start: str,
    period_end: str,
    summary: dict,
    download_url: str = "",
) -> bool:
    """合规报表生成完成通知

    通过 Alertmanager info 级告警附带报表摘要 + 下载链接。
    """
    title = f"审计合规报表已生成（{period_type}）"
    description_lines = [
        f"周期: {period_start} ~ {period_end}",
        f"操作总数: {summary.get('total', 0)}",
        f"失败操作: {summary.get('failed', 0)}",
        f"活跃用户: {summary.get('active_users', 0)}",
        f"异常事件: {summary.get('anomaly_count', 0)}",
    ]
    if download_url:
        description_lines.append(f"下载链接: {download_url}")
    description = "\n".join(description_lines)

    return await push_alert_to_alertmanager(
        alertname="AuditReportReady",
        severity="info",
        summary=title,
        description=description,
        labels={"period_type": period_type},
        expires_in_seconds=86400,  # 报表通知 24 小时后自动 resolved
    )
