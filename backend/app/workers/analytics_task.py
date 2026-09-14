"""数据分析异步任务"""
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, or_

from app.core.logging import logger
from app.models.analytics import TrackingEvent
from app.models.chat import ChatFeedback, ChatMessage, ChatSession
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem, QAPair
from app.models.skill import SkillExecution
from app.models.user import User
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope


@celery_app.task(name="daily_report")
def daily_report_task():
    """每日数据报告：统计昨日新增知识/对话/反馈/活跃用户，写入 tracking_events"""
    logger.info("开始生成每日数据报告")
    try:
        # 昨日 00:00 ~ 今日 00:00
        today = date.today()
        yesterday_start = datetime.combine(today - timedelta(days=1), datetime.min.time())
        yesterday_end = datetime.combine(today, datetime.min.time())
        report_date = (today - timedelta(days=1)).isoformat()

        with sync_session_scope() as db:
            new_knowledge = (
                db.query(func.count(KnowledgeItem.id))
                .filter(KnowledgeItem.created_at >= yesterday_start)
                .filter(KnowledgeItem.created_at < yesterday_end)
                .scalar()
            ) or 0

            new_sessions = (
                db.query(func.count(ChatSession.id))
                .filter(ChatSession.created_at >= yesterday_start)
                .filter(ChatSession.created_at < yesterday_end)
                .scalar()
            ) or 0

            new_feedbacks = (
                db.query(func.count(ChatFeedback.id))
                .filter(ChatFeedback.created_at >= yesterday_start)
                .filter(ChatFeedback.created_at < yesterday_end)
                .scalar()
            ) or 0

            active_users = (
                db.query(func.count(func.distinct(ChatSession.user_id)))
                .filter(ChatSession.created_at >= yesterday_start)
                .filter(ChatSession.created_at < yesterday_end)
                .scalar()
            ) or 0

            report_data = {
                "date": report_date,
                "new_knowledge": new_knowledge,
                "new_sessions": new_sessions,
                "new_feedbacks": new_feedbacks,
                "active_users": active_users,
                "generated_at": datetime.now().isoformat(),
            }

            db.add(TrackingEvent(
                event_type="daily_report",
                event_data=report_data,
            ))

        logger.info(f"每日报告已生成: {report_data}")
        return {"status": "success", "report": report_data}
    except Exception as e:
        logger.error(f"每日报告生成失败: {e}")
        return {"status": "error", "error": str(e)}


@celery_app.task(name="cleanup_old_events")
def cleanup_old_events_task(days: int = 90):
    """清理过期埋点数据：删除 tracking_events 中 created_at < now - days 的记录"""
    logger.info(f"开始清理 {days} 天前的埋点数据")
    try:
        threshold = datetime.now() - timedelta(days=days)
        with sync_session_scope() as db:
            result = db.execute(
                delete(TrackingEvent).where(TrackingEvent.created_at < threshold)
            )
            deleted = result.rowcount or 0

        logger.info(f"清理完成: 删除 {deleted} 条埋点数据 (阈值: {threshold.isoformat()})")
        return {"status": "success", "days": days, "deleted": deleted}
    except Exception as e:
        logger.error(f"清理失败: {e}")
        return {"status": "error", "error": str(e)}


# QLoRA 微调数据导出配置
_LORA_OUTPUT_DIR = Path(__file__).resolve().parents[3] / "data" / "lora_training"
_MAX_INSTRUCTION_LEN = 2000  # 指令（用户输入）最大字符数
_MAX_OUTPUT_LEN = 4000       # 输出（模型回答）最大字符数


