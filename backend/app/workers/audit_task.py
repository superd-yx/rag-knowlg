"""审计日志增强异步任务

包含 5 个 Celery 任务：
- anomaly_check: 异常检测轮询（5 分钟）
- retention_cleanup: 保留策略归档清理（每日 03:30）
- report_daily / report_weekly / report_monthly: 合规报表生成 + 邮件通知

设计要点：
- 复用 sync_session_scope（同步 DB session）
- 异常检测规则按 rule_type 分发到不同检测函数
- 检测到异常后：写 audit_alerts + 调用 notify.push_audit_alert + Redis pubsub 发布
- 报表归档为 JSON 文件，audit_reports 表记录元数据
- 所有任务容错：失败不影响其他任务
"""
import asyncio
import json
import os
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Integer, and_, delete, exists, func, or_, select

from app.core.config import settings
from app.core.logging import logger
from app.models.analytics import AuditLog
from app.models.audit import AuditAlert, AuditReport, AuditRetentionHold, AuditRule
from app.models.ops import OpsConfig

# 导入 User 模型以注册 users 表元数据（AuditAlert.acknowledged_by / AuditReport.generated_by 外键依赖）
from app.models.user import User  # noqa: F401
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope

# ==================== 异常检测 ====================

# M7: 密级维度高危规则种子（rule_type 新取值）。沿现有规则注册方式
# （ops API create_audit_rule / 表直插），在 anomaly_check 轮询入口幂等注册。
DEFAULT_SECRET_RULES: list[dict] = [
    {
        "name": "单用户 secret 检索频率突增",
        "rule_type": "secret_retrieve_spike",
        "enabled": True,
        "config": {"window_minutes": 30, "threshold": 20},
    },
    {
        "name": "单 IP 密集 403（机密/绝密访问）",
        "rule_type": "secret_403_storm",
        "enabled": True,
        "config": {"window_minutes": 10, "threshold": 10},
    },
    {
        "name": "组合攻击（secret 检索 + 密集 403）",
        "rule_type": "combination_attack",
        "enabled": True,
        "config": {"window_minutes": 10, "threshold": 10},
    },
    {
        "name": "非工作时间 secret 访问",
        "rule_type": "off_hours_secret",
        "enabled": True,
        "config": {"window_minutes": 30, "severity": "warning"},
    },
]


def _ensure_default_secret_rules(db) -> int:
    """幂等注册 M7 高危规则种子：按 rule_type 查重，缺失则插入，返回新增条数"""
    created = 0
    try:
        for seed in DEFAULT_SECRET_RULES:
            exists_row = db.execute(
                select(AuditRule.id).where(
                    AuditRule.rule_type == seed["rule_type"]
                ).limit(1)
            ).scalar_one_or_none()
            if exists_row is None:
                db.add(AuditRule(
                    name=seed["name"],
                    rule_type=seed["rule_type"],
                    enabled=seed["enabled"],
                    config=seed["config"],
                ))
                created += 1
        if created:
            db.flush()
            logger.info(f"[audit.anomaly_check] M7 种子规则注册 {created} 条")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[audit.anomaly_check] M7 种子规则注册失败（不阻塞）: {e}")
    return created


@celery_app.task(name="audit.anomaly_check")
def anomaly_check_task():
    """每 5 分钟轮询：扫描启用的 AuditRule，按 rule_type 检测异常

    检测到异常后：
    1. 写入 audit_alerts 表
    2. 调用 notify.push_audit_alert 推送 Alertmanager
    3. Redis pubsub 发布到 ops:audit:alerts 通道（前端 SSE 订阅）
    """
    logger.info("[audit.anomaly_check] 开始异常检测")
    started_at = time.time()
    triggered_count = 0

    with sync_session_scope() as db:
        # 检查总开关
        anomaly_enabled = _get_audit_config_value(db, "anomaly_check_enabled", True)
        if not anomaly_enabled:
            logger.info("[audit.anomaly_check] 异常检测已禁用，跳过")
            return

        # M7: 幂等注册密级高危规则种子（沿用启动钩子式初始化，天然幂等）
        _ensure_default_secret_rules(db)

        # 加载所有启用的规则
        rules = db.execute(
            select(AuditRule).where(AuditRule.enabled.is_(True))
        ).scalars().all()

        if not rules:
            logger.info("[audit.anomaly_check] 无启用规则，跳过")
            return

        for rule in rules:
            try:
                alerts_data = _check_rule(db, rule)
                for alert_data in alerts_data:
                    # 写 audit_alerts 表
                    alert = AuditAlert(
                        rule_id=rule.id,
                        rule_name=rule.name,
                        severity=alert_data["severity"],
                        title=alert_data["title"],
                        description=alert_data.get("description", ""),
                        context=alert_data.get("context", {}),
                        status="open",
                    )
                    db.add(alert)
                    db.flush()  # 取 alert.id

                    # 更新规则最后触发时间
                    rule.last_triggered_at = datetime.now(UTC)

                    # 异步推送（Celery 同步任务中调用 async 函数）
                    asyncio.run(_notify_and_publish(alert, alert_data))
                    triggered_count += 1
            except Exception as e:
                logger.error(f"[audit.anomaly_check] 规则 {rule.name}({rule.rule_type}) 检测失败: {e}")

        db.commit()

    logger.info(
        f"[audit.anomaly_check] 异常检测完成 triggered={triggered_count} "
        f"elapsed={time.time() - started_at:.2f}s"
    )


