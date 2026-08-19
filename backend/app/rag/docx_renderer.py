"""
Agent docx 报告渲染引擎

流程：读取用户上传的 docx 模板 → docxtpl 渲染（Jinja2 占位符/段落/表格行/单元格循环）→
图表/图片注入（matplotlib PNG + docxtpl InlineImage）→ python-docx 后处理（文档属性/页脚）→
落盘 data/uploads/reports/{session_id}.docx → 写入 AgentReportArtifact 记录。

模板语法（docxtpl）：
- 普通占位符：{{ title }} / {{ report_date }} / {{ summary }}
- 段落循环：{%p for item in items %} ... {{ item.name }} ... {%p endfor %}
- 表格行循环：{%tr for row in rows %} ... {%tr endfor %}（会复制整行）
- 单元格循环：{%tc for ... %}{%tc endfor %}
- 条件：{% if ... %}{% endif %}
- 图表：{{ chart_xxx }}（数据中 _charts 或 chart_ 前缀键声明图表 spec）
- 图片：data["images"] = [{"placeholder": "photo_1", "path": "..."}]

安全：使用 SandboxedEnvironment 渲染模板，禁用危险对象访问。
同步阻塞操作（matplotlib / docxtpl / python-docx）均通过 asyncio.to_thread 包装，避免阻塞事件循环。
"""
import asyncio
import io
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from jinja2.sandbox import SandboxedEnvironment

from app.core.config import settings
from app.core.logging import logger
from app.core.database import async_session_factory
from app.models.agent import AgentDocxTemplate, AgentReportArtifact, AgentSession

BEIJING_TZ = timezone(timedelta(hours=8))

# docxtpl 渲染环境：沙箱化，禁用 __import__ / 危险对象访问
_jinja_env = SandboxedEnvironment(
    autoescape=False,
    trim_blocks=True,
    lstrip_blocks=True,
)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# 中文字体候选路径（Docker 已装 fonts-wqy-zenhei；开发机常见路径兜底）
_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
]