@celery_app.task(name="export_lora_training_data")
def export_lora_training_data_task(days: int = 30):
    """导出 QLoRA 微调训练数据：点赞问答 + 优质 QA 对 + 成功技能执行

    数据来源（均为"高质量"标注）：
    1. chat_messages：用户点赞（is_helpful=true 或 rating>=4）的 assistant 回答及其 user 问题
    2. qa_pairs：quality_score >= 0.8 的优质 QA 对
    3. skill_executions：status=success 且字数合规的输入/输出

    输出：data/lora_training/{YYYYMMDD}.jsonl
    每条格式：{"instruction": 指令, "input": "", "output": 期望输出}（对齐 QLoRA 微调数据规范）
    由 celery-beat 每日触发，或 POST /ops/lora/export 手动触发。
    """
    logger.info(f"开始导出 QLoRA 训练数据（近 {days} 天）")
    try:
        since = datetime.now() - timedelta(days=days)
        records: list = []
        seen: set = set()
        stat = {"liked_chat": 0, "qa_pairs": 0, "skill_executions": 0}

        def _add(instruction: str, output: str, source: str) -> None:
            instruction = (instruction or "").strip()
            output = (output or "").strip()
            if not instruction or not output:
                return
            if len(instruction) < 5 or len(output) < 5:
                return
            if len(instruction) > _MAX_INSTRUCTION_LEN or len(output) > _MAX_OUTPUT_LEN:
                return
            key = (instruction[:200], output[:200])
            if key in seen:
                return
            seen.add(key)
            records.append({
                "instruction": instruction,
                "input": "",
                "output": output,
            })
            stat[source] = stat.get(source, 0) + 1

        with sync_session_scope() as db:
            # 1. 点赞的 assistant 回答 → 回溯同 session 前一条 user 消息
            liked_messages = (
                db.query(ChatMessage, ChatFeedback)
                .join(ChatFeedback, ChatFeedback.message_id == ChatMessage.id)
                .filter(ChatMessage.role == "assistant")
                .filter(
                    (ChatFeedback.is_helpful.is_(True)) | (ChatFeedback.rating >= 4)
                )
                .filter(ChatFeedback.created_at >= since)
                .all()
            )
            for msg, _fb in liked_messages:
                prev_user = (
                    db.query(ChatMessage)
                    .filter(
                        ChatMessage.session_id == msg.session_id,
                        ChatMessage.role == "user",
                        ChatMessage.created_at < msg.created_at,
                    )
                    .order_by(ChatMessage.created_at.desc())
                    .first()
                )
                if prev_user:
                    _add(prev_user.content, msg.content, "liked_chat")

            # 2. 优质 QA 对
            qa_pairs = (
                db.query(QAPair)
                .filter(QAPair.quality_score >= 0.8, QAPair.created_at >= since)
                .all()
            )
            for qa in qa_pairs:
                _add(qa.question, qa.answer, "qa_pairs")

            # 3. 成功技能执行
            executions = (
                db.query(SkillExecution)
                .filter(
                    SkillExecution.status == "success",
                    SkillExecution.created_at >= since,
                )
                .all()
            )
            for ex in executions:
                _add(ex.input_text, ex.output_text, "skill_executions")

        if not records:
            logger.info(f"QLoRA 导出完成: 近 {days} 天无符合条件的数据")
            return {"status": "success", "exported": 0, "output_file": None}

        # 写 jsonl
        _LORA_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        output_file = _LORA_OUTPUT_DIR / f"{date.today().strftime('%Y%m%d')}.jsonl"
        with open(output_file, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

        logger.info(f"QLoRA 导出完成: {len(records)} 条 -> {output_file}")
        return {
            "status": "success",
            "exported": len(records),
            "output_file": str(output_file),
            "sources": stat,
        }
    except Exception as e:
        logger.error(f"QLoRA 导出失败: {e}")
        return {"status": "error", "error": str(e)}


# ============================================================
# 运营周报生成（v2 新增）
# - 数据：会话/反馈/知识/活跃用户统计（与 daily_report_task 同源）
# - 渲染：docx（python-docx）/ pdf（reportlab）/ png（matplotlib）/ pptx / xlsx（openpyxl）
# - 模板：simple 简洁版（知识/对话/质量/用户 4 标签页 KPI）
#          standard 标准版（上述 4 个 + 系统指标 的主要指标与列表数据）
# - 任务失败自动回写 weekly_reports.status=failed
# ============================================================

_REPORT_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "data" / "reports"


def _sec_kpi(*pairs) -> list:
    """构建 KPI 列表：pairs = [(label, value, unit?), ...]"""
    out = []
    for item in pairs:
        label = item[0]
        value = item[1]
        unit = item[2] if len(item) > 2 else ""
        out.append({"label": label, "value": str(value), "unit": unit})
    return out


@celery_app.task(name="weekly_report_generate")
def generate_weekly_report_task(report_id: str):
    """生成运营周报并回写状态

    report_id: weekly_reports 表主键（UUID 字符串）
    """
    logger.info(f"开始生成运营周报: report_id={report_id}")
    import uuid as _uuid

    from app.models.analytics import WeeklyReport

    try:
        rid = _uuid.UUID(report_id)
        with sync_session_scope() as db:
            report = db.query(WeeklyReport).filter(WeeklyReport.id == rid).first()
            if not report:
                logger.error(f"周报记录不存在: {report_id}")
                return {"status": "error", "error": "report not found"}

            report.status = "generating"
            db.commit()

            # 统计周期数据
            since, until = report.period_start, report.period_end
            # v2 增强：读取创建时的配置（数据范围/包含内容/模板）
            _config = (report.summary or {}).get("_config") or {}
            _scope = _config.get("scope") or ["knowledge", "chat", "quality", "user", "system"]
            _include = _config.get("include") or ["kpi", "detail"]
            _template = _config.get("template") or report.template_name or "standard"
            days = max(1, (until - since).days + 1)

            total_sessions = 0
            total_messages = 0
            active_users = 0
            new_knowledge = 0
            new_qa = 0
            feedback_count = 0
            if "chat" in _scope or "user" in _scope:
                total_sessions = (
                    db.query(func.count(ChatSession.id))
                    .filter(ChatSession.created_at >= since, ChatSession.created_at < until)
                    .scalar()
                ) or 0
                total_messages = (
                    db.query(func.count(ChatMessage.id))
                    .filter(ChatMessage.created_at >= since, ChatMessage.created_at < until)
                    .scalar()
                ) or 0
            if "user" in _scope:
                active_users = (
                    db.query(func.count(func.distinct(ChatSession.user_id)))
                    .filter(ChatSession.created_at >= since, ChatSession.created_at < until)
                    .scalar()
                ) or 0
            if "knowledge" in _scope:
                new_knowledge = (
                    db.query(func.count(KnowledgeItem.id))
                    .filter(KnowledgeItem.created_at >= since, KnowledgeItem.created_at < until)
                    .scalar()
                ) or 0
                new_qa = (
                    db.query(func.count(QAPair.id))
                    .filter(QAPair.created_at >= since, QAPair.created_at < until)
                    .scalar()
                ) or 0
            if "quality" in _scope:
                feedback_count = (
                    db.query(func.count(ChatFeedback.id))
                    .filter(ChatFeedback.created_at >= since, ChatFeedback.created_at < until)
                    .scalar()
                ) or 0

            # ---------- 分区统计（按模板决定范围与深度） ----------
            sections: dict = {}

            # 质量共用：assistant 消息 / 命中 / 反馈
            asst_total = (
                db.query(func.count(ChatMessage.id))
                .filter(ChatMessage.role == "assistant", ChatMessage.created_at >= since, ChatMessage.created_at < until)
                .scalar()
            ) or 0
            hit_total = (
                db.query(func.count(ChatMessage.id))
                .filter(
                    ChatMessage.role == "assistant",
                    ChatMessage.created_at >= since,
                    ChatMessage.created_at < until,
                    or_(  # 证据链泛化：数据库查询命中（data_result 非空）同样计入命中，避免纯数据路径误判未命中
                        func.json_array_length(ChatMessage.sources) > 0,
                        ChatMessage.data_result.isnot(None),
                    ),
                )
                .scalar()
            ) or 0
            hit_rate = round(hit_total / asst_total * 100, 1) if asst_total else 0
            satisfied_total = (
                db.query(func.count(ChatFeedback.id))
                .filter(
                    ChatFeedback.created_at >= since,
                    ChatFeedback.created_at < until,
                    or_(ChatFeedback.rating >= 4, ChatFeedback.is_helpful == True),
                )
                .scalar()
            ) or 0
            satisfaction_rate = round(satisfied_total / feedback_count * 100, 1) if feedback_count else 0
            adoption_rate = satisfaction_rate
            hallucination_rate = round(100 - hit_rate, 1) if asst_total else 0

            # ---- 知识分析 ----
            if "knowledge" in _scope:
                total_items = db.query(func.count(KnowledgeItem.id)).scalar() or 0
                total_bases = db.query(func.count(KnowledgeBase.id)).scalar() or 0
                section = {
                    "name": "知识分析",
                    "kpi": _sec_kpi(
                        ("知识总量", total_items, "条"),
                        ("知识库数量", total_bases, "个"),
                        ("新增知识", new_knowledge, "条"),
                        ("检索命中率", f"{hit_rate}%"),
                    ),
                }
                if "detail" in _include:
                    # 热门知识 TOP10（按引用次数）
                    chunk_counter: dict = {}
                    for (sources,) in (
                        db.query(ChatMessage.sources)
                        .filter(
                            ChatMessage.role == "assistant",
                            ChatMessage.created_at >= since,
                            ChatMessage.created_at < until,
                            func.json_array_length(ChatMessage.sources) > 0,
                        )
                        .all()
                    ):
                        if not isinstance(sources, list):
                            continue
                        for s in sources:
                            cid = s.get("chunk_id") if isinstance(s, dict) else None
                            if cid:
                                chunk_counter[str(cid)] = chunk_counter.get(str(cid), 0) + 1
                    top_chunks = sorted(chunk_counter.items(), key=lambda x: x[1], reverse=True)[:10]
                    title_map: dict = {}
                    if top_chunks:
                        try:
                            uuid_ids = [_uuid.UUID(cid) for cid, _ in top_chunks]
                        except Exception:
                            uuid_ids = []
                        if uuid_ids:
                            for cid, title in (
                                db.query(DocumentChunk.id, KnowledgeItem.title)
                                .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                                .filter(DocumentChunk.id.in_(uuid_ids))
                                .all()
                            ):
                                title_map[str(cid)] = title
                    rows = [[i + 1, title_map.get(cid, "未知文档"), cnt] for i, (cid, cnt) in enumerate(top_chunks)]
                    section["detail"] = {"title": "热门知识 TOP10", "headers": ["排名", "知识文档", "引用次数"], "rows": rows}
                sections["knowledge"] = section

            # ---- 对话分析 ----
            if "chat" in _scope:
                avg_rounds = round(total_messages / total_sessions, 1) if total_sessions else 0
                section = {
                    "name": "对话分析",
                    "kpi": _sec_kpi(
                        ("对话总量", total_sessions, "个"),
                        ("总消息数", total_messages, "条"),
                        ("日均消息数", round(total_messages / days, 1), "条/日"),
                        ("平均轮次", avg_rounds, "轮"),
                        ("满意度", f"{satisfaction_rate}%"),
                    ),
                }
                if "detail" in _include:
                    hot_q = (
                        db.query(ChatMessage.content, func.count(ChatMessage.id))
                        .filter(ChatMessage.role == "user", ChatMessage.created_at >= since, ChatMessage.created_at < until)
                        .group_by(ChatMessage.content)
                        .order_by(func.count(ChatMessage.id).desc())
                        .limit(10)
                        .all()
                    )
                    rows = []
                    for i, (q, c) in enumerate(hot_q):
                        qtext = (q or "").strip().replace("\n", " ")
                        if len(qtext) > 40:
                            qtext = qtext[:40] + "…"
                        rows.append([i + 1, qtext or "(空)", c])
                    section["detail"] = {"title": "热门话题 TOP10", "headers": ["排名", "问题", "次数"], "rows": rows}
                sections["chat"] = section

            # ---- 质量评估 ----
            if "quality" in _scope:
                section = {
                    "name": "质量评估",
                    "kpi": _sec_kpi(
                        ("检索准确率", f"{hit_rate}%"),
                        ("回答采纳率", f"{adoption_rate}%"),
                        ("溯源覆盖率", f"{hit_rate}%"),
                        ("幻觉率", f"{hallucination_rate}%"),
                        ("反馈总数", feedback_count, "条"),
                    ),
                }
                if "detail" in _include:
                    neg = (
                        db.query(ChatFeedback, ChatMessage)
                        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
                        .filter(
                            ChatMessage.created_at >= since,
                            ChatMessage.created_at < until,
                            or_(ChatFeedback.is_helpful == False, ChatFeedback.rating < 3),
                        )
                        .order_by(ChatFeedback.created_at.desc())
                        .limit(10)
                        .all()
                    )
                    rows = []
                    for i, (fb, msg) in enumerate(neg):
                        qtext = (msg.content or "").strip().replace("\n", " ")
                        comment = (fb.comment or fb.correction or "无意见").strip().replace("\n", " ")
                        rows.append([
                            i + 1,
                            (qtext[:40] + "…") if len(qtext) > 40 else qtext,
                            (comment[:30] + "…") if len(comment) > 30 else comment,
                        ])
                    section["detail"] = {"title": "低质量反馈 TOP10", "headers": ["排名", "问题", "反馈意见"], "rows": rows}
                sections["quality"] = section

            # ---- 用户活跃 ----
            if "user" in _scope:
                total_users = db.query(func.count(User.id)).scalar() or 0
                new_users = (
                    db.query(func.count(User.id))
                    .filter(User.created_at >= since, User.created_at < until)
                    .scalar()
                ) or 0
                section = {
                    "name": "用户活跃",
                    "kpi": _sec_kpi(
                        ("用户总数", total_users, "人"),
                        ("新增用户", new_users, "人"),
                        ("活跃用户", active_users, "人"),
                        ("活跃率", f"{round(active_users / total_users * 100, 1) if total_users else 0}%"),
                    ),
                }
                if "detail" in _include:
                    act = (
                        db.query(ChatSession.user_id, func.count(ChatMessage.id))
                        .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
                        .filter(ChatMessage.created_at >= since, ChatMessage.created_at < until)
                        .group_by(ChatSession.user_id)
                        .order_by(func.count(ChatMessage.id).desc())
                        .limit(10)
                        .all()
                    )
                    names: dict = {}
                    uids = [uid for uid, _ in act if uid]
                    if uids:
                        for uid, name in db.query(User.id, User.display_name).filter(User.id.in_(uids)).all():
                            names[str(uid)] = name or "用户"
                    rows = []
                    for i, (uid, c) in enumerate(act):
                        name = names.get(str(uid)) or f"用户-{str(uid)[:6]}" if uid else "匿名"
                        rows.append([i + 1, name, c])
                    section["detail"] = {"title": "活跃用户 TOP10", "headers": ["排名", "用户", "消息数"], "rows": rows}
                sections["user"] = section

            # ---- 系统指标（标准版） ----
            if "system" in _scope:
                avg_latency = (
                    db.query(func.avg(ChatMessage.latency_ms))
                    .filter(ChatMessage.role == "assistant", ChatMessage.created_at >= since, ChatMessage.created_at < until)
                    .scalar()
                )
                skill_total = (
                    db.query(func.count(SkillExecution.id))
                    .filter(SkillExecution.created_at >= since, SkillExecution.created_at < until)
                    .scalar()
                ) or 0
                skill_failed = (
                    db.query(func.count(SkillExecution.id))
                    .filter(
                        SkillExecution.status == "failed",
                        SkillExecution.created_at >= since,
                        SkillExecution.created_at < until,
                    )
                    .scalar()
                ) or 0
                err_rate = round(skill_failed / skill_total * 100, 1) if skill_total else 0
                avg_resp = round(avg_latency) if avg_latency else "—"
                availability = f"{round(100 - err_rate, 1)}%" if skill_total else "—"
                section = {
                    "name": "系统指标",
                    "kpi": _sec_kpi(
                        ("API 调用量", total_messages, "次"),
                        ("平均响应", avg_resp, "ms" if avg_latency else ""),
                        ("可用性", availability),
                        ("错误率", f"{err_rate}%"),
                    ),
                }
                if "detail" in _include:
                    execs = (
                        db.query(SkillExecution)
                        .filter(SkillExecution.created_at >= since, SkillExecution.created_at < until)
                        .order_by(SkillExecution.created_at.desc())
                        .limit(10)
                        .all()
                    )
                    rows = []
                    for i, e in enumerate(execs):
                        itext = (e.input_text or "").strip().replace("\n", " ")
                        rows.append([
                            i + 1,
                            (itext[:30] + "…") if len(itext) > 30 else itext or "-",
                            e.status,
                            e.created_at.strftime("%m-%d %H:%M") if e.created_at else "-",
                        ])
                    section["detail"] = {"title": "最近技能执行 TOP10", "headers": ["排名", "请求摘要", "状态", "时间"], "rows": rows}
                sections["system"] = section

            summary = {
                "_config": _config,
                "template": _template,
                "period_start": since.isoformat(),
                "period_end": until.isoformat(),
                "total_sessions": total_sessions,
                "total_messages": total_messages,
                "active_users": active_users,
                "new_knowledge": new_knowledge,
                "new_qa": new_qa,
                "feedback_count": feedback_count,
                "generated_at": datetime.now().isoformat(),
                "sections": sections,
            }
            report.summary = summary
            db.commit()

            # 渲染文件
            fmt = report.format or "docx"
            _REPORT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            fname = f"weekly_report_{report.id.hex[:8]}_{report.period_start.strftime('%Y%m%d')}_{report.period_end.strftime('%Y%m%d')}.{fmt}"
            out_path = _REPORT_OUTPUT_DIR / fname

            if fmt == "docx":
                _render_docx(summary, out_path)
            elif fmt == "pdf":
                _render_pdf(summary, out_path)
            elif fmt == "png":
                _render_png(summary, out_path)
            elif fmt == "pptx":
                _render_pptx(summary, out_path)
            elif fmt == "xlsx":
                _render_xlsx(summary, out_path)
            else:
                _render_docx(summary, out_path)  # 未知格式回退 docx

            report.file_path = str(out_path)
            report.status = "success"
            db.commit()
            logger.info(f"周报生成成功: {out_path}")
            return {"status": "success", "file": str(out_path), "summary": summary}
    except Exception as e:
        logger.error(f"周报生成失败: {e}")
        try:
            with sync_session_scope() as db:
                r = db.query(WeeklyReport).filter(WeeklyReport.id == _uuid.UUID(report_id)).first()
                if r:
                    r.status = "failed"
                    r.error_message = str(e)[:500]
                    db.commit()
        except Exception:
            pass
        return {"status": "error", "error": str(e)}


def _render_docx(summary: dict, out_path: Path) -> None:
    """python-docx 渲染运营周报（简洁版=分区 KPI，标准版=分区 KPI + 列表数据）"""
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    # 标题
    h = doc.add_heading("运营周报", level=0)
    for run in h.runs:
        run.font.size = Pt(22)
        run.font.color.rgb = RGBColor(0x2D, 0x3B, 0x5E)

    template_label = "简洁版" if summary.get("template") == "simple" else "标准版"
    p = doc.add_paragraph(f"统计周期：{summary['period_start'][:10]} ~ {summary['period_end'][:10]}（{template_label}）")
    p.runs[0].font.color.rgb = RGBColor(0x8E, 0x8E, 0x9E)

    sections = summary.get("sections") or {}
    for key, sec in sections.items():
        doc.add_heading(sec.get("name", key), level=1)
        kpis = sec.get("kpi") or []
        if kpis:
            table = doc.add_table(rows=1, cols=2)
            table.style = "Light Grid Accent 1"
            hdr = table.rows[0].cells
            hdr[0].text, hdr[1].text = "指标", "数值"
            for item in kpis:
                cells = table.add_row().cells
                cells[0].text = item.get("label", "")
                cells[1].text = f"{item.get('value', '')}{item.get('unit', '')}"
        detail = sec.get("detail")
        if detail:
            doc.add_paragraph(detail.get("title", "明细"))
            headers = detail.get("headers") or []
            rows = detail.get("rows") or []
            if headers and rows:
                t2 = doc.add_table(rows=1, cols=len(headers))
                t2.style = "Light Grid Accent 1"
                for i, htext in enumerate(headers):
                    t2.rows[0].cells[i].text = str(htext)
                for row in rows:
                    cells = t2.add_row().cells
                    for i, v in enumerate(row):
                        if i < len(cells):
                            cells[i].text = str(v)
        doc.add_paragraph()

    doc.add_paragraph()
    doc.add_paragraph(f"生成时间：{summary['generated_at']}")
    doc.save(str(out_path))


def _render_xlsx(summary: dict, out_path: Path) -> None:
    """openpyxl 渲染 Excel 运营周报（概览页 + 每个标签页独立 Sheet：KPI + 列表数据）"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="2D3B5E")
    header_font = Font(bold=True, color="FFFFFF")

    # ---------- 概览页 ----------
    ws = wb.active
    ws.title = "周报概览"
    template_label = "简洁版" if summary.get("template") == "simple" else "标准版"
    ws["A1"] = "运营周报"
    ws["A1"].font = Font(bold=True, size=16, color="2D3B5E")
    ws["A2"] = f"统计周期：{summary['period_start'][:10]} ~ {summary['period_end'][:10]}（{template_label}）"
    ws["A2"].font = Font(color="8E8E9E", size=10)

    sections = summary.get("sections") or {}
    row_idx = 4
    for key, sec in sections.items():
        ws.cell(row=row_idx, column=1, value=sec.get("name", key)).font = Font(bold=True, size=12, color="2D3B5E")
        row_idx += 1
        ws.cell(row=row_idx, column=1, value="指标").fill = header_fill
        ws.cell(row=row_idx, column=2, value="数值").fill = header_fill
        for c in (ws.cell(row=row_idx, column=1), ws.cell(row=row_idx, column=2)):
            c.font = header_font
            c.alignment = Alignment(horizontal="center")
        row_idx += 1
        for item in sec.get("kpi") or []:
            ws.cell(row=row_idx, column=1, value=item.get("label", ""))
            ws.cell(row=row_idx, column=2, value=f"{item.get('value', '')}{item.get('unit', '')}")
            row_idx += 1
        row_idx += 1
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 22

    # ---------- 每个标签页独立 Sheet ----------
    for key, sec in sections.items():
        ws2 = wb.create_sheet(sec.get("name", key)[:30])
        ws2.cell(row=1, column=1, value=sec.get("name", key)).font = Font(bold=True, size=13, color="2D3B5E")
        r = 3
        ws2.cell(row=r, column=1, value="指标").fill = header_fill
        ws2.cell(row=r, column=2, value="数值").fill = header_fill
        for c in (ws2.cell(row=r, column=1), ws2.cell(row=r, column=2)):
            c.font = header_font
            c.alignment = Alignment(horizontal="center")
        r += 1
        for item in sec.get("kpi") or []:
            ws2.cell(row=r, column=1, value=item.get("label", ""))
            ws2.cell(row=r, column=2, value=f"{item.get('value', '')}{item.get('unit', '')}")
            r += 1
        detail = sec.get("detail")
        if detail:
            r += 1
            ws2.cell(row=r, column=1, value=detail.get("title", "明细")).font = Font(bold=True, color="2D3B5E")
            r += 1
            headers = detail.get("headers") or []
            rows = detail.get("rows") or []
            if headers:
                for i, htext in enumerate(headers, start=1):
                    cell = ws2.cell(row=r, column=i, value=str(htext))
                    cell.fill = header_fill
                    cell.font = header_font
                r += 1
            for row in rows:
                for i, v in enumerate(row, start=1):
                    ws2.cell(row=r, column=i, value=str(v))
                r += 1
        ws2.column_dimensions["A"].width = 34
        ws2.column_dimensions["B"].width = 24
        if detail:
            ws2.column_dimensions["C"].width = 24

    wb.save(str(out_path))


def _render_pdf(summary: dict, out_path: Path) -> None:
    """reportlab 渲染 PDF 运营周报（注册中文字体，缺失时回退 Helvetica）"""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(out_path), pagesize=A4)
    width, height = A4
    y = height - 2 * cm
    c.setFont("Helvetica-Bold", 20)
    c.setFillColorRGB(0.18, 0.23, 0.37)
    c.drawString(2 * cm, y, "Operations Weekly Report")
    y -= 1.5 * cm
    c.setFont("Helvetica", 11)
    c.setFillColorRGB(0.3, 0.3, 0.3)
    c.drawString(2 * cm, y, f"Period: {summary['period_start'][:10]} ~ {summary['period_end'][:10]}")
    y -= 1.2 * cm
    rows = [
        ("Total Sessions", summary["total_sessions"]),
        ("Total Messages", summary["total_messages"]),
        ("Active Users", summary["active_users"]),
        ("New Knowledge", summary["new_knowledge"]),
        ("New QA", summary["new_qa"]),
        ("Feedback", summary["feedback_count"]),
    ]
    for k, v in rows:
        c.setFont("Helvetica", 12)
        c.drawString(2 * cm, y, f"{k}: {v}")
        y -= 0.8 * cm
    c.save()


def _render_png(summary: dict, out_path: Path) -> None:
    """matplotlib 渲染 PNG 运营周报（Agg 后端，中文需字体支持）"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    labels = ["Sessions", "Messages", "Active", "Knowledge", "QA", "Feedback"]
    values = [
        summary["total_sessions"],
        summary["total_messages"],
        summary["active_users"],
        summary["new_knowledge"],
        summary["new_qa"],
        summary["feedback_count"],
    ]
    fig, ax = plt.subplots(figsize=(10, 5))
    bars = ax.bar(labels, values, color="#2D3B5E")
    bars[2].set_color("#2D6A6A")
    ax.set_title(f"Weekly Report {summary['period_start'][:10]} ~ {summary['period_end'][:10]}")
    ax.set_ylabel("Count")
    for b, v in zip(bars, values, strict=False):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.5, str(v), ha="center", fontsize=9)
    fig.tight_layout()
    fig.savefig(str(out_path), dpi=150)
    plt.close(fig)