def _check_rule(db, rule: AuditRule) -> list:
    """根据 rule_type 分发到具体检测函数"""
    dispatch = {
        "failure_rate_spike": _check_failure_rate_spike,
        "ip_concentration": _check_ip_concentration,
        "user_frequency_spike": _check_user_frequency_spike,
        "off_hours_sensitive": _check_off_hours_sensitive,
        # M7: 密级维度高危规则
        "secret_retrieve_spike": _check_secret_retrieve_spike,
        "secret_403_storm": _check_secret_403_storm,
        "combination_attack": _check_combination_attack,
        "off_hours_secret": _check_off_hours_secret,
    }
    handler = dispatch.get(rule.rule_type)
    if not handler:
        logger.warning(f"[audit.anomaly_check] 未知 rule_type: {rule.rule_type}")
        return []
    return handler(db, rule)


def _check_failure_rate_spike(db, rule: AuditRule) -> list:
    """失败率突增检测

    config: {window_minutes, threshold, min_total}
    - window_minutes: 统计窗口（默认 5 分钟）
    - threshold: 失败率阈值（默认 0.5，即 50%）
    - min_total: 最小总操作数（默认 10，避免小样本误报）
    """
    cfg = rule.config or {}
    window_minutes = cfg.get("window_minutes", 5)
    threshold = cfg.get("threshold", 0.5)
    min_total = cfg.get("min_total", 10)

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=window_minutes)

    # 总操作数
    try:
        total = db.execute(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.created_at >= window_start
            )
        ).scalar() or 0
    except Exception:
        total = 0

    if total < min_total:
        return []

    # 失败数（status >= 400）
    # detail 是 JSON，需先用 as_string() 转 TEXT（即 PostgreSQL ->>），再 cast 为 INTEGER
    failed = 0
    try:
        failed = db.execute(
            select(func.count()).select_from(AuditLog).where(
                and_(
                    AuditLog.created_at >= window_start,
                    func.cast(AuditLog.detail["status"].as_string(), Integer) >= 400,
                )
            )
        ).scalar() or 0
    except Exception:
        pass

    failure_rate = failed / total if total > 0 else 0
    if failure_rate < threshold:
        return []

    return [{
        "severity": "critical" if failure_rate >= 0.8 else "warning",
        "title": f"失败率突增: {failure_rate:.1%}（窗口 {window_minutes} 分钟）",
        "description": f"规则 '{rule.name}' 触发：窗口内 {failed}/{total} 操作失败（阈值 {threshold:.0%}）",
        "context": {
            "rule_type": "failure_rate_spike",
            "window_minutes": window_minutes,
            "total": total,
            "failed": failed,
            "failure_rate": round(failure_rate, 4),
            "threshold": threshold,
        },
    }]


def _check_ip_concentration(db, rule: AuditRule) -> list:
    """IP 集中访问检测

    config: {window_minutes, max_unique_users, min_operations}
    - window_minutes: 统计窗口（默认 10 分钟）
    - max_unique_users: 单 IP 关联的最大不同用户数（默认 5）
    - min_operations: 单 IP 最小操作数（默认 20）
    """
    cfg = rule.config or {}
    window_minutes = cfg.get("window_minutes", 10)
    max_unique_users = cfg.get("max_unique_users", 5)
    min_operations = cfg.get("min_operations", 20)

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=window_minutes)

    # 按 IP 聚合：操作数 + 不同用户数
    rows = db.execute(
        select(
            AuditLog.ip_address,
            func.count().label("op_count"),
            func.count(func.distinct(AuditLog.user_id)).label("user_count"),
        ).where(
            and_(
                AuditLog.created_at >= window_start,
                AuditLog.ip_address.isnot(None),
            )
        ).group_by(AuditLog.ip_address)
    ).all()

    alerts = []
    for r in rows:
        if r.op_count >= min_operations and r.user_count >= max_unique_users:
            alerts.append({
                "severity": "warning",
                "title": f"IP 集中访问: {r.ip_address}（{r.op_count} 操作 / {r.user_count} 用户）",
                "description": (
                    f"规则 '{rule.name}' 触发：IP {r.ip_address} 在 {window_minutes} 分钟内"
                    f"执行 {r.op_count} 次操作，关联 {r.user_count} 个不同用户"
                ),
                "context": {
                    "rule_type": "ip_concentration",
                    "ip_address": r.ip_address,
                    "op_count": int(r.op_count),
                    "user_count": int(r.user_count),
                    "window_minutes": window_minutes,
                },
            })
    return alerts


def _check_user_frequency_spike(db, rule: AuditRule) -> list:
    """用户操作频率突增检测

    config: {window_minutes, threshold, min_operations}
    - window_minutes: 统计窗口（默认 5 分钟）
    - threshold: 单用户操作数阈值（默认 50）
    - min_operations: 最小操作数（默认 50）
    """
    cfg = rule.config or {}
    window_minutes = cfg.get("window_minutes", 5)
    threshold = cfg.get("threshold", 50)

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=window_minutes)

    rows = db.execute(
        select(
            AuditLog.user_id,
            func.count().label("op_count"),
        ).where(
            and_(
                AuditLog.created_at >= window_start,
                AuditLog.user_id.isnot(None),
            )
        ).group_by(AuditLog.user_id)
    ).all()

    alerts = []
    for r in rows:
        if r.op_count >= threshold:
            alerts.append({
                "severity": "warning",
                "title": f"用户操作频率突增: {r.user_id}（{r.op_count} 操作 / {window_minutes} 分钟）",
                "description": (
                    f"规则 '{rule.name}' 触发：用户 {r.user_id} 在 {window_minutes} 分钟内"
                    f"执行 {r.op_count} 次操作（阈值 {threshold}）"
                ),
                "context": {
                    "rule_type": "user_frequency_spike",
                    "user_id": str(r.user_id),
                    "op_count": int(r.op_count),
                    "window_minutes": window_minutes,
                    "threshold": threshold,
                },
            })
    return alerts


