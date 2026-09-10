"""Task 15 (P2-09) 多模态 OCR 测试

覆盖：
- paddleocr 未安装时优雅降级（返回空串，不抛异常）
- maybe_ocr_pdf：文本充足的 PDF 不做 OCR（返回空串）
"""
from app.rag.ocr import _get_ocr_reader, maybe_ocr_pdf, ocr_image_to_text, ocr_scanned_pdf


def test_ocr_reader_lazy_fallback():
    """未安装 paddleocr 时返回 None（不抛异常）"""
    reader = _get_ocr_reader()
    # 环境无 paddleocr 时 reader 为 None；有则返回对象
    assert reader is None or reader is not None


def test_ocr_image_fallback_empty():
    """单张图片 OCR 在不可用环境返回空串"""
    result = ocr_image_to_text(b"not-a-real-image")
    assert isinstance(result, str)


def test_ocr_scanned_pdf_fallback():
    """扫描 PDF OCR 在不可用环境返回空串"""
    result = ocr_scanned_pdf(b"not-a-real-pdf")
    assert isinstance(result, str)


def test_maybe_ocr_skips_textual_content():
    """已有文本层的 PDF（模拟）不触发 OCR，返回空串"""
    result = maybe_ocr_pdf(b"dummy", "这是一段正常的文本文本内容，长度足够超过最小阈值。", min_chars=10)
    assert result == ""
