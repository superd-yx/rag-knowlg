"""
Task 15 (P2-09) 多模态 RAG：OCR / 扫描件识别

- ocr_scanned_pdf: 将扫描 PDF 逐页渲染为图像后 OCR 识别（PyMuPDF 渲染 + PaddleOCR 识别）
- ocr_image_to_text: 单张图片 OCR（PaddleOCR，CPU 可跑）
- 优雅降级：paddleocr 未安装/失败时返回空串，不抛异常（上游保留占位文本）

依赖（可选，懒加载）：paddleocr 需在镜像/环境中额外安装
  pip install paddleocr paddlepaddle
"""
from __future__ import annotations

import io

from app.core.logging import logger

# 单张图片 OCR 输出字符数下限（低于视为识别失败）
_MIN_OCR_CHARS = 8


def _get_ocr_reader():
    """懒加载 PaddleOCR（未安装/导入失败返回 None）"""
    try:
        from paddleocr import PaddleOCR

        return PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ocr] PaddleOCR 不可用，扫描件将保留占位文本: {e}")
        return None


def ocr_image_to_text(image_bytes: bytes) -> str:
    """单张图片 OCR → 文本（失败返回空串）"""
    reader = _get_ocr_reader()
    if reader is None:
        return ""
    try:
        result = reader.ocr(image_bytes, cls=True)
        lines = []
        for page in result or []:
            for item in page or []:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    txt = item[1][0] if isinstance(item[1], (list, tuple)) else ""
                    if txt:
                        lines.append(str(txt))
        text = "\n".join(lines)
        return text if len(text.strip()) >= _MIN_OCR_CHARS else ""
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ocr] 图片 OCR 失败: {e}")
        return ""


def ocr_scanned_pdf(pdf_bytes: bytes, max_pages: int = 50) -> str:
    """扫描 PDF → 逐页渲染图像 → OCR 文本（失败/无 OCR 环境返回空串）"""
    reader = _get_ocr_reader()
    if reader is None:
        return ""
    try:
        import fitz

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        parts = []
        total = min(len(doc), max_pages)
        for i, page in enumerate(doc):
            # 已有文本层的页面跳过 OCR（避免重复）
            if page.get_text("text").strip():
                continue
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), dpi=200)
            img_bytes = pix.tobytes("png")
            ocr_text = ocr_image_to_text(img_bytes)
            if ocr_text:
                parts.append(f"[第{i + 1}页 OCR]\n{ocr_text}")
        doc.close()
        return "\n\n".join(parts)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ocr] 扫描 PDF OCR 失败: {e}")
        return ""


def maybe_ocr_pdf(pdf_bytes: bytes, existing_text: str, min_chars: int = 40) -> str:
    """解析 PDF 后调用：若文本过少（疑似扫描件）则尝试 OCR 补全。

    返回 OCR 文本（供调用方拼接）；OCR 不可用时返回空串（保留原占位）。
    """
    if len(existing_text.strip()) >= min_chars:
        return ""
    try:
        return ocr_scanned_pdf(pdf_bytes)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ocr] 扫描件 OCR 补全失败: {e}")
        return ""


# ==================== v12 B-1: 表格图片结构化 ====================

def image_table_to_markdown(image_bytes: bytes) -> str:
    """表格图片 → Markdown 表格（v12 B-1）

    用 PaddleOCR 带框结果（result[0] = [box, (text, score)]）按 y 聚类成行、
    按 x 排序成列，组出 | 分隔的 Markdown 表格；失败/无 OCR 环境返回空串。

    说明：PaddleOCR 无表格结构模型，本实现为"行聚类 + 列排序"的启发式，
    可还原无合并单元格的规整表格；复杂表格（合并行/列）由 B-2 VLM 兜底。
    """
    reader = _get_ocr_reader()
    if reader is None:
        return ""
    try:
        result = reader.ocr(image_bytes, cls=True)
        # PaddleOCR v2: result = [[ [box, (text, score)], ... ]]（单页）
        items: list[tuple[float, float, str]] = []  # (cx, cy, text)
        for page in result or []:
            for entry in page or []:
                if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                    continue
                box, txt_info = entry[0], entry[1]
                txt = txt_info[0] if isinstance(txt_info, (list, tuple)) else ""
                if not txt:
                    continue
                try:
                    xs = [p[0] for p in box]
                    ys = [p[1] for p in box]
                    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
                except (TypeError, KeyError, ZeroDivisionError):
                    continue
                items.append((cx, cy, str(txt).strip()))
        if len(items) < 2:
            return ""

        # 按 y 聚类成行（行内允许 ±2 倍行高偏差）
        sorted_items = sorted(items, key=lambda it: it[1])
        rows: list[list[tuple[float, str]]] = []  # 每行 [(cx, text)]
        cur_row: list[tuple[float, str]] = []
        last_cy: float | None = None
        for cx, cy, txt in sorted_items:
            if last_cy is None or abs(cy - last_cy) <= 0.6 * max(1.0, abs(last_cy) * 0.1) + 2.0:
                cur_row.append((cx, txt))
            else:
                rows.append(cur_row)
                cur_row = [(cx, txt)]
            last_cy = cy
        if cur_row:
            rows.append(cur_row)

        if len(rows) < 2:
            return ""

        # 每行按 x 排序成列，统一宽度
        col_count = max(len(r) for r in rows)
        grid: list[list[str]] = []
        for r in rows:
            r_sorted = sorted(r, key=lambda it: it[0])
            cells = [t for _, t in r_sorted]
            cells += [""] * (col_count - len(cells))
            grid.append(cells)

        md_lines = ["| " + " | ".join(grid[0]) + " |"]
        md_lines.append("| " + " | ".join(["---"] * col_count) + " |")
        for row in grid[1:]:
            md_lines.append("| " + " | ".join(row) + " |")
        return "\n".join(md_lines)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ocr] 表格图片结构化失败: {e}")
        return ""
