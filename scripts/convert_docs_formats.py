# -*- coding: utf-8 -*-
"""
将 docs/documents 下已生成、内容≥10000字的 Markdown 母本转换为多种二进制格式，
使测试文档集格式丰富，且全部为系统支持并可用于问答的格式（pdf/docx/xlsx/pptx）。
- docx: python-docx（段落 + 表格）
- pdf : reportlab（中文字体 + 表格）
- xlsx: openpyxl（把 Markdown 内容按行写入单元格，便于问答检索全文）
- pptx: python-pptx（把 Markdown 章节分页写入文本）
原 .md 母本保留。
"""
import os
import re

DOC_DIR = r"D:\trae-code-proj\rag-knowlg\docs\documents"

def hanzi_count(text: str) -> int:
    return sum(1 for c in text if "\u4e00" <= c <= "\u9fff")


def load_md(path: str) -> list:
    """返回 [(level, line_text)]，仅保留标题、正文行，剥除表格管道符保留文本。"""
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    out = []
    for raw in lines:
        line = raw.rstrip("\n")
        s = line.strip()
        if not s:
            continue
        if s.startswith("##"):
            out.append(("h", s.lstrip("#").strip()))
        elif s.startswith("#"):
            out.append(("t", s.lstrip("#").strip()))
        elif s.startswith(">") or s.startswith("---"):
            continue
        elif "|" in s:
            cells = [c.strip() for c in s.split("|") if c.strip()]
            out.append(("table", " | ".join(cells)) if cells else None)
        else:
            out.append(("p", s))
    return [x for x in out if x]


def to_docx(md_path: str, out_path: str) -> None:
    from docx import Document
    doc = Document()
    for kind, text in load_md(md_path):
        if kind in ("t", "h"):
            doc.add_heading(text, level=1 if kind == "t" else 2)
        elif kind == "table":
            doc.add_paragraph(text)
        else:
            doc.add_paragraph(text)
    doc.save(out_path)


def to_pdf(md_path: str, out_path: str) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    styles = getSampleStyleSheet()
    ptitle = styles["Title"]
    phead = styles["Heading2"]
    pbody = styles["BodyText"]
    pbody.fontName = "STSong-Light"
    phead.fontName = "STSong-Light"
    ptitle.fontName = "STSong-Light"

    def clean(t):
        return re.sub(r"[|`*#_]", "", t)

    doc = SimpleDocTemplate(out_path, pagesize=A4, topMargin=20 * mm, bottomMargin=20 * mm, leftMargin=18 * mm, rightMargin=18 * mm)
    story = []
    for kind, text in load_md(md_path):
        if kind == "t":
            story.append(Paragraph(clean(text), ptitle))
        elif kind == "h":
            story.append(Paragraph(clean(text), phead))
        else:
            story.append(Paragraph(clean(text), pbody))
        story.append(Spacer(1, 3))
    doc.build(story)


def to_xlsx(md_path: str, out_path: str) -> None:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "知识正文"
    row = 1
    for kind, text in load_md(md_path):
        ws.cell(row=row, column=1, value=text)
        row += 1
    wb.save(out_path)


def to_pptx(md_path: str, out_path: str) -> None:
    from pptx import Presentation
    from pptx.util import Pt
    prs = Presentation()
    title_width = Pt(16)
    body = Pt(11)
    for kind, text in load_md(md_path):
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = text[:60] if kind in ("t", "h") else "正文"
        tf = slide.placeholders[1].text_frame
        tf.text = text
    prs.save(out_path)


def main():
    items = sorted(p for p in os.listdir(DOC_DIR) if p.endswith(".md"))
    print(f"共 {len(items)} 份母本")

    # 分配：06、08 → docx；10、12、16 → pdf；05、07 → xlsx；14、15 → pptx；其余保留 md
    mapping = {
        "06-过程检验与巡检（IPQC）规范.md": ("docx", "06-过程检验与巡检（IPQC）规范.docx"),
        "08-设备预防性维护与TPM管理规程.md": ("docx", "08-设备预防性维护与TPM管理规程.docx"),
        "10-危险作业许可与作业安全管理规范.md": ("pdf", "10-危险作业许可与作业安全管理规范.pdf"),
        "12-职业健康与环境（EHS）及危化品管理规范.md": ("pdf", "12-职业健康与环境（EHS）及危化品管理规范.pdf"),
        "16-精益生产与现场管理规范.md": ("pdf", "16-精益生产与现场管理规范.pdf"),
        "05-来料检验（IQC）标准.md": ("xlsx", "05-来料检验（IQC）标准.xlsx"),
        "07-成品出厂检验（OQC）与可靠性试验规范.md": ("xlsx", "07-成品出厂检验（OQC）与可靠性试验规范.xlsx"),
        "14-原材料与成品仓储管理规范.md": ("pptx", "14-原材料与成品仓储管理规范.pptx"),
        "15-生产计划与物料控制（PMC）管理规程.md": ("pptx", "15-生产计划与物料控制（PMC）管理规程.pptx"),
    }

    for name, (fmt, out_name) in mapping.items():
        md_path = os.path.join(DOC_DIR, name)
        out_path = os.path.join(DOC_DIR, out_name)
        src = open(md_path, encoding="utf-8").read()
        if hanzi_count(src) < 10000:
            print(f"[跳过] {name} 字数不足 (hanzi={hanzi_count(src)})")
            continue
        try:
            if fmt == "docx":
                to_docx(md_path, out_path)
            elif fmt == "pdf":
                to_pdf(md_path, out_path)
            elif fmt == "xlsx":
                to_xlsx(md_path, out_path)
            elif fmt == "pptx":
                to_pptx(md_path, out_path)
            print(f"[OK] {name} -> {out_name} ({fmt})")
        except Exception as e:
            print(f"[FAIL] {name} -> {out_name}: {e}")

    print("完成")


if __name__ == "__main__":
    main()