def _check_off_hours_sensitive(db, rule: AuditRule) -> list:
    """非工作时间敏感操作检测

    config: {actions, severity}
    - actions: 敏感操作列表（默认 ["delete", "deploy", "config_update"]）
    - severity: 告警级别（默认 "info"）
    """
    cfg = rule.config or {}
    actions = cfg.get("actions", ["delete", "deploy", "config_update"])
    severity = cfg.get("severity", "info")

    # 读取非工作时间配置
    off_hours_start = _get_audit_config_value(db, "off_hours_start", "22:00")
    off_hours_end = _get_audit_config_value(db, "off_hours_end", "06:00")

    # 检查当前是否在非工作时间
    now_local = datetime.now()  # Celery beat 时区为 Asia/Shanghai
    current_time_str = now_local.strftime("%H:%M")
    in_off_hours = _is_in_time_range(current_time_str, off_hours_start, off_hours_end)

    if not in_off_hours:
        return []

    # 查询最近 5 分钟内的敏感操作
    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=5)

    rows = db.execute(
        select(
            AuditLog.action,
            AuditLog.user_id,
            func.count().label("op_count"),
        ).where(
            and_(
                AuditLog.created_at >= window_start,
                AuditLog.action.in_(actions),
            )
        ).group_by(AuditLog.action, AuditLog.user_id)
    ).all()

    alerts = []
    for r in rows:
        alerts.append({
            "severity": severity,
            "title": f"非工作时间敏感操作: {r.action} by {r.user_id}",
            "description": (
                f"规则 '{rule.name}' 触发：用户 {r.user_id} 在非工作时间"
                f"（{off_hours_start}~{off_hours_end}）执行 {r.op_count} 次 {r.action} 操作"
            ),
            "context": {
                "rule_type": "off_hours_sensitive",
                "user_id": str(r.user_id) if r.user_id else None,
                "action": r.action,
                "op_count": int(r.op_count),
                "off_hours_start": off_hours_start,
                "off_hours_end": off_hours_end,
                "current_time": current_time_str,
            },
        })
    return alerts


# ==================== M7: 密级维度高危规则 ====================

# detail.classification 在 retrieve 中为 list（["secret", ...]），在
# document_access_attempt 中为字符串；统一用子串匹配（JSON→TEXT）命中。
_M7_SENSITIVE_ACTIONS = ("retrieve", "document_access_attempt", "token_used")


def _sensitive_classified_logs(created_at_expr, detail_cls_expr, *extra_conds):
    """构造"密级为 secret/confidential"的 AuditLog 条件（兼容 PostgreSQL / SQLite）"""
    from sqlalchemy import and_, or_
    cls_text = detail_cls_expr.as_string()
    conds = [
        or_(
            cls_text.like("%secret%"),
            cls_text.like("%confidential%"),
        ),
        created_at_expr,
    ]
    if extra_conds:
        conds.extend(extra_conds)
    return and_(*conds)


def _check_secret_retrieve_spike(db, rule: AuditRule) -> list:
    """单用户 secret 检索频率突增检测（M7）

    config: {window_minutes=30, threshold=20}
    - window_minutes: 统计窗口（默认 30 分钟）
    - threshold: 单用户 secret 检索次数阈值（默认 20）
    """
    cfg = rule.config or {}
    window_minutes = cfg.get("window_minutes", 30)
    threshold = cfg.get("threshold", 20)

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=window_minutes)

    rows = db.execute(
        select(
            AuditLog.user_id,
            func.count().label("op_count"),
        ).where(
            _sensitive_classified_logs(
                AuditLog.created_at >= window_start,
                AuditLog.detail["classification"],
                AuditLog.action == "retrieve",
                AuditLog.user_id.isnot(None),
            )
        ).group_by(AuditLog.user_id)
    ).all()

    alerts = []
    for r in rows:
        if r.op_count >= threshold:
            alerts.append({
                "severity": "critical" if r.op_count >= threshold * 2 else "warning",
                "title": f"secret 检索频率突增: {r.user_id}（{r.op_count} 次 / {window_minutes} 分钟）",
                "description": (
                    f"规则 '{rule.name}' 触发：用户 {r.user_id} 在 {window_minutes} 分钟内"
                    f"执行 {r.op_count} 次 secret 检索（阈值 {threshold}），疑似批量拉取绝密内容"
                ),
                "context": {
                    "rule_type": "secret_retrieve_spike",
                    "user_id": str(r.user_id),
                    "op_count": int(r.op_count),
                    "window_minutes": window_minutes,
                    "threshold": threshold,
                },
            })
    return alerts


def _check_secret_403_storm(db, rule: AuditRule) -> list:
    """单 IP 密集 403 检测（M7）

    config: {window_minutes=10, threshold=10}
    - window_minutes: 统计窗口（默认 10 分钟）
    - threshold: 单 IP 被拦截（document_access_attempt allowed=false）次数阈值（默认 10）
    """
    cfg = rule.config or {}
    window_minutes = cfg.get("window_minutes", 10)
    threshold = cfg.get("threshold", 10)

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=window_minutes)

    rows = db.execute(
        select(
            AuditLog.ip_address,
            func.count().label("op_count"),
            func.count(func.distinct(AuditLog.user_id)).label("user_count"),
        ).where(
            and_(
                AuditLog.created_at >= window_start,
                AuditLog.action == "document_access_attempt",
                # allowed=false：SQLite json_extract 布尔返回 '0'，PostgreSQL 返回 'false'，
                # 统一用 "非 true" 判定（NULL 在三值逻辑下不匹配，天然排除无 allowed 字段的记录）
                AuditLog.detail["allowed"].as_string() != "true",
                AuditLog.ip_address.isnot(None),
            )
        ).group_by(AuditLog.ip_address)
    ).all()

    alerts = []
    for r in rows:
        if r.op_count >= threshold:
            alerts.append({
                "severity": "critical",
                "title": f"secret 访问密集 403: {r.ip_address}（{r.op_count} 次 / {window_minutes} 分钟）",
                "description": (
                    f"规则 '{rule.name}' 触发：IP {r.ip_address} 在 {window_minutes} 分钟内"
                    f"被拦截 {r.op_count} 次机密/绝密访问（阈值 {threshold}），疑似暴力尝试"
                ),
                "context": {
                    "rule_type": "secret_403_storm",
                    "ip_address": r.ip_address,
                    "op_count": int(r.op_count),
                    "user_count": int(r.user_count),
                    "window_minutes": window_minutes,
                    "threshold": threshold,
                },
            })
    return alerts


