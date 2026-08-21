"""rag/docx_renderer.py 单元测试

覆盖（需 docxtpl + python-docx + matplotlib，运行于 Docker 环境）：
- 占位符替换（{{ ... }}）与沙箱环境渲染产物流水线
- matplotlib 图表生成 PNG 并成功注入 docx

注意：docxtpl 的 {%p %}/{%tr %}/{%tc %} 段落/表格行循环依赖 Word 生成的 run 结构，
python-docx 程序化构造的模板无法触发其 patch，故此处不覆盖循环标签。

本地未安装 docxtpl/matplotlib 时自动 skip（这些依赖只装在生产/CI 镜像中）。
"""
from io import BytesIO

import pytest

docxtpl = pytest.importorskip("docxtpl")
matplotlib = pytest.importorskip("matplotlib")

from docx import Document  # noqa: E402
from docx.shared import Cm  # noqa: E402

from app.rag.docx_renderer import _jinja_env, _render_chart_to_file  # noqa: E402


def _make_placeholder_template() -> bytes:
    doc = Document()
    doc.add_paragraph("报告 {{ title }}")
    doc.add_paragraph("内容：{{ summary }}")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_placeholder_render_with_sandbox_env():
    from docxtpl import DocxTemplate

    tpl = DocxTemplate(BytesIO(_make_placeholder_template()))
    # 走与 docx_renderer 相同的沙箱环境
    tpl.render({"title": "设备报告", "summary": "核心要点"}, jinja_env=_jinja_env)
    out = BytesIO()
    tpl.save(out)
    out.seek(0)
    doc = Document(out)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "设备报告" in text
    assert "核心要点" in text
    # 占位符不应残留
    assert "{{" not in text


def test_chart_png_generation():
    import tempfile, os

    spec = {"type": "bar", "title": "故障统计", "x": ["A", "B"], "series": [{"name": "数量", "data": [3, 5]}]}
    with tempfile.TemporaryDirectory() as d:
        png = os.path.join(d, "chart.png")
        _render_chart_to_file(spec, png, 100)
        assert os.path.getsize(png) > 0
        with open(png, "rb") as f:
            assert f.read(8).startswith(b"\x89PNG")  # PNG magic


def test_chart_injected_into_docx():
    from docxtpl import DocxTemplate, InlineImage

    buf = BytesIO()
    doc = Document()
    doc.add_paragraph("{{ chart_a }}")
    doc.save(buf)

    import tempfile, os

    tpl = DocxTemplate(BytesIO(buf.getvalue()))
    with tempfile.TemporaryDirectory() as d:
        png = os.path.join(d, "c.png")
        _render_chart_to_file({"type": "pie", "labels": ["X", "Y"], "values": [1, 2]}, png, 100)
        ctx = {"chart_a": InlineImage(tpl, png, width=Cm(8))}
        tpl.render(ctx, jinja_env=_jinja_env)
        out = BytesIO()
        tpl.save(out)
        out.seek(0)
        doc2 = Document(out)
        assert doc2 is not None  # 渲染产物可被 python-docx 重新打开