def _setup_chinese_font():
    """注册系统中文字体到 matplotlib（幂等）"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.font_manager as fm
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans"]
    for path in _FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                fm.fontManager.addfont(path)
                name = fm.FontProperties(fname=path).get_name()
                plt.rcParams["font.sans-serif"].insert(0, name)
                break
            except Exception:
                continue
    plt.rcParams["axes.unicode_minus"] = False


def _now_beijing_str(fmt: str = "%Y-%m-%d %H:%M") -> str:
    return datetime.now(timezone.utc).astimezone(BEIJING_TZ).strftime(fmt)


def _render_chart_to_file(spec: dict, filepath: str, dpi: int) -> None:
    """按 spec 生成图表 PNG（bar/line/pie）"""
    import matplotlib.pyplot as plt
    _setup_chinese_font()
    ctype = str(spec.get("type") or "bar").lower()
    title = str(spec.get("title") or "")

    fig, ax = plt.subplots(figsize=(8, 4.5))
    if ctype == "pie":
        labels = spec.get("labels") or spec.get("x") or []
        values = spec.get("values") or []
        if not values and spec.get("series"):
            values = (spec["series"][0] or {}).get("data") or []
        ax.pie(values, labels=labels, autopct="%1.1f%%", startangle=90)
        ax.axis("equal")
    else:
        x = spec.get("x") or []
        series = spec.get("series") or []
        x_pos = list(range(len(x)))
        if ctype == "line":
            for s in series:
                ax.plot(x_pos, (s or {}).get("data", []), marker="o", label=(s or {}).get("name"))
            if x_pos:
                ax.set_xticks(x_pos, x, rotation=20, ha="right")
        else:  # bar（默认）
            n = max(len(series), 1)
            width = 0.8 / n
            for i, s in enumerate(series):
                offset = (i - (n - 1) / 2) * width
                ax.bar([p + offset for p in x_pos], (s or {}).get("data", []), width=width, label=(s or {}).get("name"))
            if x_pos:
                ax.set_xticks(x_pos, x, rotation=20, ha="right")
        if any((s or {}).get("name") for s in series):
            ax.legend()
        ax.grid(axis="y", alpha=0.3)
    if title:
        ax.set_title(title)
    fig.tight_layout()
    fig.savefig(filepath, dpi=int(dpi))
    plt.close(fig)


class DocxRenderer:
    """docx 报告渲染器（单例）"""

    async def render(
        self,
        template: AgentDocxTemplate,
        data: Any,
        session_id: Optional[str],
        filename: str,
        user_id: Optional[str] = None,
        author_name: str = "",
    ) -> dict:
        """渲染模板 → 生成 docx → 落盘 → 写入 AgentReportArtifact → 返回产物元数据

        返回 {"artifact_id", "file_path", "filename", "file_size", "message"}；
        失败返回 {"error": ...}（不抛异常，兼容 Agent 工具失败降级风格）。
        """
        try:
            if not isinstance(data, dict):
                data = {"items": data}
            data = dict(data)

            # 提取图表 spec 与图片 spec（不进入 Jinja 上下文原始值）
            chart_specs: Dict[str, dict] = dict(data.pop("_charts", {}) or {})
            image_specs: List[dict] = list(data.pop("images", []) or [])
            for k in list(data.keys()):
                if k.startswith("chart_") and isinstance(data[k], dict) and "type" in data[k]:
                    chart_specs[k] = data.pop(k)

            tmpdir = tempfile.mkdtemp(prefix="docx_render_")
            try:
                # ---- 1. docxtpl 渲染 + 图表/图片注入（同步阻塞 → to_thread）----
                def _render_sync() -> bytes:
                    from docxtpl import DocxTemplate, InlineImage
                    from docx.shared import Cm
                    with open(template.file_path, "rb") as f:
                        content = f.read()
                    tpl = DocxTemplate(io.BytesIO(content), jinja_env=_jinja_env)
                    context: dict = dict(data)
                    for key, spec in chart_specs.items():
                        png_path = os.path.join(tmpdir, f"chart_{uuid.uuid4().hex}.png")
                        _render_chart_to_file(spec, png_path, settings.DOCX_CHART_DPI)
                        width_mm = spec.get("width_mm")
                        context[key] = InlineImage(tpl, png_path, width=Cm(width_mm / 10 if width_mm else 14))
                    for img in image_specs:
                        ph = img.get("placeholder")
                        path = img.get("path")
                        if ph and path and os.path.isfile(str(path)):
                            width_mm = img.get("width_mm")
                            context[ph] = InlineImage(tpl, str(path), width=Cm(width_mm / 10 if width_mm else 14))
                    tpl.render(context)
                    buf = io.BytesIO()
                    tpl.save(buf)
                    return buf.getvalue()

                rendered_bytes = await asyncio.to_thread(_render_sync)

                # ---- 2. python-docx 后处理（文档属性/页脚，同步 → to_thread）----
                title = os.path.splitext(filename or "")[0] or "报告"
                def _post_process(raw: bytes) -> bytes:
                    from docx import Document
                    from docx.shared import Pt, RGBColor
                    from docx.enum.text import WD_ALIGN_PARAGRAPH
                    doc = Document(io.BytesIO(raw))
                    try:
                        core = doc.core_properties
                        core.title = title
                        if author_name:
                            core.author = author_name
                        if not core.comments:
                            core.comments = "本报告由 RAG 知识库系统自动生成"
                        core.created = datetime.now()
                    except Exception as e:
                        logger.warning(f"docx 文档属性设置失败: {e}")
                    footer_text = (
                        f"本报告由 RAG 知识库系统自动生成 | 生成时间：{_now_beijing_str()} (北京时间)"
                    )
                    for section in doc.sections:
                        try:
                            footer = section.footer
                            if footer.is_linked_to_previous:
                                continue
                            paras = footer.paragraphs
                            if any(p.text.strip() for p in paras):
                                continue
                            p = paras[0]
                            p.text = footer_text
                            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                            run = p.runs[0] if p.runs else p.add_run(footer_text)
                            run.font.size = Pt(9)
                            run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)
                        except Exception as e:
                            logger.warning(f"docx 页脚设置失败: {e}")
                    out = io.BytesIO()
                    doc.save(out)
                    return out.getvalue()

                final_bytes = await asyncio.to_thread(_post_process, rendered_bytes)

                # ---- 3. 落盘 ----
                report_dir = settings.REPORT_DIR
                os.makedirs(report_dir, exist_ok=True)
                safe_name = (session_id or uuid.uuid4().hex)
                out_path = os.path.join(report_dir, f"{safe_name}.docx")
                with open(out_path, "wb") as f:
                    f.write(final_bytes)
                file_size = os.path.getsize(out_path)

                # ---- 4. 写入 AgentReportArtifact + 回填 session ----
                artifact_id = await self._persist_artifact(
                    template, out_path, filename, file_size, session_id, user_id
                )
                return {
                    "artifact_id": str(artifact_id),
                    "file_path": out_path,
                    "filename": filename,
                    "file_size": file_size,
                    "message": f"报告已生成：{filename}",
                }
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception as e:
            logger.warning(f"docx 报告渲染失败: {e}")
            return {"error": f"报告渲染失败: {e}"}

    @staticmethod
    async def _persist_artifact(
        template: AgentDocxTemplate,
        out_path: str,
        filename: str,
        file_size: int,
        session_id: Optional[str],
        user_id: Optional[str],
    ) -> uuid.UUID:
        """写入 AgentReportArtifact 记录并回填 AgentSession.report_artifact_id（独立 session）"""
        async with async_session_factory() as db:
            artifact = AgentReportArtifact(
                agent_session_id=uuid.UUID(session_id) if session_id else None,
                file_path=out_path,
                filename=filename,
                file_size=file_size,
                mime_type=DOCX_MIME,
                template_id=template.id,
                created_by=uuid.UUID(user_id) if user_id else None,
            )
            db.add(artifact)
            await db.commit()
            await db.refresh(artifact)
            if session_id:
                try:
                    s = await db.get(AgentSession, uuid.UUID(session_id))
                    if s:
                        s.report_artifact_id = artifact.id
                        await db.commit()
                except Exception as e:
                    logger.warning(f"回填 AgentSession.report_artifact_id 失败: {e}")
            return artifact.id


# 单例
docx_renderer = DocxRenderer()