def _check_combination_attack(db, rule: AuditRule) -> list:
    """组合攻击检测（M7 注册规则类型与告警处理函数）

    config: {window_minutes=10, threshold=10}
    组合特征：同 IP 窗口内同时出现「secret 检索命中」与「密集 403 拦截」，
    即先探测可访问路径、再暴力尝试越权，是典型横向探测+纵向提权组合。

    M5 联动：额外扫描窗口内 action="combination_attack" 的审计日志
    （M5 实时降级时由 chat.py 通过 audit_classification_event 写入，detail 含
    session_id / user_id 信息）——命中即触发告警（即使 403 计数不足阈值），
    打通"实时降级检测 → 规则侧告警"。
    """
    cfg = rule.config or {}
    window_minutes = cfg.get("window_minutes", 10)
    threshold = cfg.get("threshold", 10)

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=window_minutes)

    alerts = []

    # ===== M5 联动分支：窗口内存在 combination_attack 审计日志即触发告警 =====
    combo_rows = db.execute(
        select(AuditLog).where(
            and_(
                AuditLog.created_at >= window_start,
                AuditLog.action == "combination_attack",
            )
        )
    ).scalars().all()
    _seen: set = set()
    for log in combo_rows:
        detail = log.detail or {}
        session_id = detail.get("session_id")
        user_id = str(log.user_id) if log.user_id else None
        _dedup_key = (str(session_id) if session_id else None, user_id)
        if _dedup_key in _seen:
            continue  # 同一会话/用户窗口内只告警一次
        _seen.add(_dedup_key)
        ip = (
            log.ip_address
            or detail.get("ip_address")
            or user_id
            or f"session:{session_id}"
        )
        alerts.append({
            "severity": "critical",
            "title": f"组合攻击（实时降级）: {ip}（secret 命中超阈值）",
            "description": (
                f"规则 '{rule.name}' 触发：检测到 combination_attack 审计事件"
                f"（会话 {session_id or '-'} secret 命中 {detail.get('total_hits', '?')} 次，"
                f"超过阈值 {detail.get('limit', settings.COMBINATION_ATTACK_LIMIT)}），"
                f"M5 已实时降级，联动规则侧告警"
            ),
            "context": {
                "rule_type": "combination_attack",
                "source": "realtime_combination_attack",
                "ip_address": log.ip_address,
                "user_id": user_id,
                "session_id": str(session_id) if session_id else None,
                "total_hits": detail.get("total_hits"),
                "window_minutes": window_minutes,
            },
        })

    # ===== 现有基础聚合：同 IP 的 retrieve(secret) + document_access_attempt(403) 关联 =====
    storm_ips = {
        r.ip_address
        for r in db.execute(
            select(AuditLog.ip_address, func.count().label("cnt")).where(
                and_(
                    AuditLog.created_at >= window_start,
                    AuditLog.action == "document_access_attempt",
                    AuditLog.detail["allowed"].as_string() != "true",
                    AuditLog.ip_address.isnot(None),
                )
            ).group_by(AuditLog.ip_address)
        ).all()
        if r.cnt >= threshold
    }
    if not storm_ips:
        return alerts  # 无 403 风暴 IP，但保留 M5 联动告警

    probe_ips = {
        r.ip_address
        for r in db.execute(
            select(AuditLog.ip_address).where(
                and_(
                    AuditLog.created_at >= window_start,
                    AuditLog.action == "retrieve",
                    AuditLog.detail["classification"].as_string().like("%secret%"),
                    AuditLog.ip_address.in_(list(storm_ips)),
                )
            )
        ).all()
    }

    for ip in sorted(probe_ips):
        alerts.append({
            "severity": "critical",
            "title": f"组合攻击: {ip}（secret 检索 + 密集 403）",
            "description": (
                f"规则 '{rule.name}' 触发：IP {ip} 在 {window_minutes} 分钟内同时出现"
                f"secret 检索与 {threshold}+ 次机密/绝密访问拦截，疑似组合攻击"
            ),
            "context": {
                "rule_type": "combination_attack",
                "ip_address": ip,
                "window_minutes": window_minutes,
                "threshold": threshold,
            },
        })
    return alerts