def _render_pptx(summary: dict, out_path: Path) -> None:
    """python-pptx 渲染 PPTX 运营周报（标题页 + 数据表格）"""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    # ---------- 标题页 ----------
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # blank
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = RGBColor(0x2D, 0x3B, 0x5E)

    txBox = slide.shapes.add_textbox(Inches(1.5), Inches(2.0), Inches(10), Inches(1.2))
    tf = txBox.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = "运营周报"
    p.font.size = Pt(44)
    p.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    p.font.bold = True
    p.alignment = PP_ALIGN.CENTER

    txBox2 = slide.shapes.add_textbox(Inches(1.5), Inches(3.5), Inches(10), Inches(0.8))
    tf2 = txBox2.text_frame
    tf2.word_wrap = True
    p2 = tf2.paragraphs[0]
    period_str = f"{summary['period_start'][:10]} ~ {summary['period_end'][:10]}"
    p2.text = f"统计周期：{period_str}"
    p2.font.size = Pt(18)
    p2.font.color.rgb = RGBColor(0xCC, 0xCC, 0xDD)
    p2.alignment = PP_ALIGN.CENTER

    # ---------- 数据页 ----------
    slide2 = prs.slides.add_slide(prs.slide_layouts[6])  # blank

    # 标题
    txBox3 = slide2.shapes.add_textbox(Inches(0.8), Inches(0.3), Inches(11), Inches(0.8))
    tf3 = txBox3.text_frame
    tf3.word_wrap = True
    p3 = tf3.paragraphs[0]
    p3.text = "核心指标"
    p3.font.size = Pt(32)
    p3.font.color.rgb = RGBColor(0x2D, 0x3B, 0x5E)
    p3.font.bold = True

    # 表格
    rows_data = [
        ("总对话数", str(summary["total_sessions"])),
        ("总消息数", str(summary["total_messages"])),
        ("活跃用户", str(summary["active_users"])),
        ("新增知识", str(summary["new_knowledge"])),
        ("新增 QA", str(summary["new_qa"])),
        ("反馈数", str(summary["feedback_count"])),
    ]
    n_rows = 1 + len(rows_data)  # 表头 + 数据行
    n_cols = 2
    left = Inches(0.8)
    top = Inches(1.5)
    width = Inches(11)
    height = Inches(0.5 * n_rows)

    table_shape = slide2.shapes.add_table(n_rows, n_cols, left, top, width, height)
    table = table_shape.table

    # 表头
    hdr_cell_0 = table.cell(0, 0)
    hdr_cell_0.text = "指标"
    hdr_cell_1 = table.cell(0, 1)
    hdr_cell_1.text = "数值"
    for cell in [hdr_cell_0, hdr_cell_1]:
        for paragraph in cell.text_frame.paragraphs:
            paragraph.font.size = Pt(16)
            paragraph.font.bold = True
            paragraph.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            paragraph.alignment = PP_ALIGN.CENTER
        cell.fill.solid()
        cell.fill.fore_color.rgb = RGBColor(0x2D, 0x3B, 0x5E)

    # 数据行
    for i, (k, v) in enumerate(rows_data, start=1):
        cell_k = table.cell(i, 0)
        cell_k.text = k
        cell_v = table.cell(i, 1)
        cell_v.text = v
        for cell in [cell_k, cell_v]:
            for paragraph in cell.text_frame.paragraphs:
                paragraph.font.size = Pt(14)
                paragraph.alignment = PP_ALIGN.CENTER
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor(0xF0, 0xF2, 0xF8) if i % 2 == 0 else RGBColor(0xFF, 0xFF, 0xFF)

    # 页脚
    txBox4 = slide2.shapes.add_textbox(Inches(0.8), Inches(6.5), Inches(11), Inches(0.5))
    tf4 = txBox4.text_frame
    tf4.word_wrap = True
    p4 = tf4.paragraphs[0]
    p4.text = f"生成时间：{summary.get('generated_at', '')}"
    p4.font.size = Pt(10)
    p4.font.color.rgb = RGBColor(0x99, 0x99, 0x99)
    p4.alignment = PP_ALIGN.RIGHT

    prs.save(str(out_path))
