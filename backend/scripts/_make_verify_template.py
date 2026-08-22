# -*- coding: utf-8 -*-
"""生成前台验证用 Word 模板 agent_report_verify.docx
全部由数据源输出驱动：{{ row_count }} + {%tr %} 表格行循环 + {%p %} 段落循环，匹配 postgres 查询列。"""
from io import BytesIO
from docx import Document
from docx.shared import Pt, RGBColor, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docxtpl import DocxTemplate
from app.rag.docx_renderer import _jinja_env
import os

doc = Document()
for s in doc.sections:
    s.top_margin = Cm(2.5); s.bottom_margin = Cm(2.5)
    s.left_margin = Cm(2.5); s.right_margin = Cm(2.5)

# 封面标题（静态，避免依赖数据源外字段）
title = doc.add_paragraph(); title.alignment = WD_ALIGN_PARAGRAPH.CENTER
tr = title.add_run("设备数据报告"); tr.font.size = Pt(22); tr.bold = True
sub = doc.add_paragraph(); sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
sr = sub.add_run("数据源共 {{ row_count }} 条记录"); sr.font.size = Pt(11); sr.font.color.rgb = RGBColor(0x66,0x66,0x66)
doc.add_paragraph()

# 一、逐条概览（{%p %} 段落循环，open/close 各自独占段落）
h1 = doc.add_paragraph(); r1 = h1.add_run("一、逐条概览"); r1.bold = True; r1.font.size = Pt(16)
doc.add_paragraph("{%p for r in rows %}")
bp = doc.add_paragraph(); brr = bp.add_run("●  "); brr.font.color.rgb = RGBColor(0x16,0x77,0xFF); bp.add_run("{{ r.display_name }}（{{ r.name }}）")
doc.add_paragraph("{%p endfor %}")

# 二、明细表（{%tr %} 表格行循环，open 行 / body 行 / close 行各自独占一行）
h2 = doc.add_paragraph(); r2 = h2.add_run("二、明细数据"); r2.bold = True; r2.font.size = Pt(16)
table = doc.add_table(rows=3, cols=3); table.style = "Light Grid Accent 1"
table.rows[0].cells[0].text = "显示名称"
table.rows[0].cells[1].text = "标识"
table.rows[0].cells[2].text = "状态"
table.rows[1].cells[0].text = "{%tr for r in rows %}"
table.rows[2].cells[0].text = "{{ r.display_name }}"
table.rows[2].cells[1].text = "{{ r.name }}"
table.rows[2].cells[2].text = "{{ r.status }}"
close_row = table.add_row(); close_row.cells[0].text = "{%tr endfor %}"

doc.add_paragraph()
note = doc.add_paragraph(); nr = note.add_run("本模板由 Agent docx 渲染自动生成，用于前台验证。")
nr.font.size = Pt(9); nr.font.color.rgb = RGBColor(0x99,0x99,0x99)

out = "/app/agent_report_verify.docx"
doc.save(out)
print("TEMPLATE_SAVED", os.path.getsize(out), "bytes")

# 自测：用与指定数据源输出一致的结构渲染
data = {"columns": ["name", "display_name", "status"], "row_count": 3, "rows": [
    {"name": "knowledge_agent", "display_name": "知识问答Agent", "status": "published"},
    {"name": "doc_analysis_agent", "display_name": "文档分析Agent", "status": "published"},
    {"name": "fault_diagnosis_agent", "display_name": "故障诊断Agent", "status": "published"},
]}
tpl = DocxTemplate(BytesIO(open(out, "rb").read()))
tpl.render(data, jinja_env=_jinja_env)
o = BytesIO(); tpl.save(o); o.seek(0)
d2 = Document(o)
text = "\n".join(p.text for p in d2.paragraphs)
assert "{{" not in text and "{%" not in text, "残留占位符"
assert "共 3 条记录" in text
assert "知识问答Agent" in text and "fault_diagnosis_agent" in text
cells = [c.text for t in d2.tables for r in t.rows for c in r.cells]
assert cells.count("published") == 3
print("SELF_VERIFY_OK")