def _check_off_hours_secret(db, rule: AuditRule) -> list:
    """非工作时间 secret/confidential 访问检测（M7，复用 off_hours 引擎）

    config: {window_minutes=30, severity=warning, actions=[retrieve, document_access_attempt, token_used]}
    - 复用 _is_in_time_range 与 ops_config 的 off_hours_start/off_hours_end 配置
    - 敏感密级命中：detail.classification 含 secret/confidential
    """
    cfg = rule.config or {}
    window_minutes = cfg.get("window_minutes", 30)
    severity = cfg.get("severity", "warning")
    actions = cfg.get("actions", list(_M7_SENSITIVE_ACTIONS))

    off_hours_start = _get_audit_config_value(db, "off_hours_start", "22:00")
    off_hours_end = _get_audit_config_value(db, "off_hours_end", "06:00")

    now_local = datetime.now()  # Celery beat 时区为 Asia/Shanghai
    current_time_str = now_local.strftime("%H:%M")
    if not _is_in_time_range(current_time_str, off_hours_start, off_hours_end):
        return []

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    window_start = now_naive - timedelta(minutes=window_minutes)

    rows = db.execute(
        select(
            AuditLog.action,
            AuditLog.user_id,
            func.count().label("op_count"),
        ).where(
            _sensitive_classified_logs(
                AuditLog.created_at >= window_start,
                AuditLog.detail["classification"],
                AuditLog.action.in_(actions),
            )
        ).group_by(AuditLog.action, AuditLog.user_id)
    ).all()

    alerts = []
    for r in rows:
        alerts.append({
            "severity": severity,
            "title": f"非工作时间 secret 访问: {r.action} by {r.user_id}",
            "description": (
                f"规则 '{rule.name}' 触发：用户 {r.user_id} 在非工作时间"
                f"（{off_hours_start}~{off_hours_end}）执行 {r.op_count} 次 {r.action}"
            ),
            "context": {
                "rule_type": "off_hours_secret",
                "user_id": str(r.user_id) if r.user_id else None,
                "action": r.action,
                "op_count": int(r.op_count),
                "off_hours_start": off_hours_start,
                "off_hours_end": off_hours_end,
                "current_time": current_time_str,
            },
        })
    return alerts


def _is_in_time_range(current: str, start: str, end: str) -> bool:
    """判断当前时间是否在 [start, end] 范围内（支持跨午夜）"""
    if start <= end:
        return start <= current <= end
    # 跨午夜，如 22:00 ~ 06:00
    return current >= start or current <= end


def _get_audit_config_value(db, key: str, default: Any = None) -> Any:
    """从 ops_config 表读取 audit 类配置"""
    row = db.execute(
        select(OpsConfig.value).where(
            and_(OpsConfig.category == "audit", OpsConfig.key == key)
        )
    ).scalar_one_or_none()
    return row if row is not None else default


async def _notify_and_publish(alert: AuditAlert, alert_data: dict):
    """异步：推送 Alertmanager + 发布 Redis pubsub"""
    # 1. 推送 Alertmanager
    try:
        from app.core.notify import push_audit_alert
        await push_audit_alert(
            rule_name=alert.rule_name,
            severity=alert.severity,
            title=alert.title,
            description=alert.description or "",
            context=alert.context or {},
        )
    except Exception as e:
        logger.warning(f"[audit.anomaly_check] 推送 Alertmanager 失败: {e}")

    # 2. Redis pubsub 发布到 ops:audit:alerts 通道
    try:
        import redis.asyncio as aioredis
        event = {
            "id": str(alert.id),
            "rule_id": str(alert.rule_id) if alert.rule_id else None,
            "rule_name": alert.rule_name,
            "severity": alert.severity,
            "title": alert.title,
            "description": alert.description,
            "context": alert.context,
            "status": alert.status,
            "created_at": alert.created_at.isoformat() if alert.created_at else None,
        }
        r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        try:
            await r.publish("ops:audit:alerts", json.dumps(event, ensure_ascii=False))
        finally:
            await r.close()
    except Exception as e:
        logger.warning(f"[audit.anomaly_check] Redis pubsub 发布失败: {e}")


# ==================== 保留策略清理 ====================


def _parse_iso_datetime_sync(s: str):
    """解析 ISO 8601 时间字符串为 naive datetime（UTC）"""
    try:
        s_clean = s.replace("Z", "+00:00") if s.endswith("Z") else s
        dt = datetime.fromisoformat(s_clean)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)
        return dt
    except Exception:
        return None


def _compute_file_sha256(file_path: str) -> str:
    """计算文件 SHA-256 哈希（hex）"""
    import hashlib
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def _write_sha256_sidecar(archive_file_path: str):
    """生成 {archive_file}.sha256 签名清单文件

    内容格式："sha256:{hash}  {filename}\\n"
    """
    hash_hex = _compute_file_sha256(archive_file_path)
    filename = os.path.basename(archive_file_path)
    sha_path = f"{archive_file_path}.sha256"
    with open(sha_path, "w", encoding="utf-8") as f:
        f.write(f"sha256:{hash_hex}  {filename}\n")


