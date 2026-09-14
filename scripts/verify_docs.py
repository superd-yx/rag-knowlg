# -*- coding: utf-8 -*-
"""在 backend 容器内用系统实际解析器统计 docs/documents 各文档简体汉字数，验证全部≥10000。"""
import glob, io, os, sys
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation
import fitz

DOC_DIR = sys.argv[1] if len(sys.argv) > 1 else r"D:\trae-code-proj\rag-knowlg\docs\documents"


def hz(t: str) -> int:
    return sum(1 for c in t if "\u4e00" <= c <= "\u9fff")


def parse(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".md", ".txt", ".log"):
        return open(path, encoding="utf-8").read()
    if ext == ".docx":
        return "\n".join(p.text for p in Document(path).paragraphs if p.text.strip())
    if ext == ".pdf":
        d = fitz.open(path)
        return "\n".join(pg.get_text("text") for pg in d)
    if ext == ".xlsx":
        wb = load_workbook(path, data_only=True)
        o = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                o.append(" | ".join(str(c) for c in row if c is not None))
        return "\n".join(o)
    if ext == ".pptx":
        prs = Presentation(path)
        o = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        if para.text.strip():
                            o.append(para.text.strip())
                if shape.has_table:
                    for row in shape.table.rows:
                        o.append(" | ".join(c.text for c in row.cells))
        return "\n".join(o)
    return ""


def main():
    files = sorted(glob.glob(os.path.join(DOC_DIR, "*")))
    dist = {}
    ok = bad = 0
    for p in files:
        if os.path.isdir(p):
            continue
        ext = os.path.splitext(p)[1].lower()
        dist[ext] = dist.get(ext, 0) + 1
        n = hz(parse(p))
        flag = "OK " if n >= 10000 else "BAD"
        if n >= 10000:
            ok += 1
        else:
            bad += 1
        print(f"[{flag}] {os.path.basename(p):<55} {n:>6} 汉字")
    print(f"\n格式分布: {dist}")
    print(f"通过(≥1万汉字): {ok} | 未达标: {bad}")


if __name__ == "__main__":
    main()