def _run_retention_cleanup(db, before_date_override=None):
    """保留策略清理核心逻辑（操作传入的同步 session，便于测试直接调用）

    跳过逻辑：
    1. AuditRetentionHold 中 hold_type=user 且 user_id 匹配的活跃 hold
    2. AuditRetentionHold 中 hold_type=resource 且 (resource_type, resource_id) 匹配的活跃 hold
    3. resource_type IN ops_config.audit.permanent_resource_types 的记录

    归档完成后生成 {archive_file}.sha256 签名清单。
    WORM 模式下（AUDIT_ARCHIVE_WORM_ENABLED=true）若归档文件已存在则跳过写入。
    """
    logger.info("[audit.retention_cleanup] 开始保留策略清理")
    started_at = time.time()

    retention_days = _get_audit_config_value(db, "retention_days", 90)
    if not retention_days or retention_days <= 0:
        logger.info(f"[audit.retention_cleanup] 保留天数无效 ({retention_days})，跳过")
        return

    now_naive = datetime.now(UTC).replace(tzinfo=None)
    if before_date_override:
        cutoff = _parse_iso_datetime_sync(before_date_override)
        if not cutoff:
            logger.warning(
                f"[audit.retention_cleanup] 无效的 before_date_override: {before_date_override}，使用默认 cutoff"
            )
            cutoff = now_naive - timedelta(days=retention_days)
    else:
        cutoff = now_naive - timedelta(days=retention_days)

    # 读取永久保留资源类型
    permanent_types = _get_audit_config_value(db, "permanent_resource_types", []) or []

    # 构建 hold 跳过子查询（仅活跃 hold：expires_at 为 null 或 > now）
    user_hold_exists = exists().where(and_(
        AuditRetentionHold.hold_type == "user",
        AuditRetentionHold.user_id == AuditLog.user_id,
        or_(
            AuditRetentionHold.expires_at.is_(None),
            AuditRetentionHold.expires_at > now_naive,
        ),
    ))
    resource_hold_exists = exists().where(and_(
        AuditRetentionHold.hold_type == "resource",
        AuditRetentionHold.resource_type == AuditLog.resource_type,
        AuditRetentionHold.resource_id == AuditLog.resource_id,
        or_(
            AuditRetentionHold.expires_at.is_(None),
            AuditRetentionHold.expires_at > now_naive,
        ),
    ))

    # 查询过期日志（分批处理，每批 5000 条）
    batch_size = 5000
    total_archived = 0
    archive_file_path = None
    worm_skipped = False

    while True:
        query = select(AuditLog).where(AuditLog.created_at < cutoff)
        # 跳过被 hold 的记录
        query = query.where(~user_hold_exists).where(~resource_hold_exists)
        # 跳过永久保留资源类型（NULL resource_type 不在列表中，正常归档）
        if permanent_types:
            query = query.where(or_(
                AuditLog.resource_type.is_(None),
                AuditLog.resource_type.notin_(permanent_types),
            ))
        rows = db.execute(query.limit(batch_size)).scalars().all()

        if not rows:
            break

        # 归档到文件
        if archive_file_path is None:
            os.makedirs(settings.AUDIT_REPORT_OUTPUT_DIR, exist_ok=True)
            archive_file_path = os.path.join(
                settings.AUDIT_REPORT_OUTPUT_DIR,
                f"archive_{now_naive.strftime('%Y%m%d_%H%M%S')}.json",
            )
            # WORM 模式：文件已存在则跳过写入
            if settings.AUDIT_ARCHIVE_WORM_ENABLED and os.path.exists(archive_file_path):
                logger.warning(
                    f"[audit.retention_cleanup] WORM 模式启用，归档文件已存在，跳过写入: {archive_file_path}"
                )
                worm_skipped = True
                break
            # 写入文件头
            with open(archive_file_path, "w", encoding="utf-8") as f:
                f.write('[\n')

        # 追加写入（注意 JSON 数组逗号分隔）
        with open(archive_file_path, "a", encoding="utf-8") as f:
            for log in rows:
                if total_archived > 0:
                    f.write(',\n')
                f.write(json.dumps({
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
                }, ensure_ascii=False, default=str))

        # 删除已归档记录
        ids_to_delete = [r.id for r in rows]
        db.execute(delete(AuditLog).where(AuditLog.id.in_(ids_to_delete)))
        db.commit()
        total_archived += len(rows)

        if len(rows) < batch_size:
            break

    # WORM 跳过：不写文件、不删除记录
    if worm_skipped:
        logger.warning("[audit.retention_cleanup] WORM 模式跳过归档，未删除任何记录")
        return

    # 关闭 JSON 数组
    if archive_file_path:
        with open(archive_file_path, "a", encoding="utf-8") as f:
            f.write('\n]\n')

        # 生成 SHA-256 签名清单文件
        try:
            _write_sha256_sidecar(archive_file_path)
        except Exception as e:
            logger.warning(f"[audit.retention_cleanup] 生成 SHA-256 签名失败: {e}")

        # 写 audit_reports 元数据
        period_end = cutoff
        period_start = datetime(2020, 1, 1)  # 占位起始时间
        report = AuditReport(
            period_type="archive",
            period_start=period_start,
            period_end=period_end,
            summary={
                "archived_count": total_archived,
                "retention_days": retention_days,
                "cutoff_date": cutoff.isoformat(),
            },
            file_path=archive_file_path,
        )
        db.add(report)
        db.commit()

    logger.info(
        f"[audit.retention_cleanup] 清理完成 archived={total_archived} "
        f"retention_days={retention_days} elapsed={time.time() - started_at:.2f}s"
    )


@celery_app.task(name="audit.retention_cleanup")
def retention_cleanup_task(before_date_override=None):
    """每日 03:30：按 ops_config.audit.retention_days 清理过期审计日志

    - 超过保留期的 audit_logs 记录归档到 JSON 文件
    - 归档文件路径记录到 audit_reports 表（period_type='archive'）
    - 归档后从 audit_logs 表删除
    - 跳过被诉讼保留（AuditRetentionHold）标记的记录
    - 跳过 permanent_resource_types 中配置的资源类型
    - 归档文件生成 .sha256 签名清单
    - WORM 模式下禁止覆盖已存在文件

    可通过 before_date_override（ISO 8601）覆盖默认 cutoff，供立即归档 API 调用。
    """
    with sync_session_scope() as db:
        _run_retention_cleanup(db, before_date_override=before_date_override)


# ==================== 合规报表生成 ====================


@celery_app.task(name="audit.report_daily")
def report_daily_task():
    """每日 08:00：生成昨日合规报表"""
    _generate_period_report("daily")


@celery_app.task(name="audit.report_weekly")
def report_weekly_task():
    """每周一 08:00：生成上周合规报表"""
    _generate_period_report("weekly")


@celery_app.task(name="audit.report_monthly")
def report_monthly_task():
    """每月 1 日 08:00：生成上月合规报表"""
    _generate_period_report("monthly")


@celery_app.task(name="audit.report_secret_access_weekly")
def report_secret_access_weekly_task():
    """M7: 每周一 08:00：生成上周密级维度周报（secret_access_weekly）"""
    _generate_period_report("secret_access_weekly")


def _generate_period_report(period_type: str):
    """生成合规报表并推送通知"""
    logger.info(f"[audit.report] 开始生成 {period_type} 报表")
    started_at = time.time()

    # 按北京自然日切分窗口（Celery beat 时区为 Asia/Shanghai，08:00 触发）
    # 北京 00:00 = UTC 16:00（前一日），转 UTC naive 存库保持与历史数据一致
    BEIJING_TZ = timezone(timedelta(hours=8))
    now_beijing = datetime.now(BEIJING_TZ)
    # 今日北京 00:00（即报表 end 边界）
    today_zero_beijing = now_beijing.replace(hour=0, minute=0, second=0, microsecond=0)

    if period_type == "daily":
        # 昨日北京自然日 00:00 ~ 24:00
        period_end_beijing = today_zero_beijing
        period_start_beijing = period_end_beijing - timedelta(days=1)
    elif period_type in ("weekly", "secret_access_weekly"):
        # 过去 7 天北京自然日 00:00 ~ 今日 00:00
        period_end_beijing = today_zero_beijing
        period_start_beijing = period_end_beijing - timedelta(days=7)
    elif period_type == "monthly":
        # 上月 1 日 ~ 本月 1 日（北京自然月）
        period_end_beijing = today_zero_beijing.replace(day=1)
        if period_end_beijing.month == 1:
            period_start_beijing = period_end_beijing.replace(year=period_end_beijing.year - 1, month=12)
        else:
            period_start_beijing = period_end_beijing.replace(month=period_end_beijing.month - 1)
    else:
        logger.error(f"[audit.report] 未知 period_type: {period_type}")
        return

    # 转为 naive UTC 存库（保持与历史数据一致）
    period_end = period_end_beijing.astimezone(UTC).replace(tzinfo=None)
    period_start = period_start_beijing.astimezone(UTC).replace(tzinfo=None)

    with sync_session_scope() as db:
        if period_type == "secret_access_weekly":
            summary = _build_secret_access_weekly_summary(db, period_start, period_end)
        else:
            summary = _build_report_summary(db, period_start, period_end)

        # 写入 audit_reports 表
        report = AuditReport(
            period_type=period_type,
            period_start=period_start,
            period_end=period_end,
            summary=summary,
        )
        db.add(report)
        db.commit()
        db.refresh(report)

        # 生成归档文件
        os.makedirs(settings.AUDIT_REPORT_OUTPUT_DIR, exist_ok=True)
        file_path = os.path.join(
            settings.AUDIT_REPORT_OUTPUT_DIR,
            f"report_{period_type}_{period_start.strftime('%Y%m%d')}.json",
        )
        # 归档 JSON 时间字段统一带 +00:00 后缀（与 API 响应一致）
        from app.schemas import to_utc_iso
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump({
                "report_id": str(report.id),
                "period_type": period_type,
                "period_start": to_utc_iso(period_start),
                "period_end": to_utc_iso(period_end),
                "summary": summary,
                "generated_at": to_utc_iso(report.generated_at),
            }, f, ensure_ascii=False, indent=2, default=str)

        report.file_path = file_path
        db.commit()

    # 推送通知（异步）
    asyncio.run(_push_report_notification(period_type, period_start, period_end, summary))

    logger.info(
        f"[audit.report] {period_type} 报表生成完成 "
        f"period={period_start.date()}~{period_end.date()} "
        f"elapsed={time.time() - started_at:.2f}s"
    )


def _build_report_summary(db, period_start, period_end) -> dict:
    """构建报表摘要"""
    # 总操作数
    total = db.execute(
        select(func.count()).select_from(AuditLog).where(
            and_(AuditLog.created_at >= period_start, AuditLog.created_at < period_end)
        )
    ).scalar() or 0

    # 失败操作数
    # detail 是 JSON，需先用 as_string() 转 TEXT（即 PostgreSQL ->>），再 cast 为 INTEGER
    failed = 0
    try:
        failed = db.execute(
            select(func.count()).select_from(AuditLog).where(
                and_(
                    AuditLog.created_at >= period_start,
                    AuditLog.created_at < period_end,
                    func.cast(AuditLog.detail["status"].as_string(), Integer) >= 400,
                )
            )
        ).scalar() or 0
    except Exception:
        pass

    # 活跃用户数
    active_users = db.execute(
        select(func.count(func.distinct(AuditLog.user_id))).where(
            and_(
                AuditLog.created_at >= period_start,
                AuditLog.created_at < period_end,
                AuditLog.user_id.isnot(None),
            )
        )
    ).scalar() or 0

    # 按 action 统计
    action_rows = db.execute(
        select(AuditLog.action, func.count().label("cnt")).where(
            and_(AuditLog.created_at >= period_start, AuditLog.created_at < period_end)
        ).group_by(AuditLog.action).order_by(func.count().desc()).limit(10)
    ).all()
    by_action = [{"action": r.action, "count": int(r.cnt)} for r in action_rows]

    # 按资源类型统计
    resource_rows = db.execute(
        select(AuditLog.resource_type, func.count().label("cnt")).where(
            and_(AuditLog.created_at >= period_start, AuditLog.created_at < period_end)
        ).group_by(AuditLog.resource_type).order_by(func.count().desc()).limit(10)
    ).all()
    by_resource = [{"resource_type": r.resource_type, "count": int(r.cnt)} for r in resource_rows]

    # 按业务实体（resource_type + resource_id）聚合 TOP10
    entity_rows = db.execute(
        select(
            AuditLog.resource_type,
            AuditLog.resource_id,
            func.count().label("cnt"),
        ).where(
            and_(
                AuditLog.created_at >= period_start,
                AuditLog.created_at < period_end,
                AuditLog.resource_type.isnot(None),
                AuditLog.resource_id.isnot(None),
            )
        ).group_by(AuditLog.resource_type, AuditLog.resource_id)
         .order_by(func.count().desc())
         .limit(10)
    ).all()
    by_business_entity = [
        {"resource_type": r.resource_type, "resource_id": str(r.resource_id), "count": int(r.cnt)}
        for r in entity_rows
    ]

    # TOP 10 活跃用户
    # failed_cnt 用 CASE WHEN 统计（PostgreSQL 不支持 CAST(boolean AS INTEGER)）
    from sqlalchemy import case
    status_int = func.cast(AuditLog.detail["status"].as_string(), Integer)
    user_rows = db.execute(
        select(
            AuditLog.user_id,
            func.count().label("cnt"),
            func.sum(
                case((status_int >= 400, 1), else_=0)
            ).label("failed_cnt"),
        ).where(
            and_(
                AuditLog.created_at >= period_start,
                AuditLog.created_at < period_end,
                AuditLog.user_id.isnot(None),
            )
        ).group_by(AuditLog.user_id).order_by(func.count().desc()).limit(10)
    ).all()
    top_users = [{
        "user_id": str(r.user_id),
        "op_count": int(r.cnt),
        "failed_count": int(r.failed_cnt or 0),
    } for r in user_rows]

    # 异常告警数
    anomaly_count = db.execute(
        select(func.count()).select_from(AuditAlert).where(
            and_(AuditAlert.created_at >= period_start, AuditAlert.created_at < period_end)
        )
    ).scalar() or 0

    # 按日分布（date_trunc 仅 PostgreSQL 支持，SQLite 等环境降级为空列表）
    by_day = []
    try:
        day_rows = db.execute(
            select(
                func.date_trunc("day", AuditLog.created_at).label("day"),
                func.count().label("cnt"),
            ).where(
                and_(AuditLog.created_at >= period_start, AuditLog.created_at < period_end)
            ).group_by("day").order_by("day")
        ).all()
        by_day = [{"day": r.day.isoformat() if r.day else "", "count": int(r.cnt)} for r in day_rows]
    except Exception:
        pass

    return {
        "total": int(total),
        "failed": int(failed),
        "active_users": int(active_users),
        "anomaly_count": int(anomaly_count),
        "by_action": by_action,
        "by_resource": by_resource,
        "by_business_entity": by_business_entity,
        "top_users": top_users,
        "by_day": by_day,
    }


def _build_secret_access_weekly_summary(db, period_start, period_end) -> dict:
    """M7: 密级维度周报（period_type=secret_access_weekly）

    按用户汇总 secret/confidential 访问次数、被拦截次数、令牌使用，写 summary JSON：
    - sensitive_access: retrieve / document_access_attempt 中密级为 secret|confidential 的事件数
    - blocked: document_access_attempt allowed=false 的事件数
    - token_issued / token_used: 令牌签发 / 使用计数（token_revoked 不重复计入访问量）
    """
    _m7_actions = ("retrieve", "document_access_attempt", "token_used", "token_issued")
    rows = db.execute(
        select(AuditLog).where(
            and_(
                AuditLog.created_at >= period_start,
                AuditLog.created_at < period_end,
                AuditLog.action.in_(_m7_actions),
            )
        )
    ).scalars().all()

    total_sensitive = 0
    blocked_count = 0
    token_issued = 0
    token_used = 0
    by_user: dict[str, dict] = {}

    def _is_sensitive(cls) -> tuple[bool, set]:
        if isinstance(cls, str):
            return cls in ("secret", "confidential"), {cls} if cls in ("secret", "confidential") else set()
        if isinstance(cls, list):
            sens = {c for c in cls if c in ("secret", "confidential")}
            return bool(sens), sens
        return False, set()

    for log in rows:
        d = log.detail or {}
        if log.action == "token_issued":
            token_issued += 1
            continue
        uid = str(log.user_id) if log.user_id else "anonymous"
        user_agg = by_user.setdefault(uid, {
            "user_id": uid,
            "sensitive_access": 0,
            "blocked": 0,
            "token_used": 0,
            "classifications": [],
        })
        if log.action == "token_used":
            user_agg["token_used"] += 1
            token_used += 1
            sens, sens_set = _is_sensitive(d.get("classification"))
            if sens:
                user_agg["sensitive_access"] += 1
                total_sensitive += 1
            if sens_set:
                user_agg["classifications"] = sorted(set(user_agg["classifications"]) | sens_set)
            continue
        # retrieve / document_access_attempt
        sens, sens_set = _is_sensitive(d.get("classification"))
        if sens:
            user_agg["sensitive_access"] += 1
            total_sensitive += 1
            user_agg["classifications"] = sorted(set(user_agg["classifications"]) | sens_set)
        if log.action == "document_access_attempt" and d.get("allowed") is False:
            user_agg["blocked"] += 1
            blocked_count += 1

    by_user_list = sorted(
        by_user.values(),
        key=lambda u: (u["sensitive_access"] + u["blocked"]),
        reverse=True,
    )
    return {
        "period_type": "secret_access_weekly",
        "total_sensitive_access": int(total_sensitive),
        "blocked_count": int(blocked_count),
        "token_issued": int(token_issued),
        "token_used": int(token_used),
        "by_user": by_user_list,
    }


async def _push_report_notification(period_type: str, period_start, period_end, summary: dict):
    """推送报表生成完成通知"""
    try:
        from app.core.notify import push_report_notification
        await push_report_notification(
            period_type=period_type,
            period_start=period_start.isoformat(),
            period_end=period_end.isoformat(),
            summary=summary,
            download_url="",  # 前端登录后可通过 /api/v1/ops/audit/reports/{id}/download 下载
        )
    except Exception as e:
        logger.warning(f"[audit.report] 推送报表通知失败: {e}")
