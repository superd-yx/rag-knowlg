"""content_scanner 内容安全前置扫描单元测试（Task 9 自动发布防污染）

覆盖：敏感词 / 乱码 / 超短无效 / 正常内容放行 / bytes 输入 / 疑似重复 helper / 异常兜底。
"""
from app.services.content_scanner import (
    GARBLED_CHAR,
    MIN_LENGTH,
    SENSITIVE_KEYWORDS,
    check_duplicate,
    scan_content,
    _is_allowed_char,
)


def _gb(n=6):
    """构造 n 个替换字符组成的乱码串"""
    return GARBLED_CHAR * n


# ==================== 正常内容放行 ====================

def test_normal_zh_content_not_rejected():
    """正常中文正文（含英数符号）不命中"""
    res = scan_content("这是一段完全正常的文档内容，包含中文和 English12389。")
    assert res["rejected"] is False
    assert res["hits"] == []


def test_empty_short_content_rejected_as_too_short():
    """空白/过短内容命中 too_short"""
    assert "too_short" in scan_content("   ")["hits"]
    assert "too_short" in scan_content("简短的坏")["hits"]


# ==================== 敏感词 ====================

def test_sensitive_keyword_rejects():
    """内置默认词表含违规词（贷款/博彩/赌博/诈骗），命中则 rejected"""
    assert "贷款" in SENSITIVE_KEYWORDS
    assert "博彩" in SENSITIVE_KEYWORDS
    res = scan_content(f"这里出现了{'贷款'}，还有关于{'赌博'}的内容" + "正常正文补充" * 3)
    assert res["rejected"] is True
    assert any(h.startswith("sensitive:") for h in res["hits"])
    assert any("贷款" in h for h in res["hits"])


def test_custom_sensitive_keywords_override():
    """可按规则覆盖自定义词表"""
    res = scan_content("正常内容不敏感" * 3, rules={"sensitive_keywords": ["敏感词XYZ"]})
    assert res["rejected"] is False
    res2 = scan_content("出现敏感词XYZ" + "正常内容" * 4, rules={"sensitive_keywords": ["敏感词XYZ"]})
    assert res2["rejected"] is True


# ==================== 乱码 ====================

def test_garbled_replacement_chars_rejected():
    """大量替换字符串命中 garbled"""
    res = scan_content(_gb(8))
    assert "garbled" in res["hits"]
    assert res["rejected"] is True


def test_mostly_unreadable_chars_rejected():
    """非中英数可见字符占比过高命中 garbled"""
    res = scan_content("乱码" + _gb(6))  # 替换字符占多数
    assert "garbled" in res["hits"]


def test_low_ratio_garbled_not_rejected():
    """少量替换字符不判定为乱码"""
    res = scan_content("正常正常正常" + _gb(1) + "继续正常" * 4)
    assert "garbled" not in res["hits"]


# ==================== 疑似重复 helper ====================

def test_check_duplicate_helper():
    """difflib 相似度 > 阈值判定重复；无候选时不查库返回 None"""
    assert check_duplicate("如何配置网关", ["如何配置网关"]) is True
    assert check_duplicate("如何配置网关", ["股市行情分析"]) is False
    assert check_duplicate("标题", None) is None  # 不做库查询 → 留接口


# ==================== 异常兜底 ====================

def test_scan_never_raises_on_bad_input():
    """坏输入（None/奇异对象）不抛异常，返回结构稳定的 dict"""
    assert isinstance(scan_content(None), dict)
    assert "rejected" in scan_content(None) and "hits" in scan_content(None)
    # 空/None 视为超短无效 → 命中 too_short（not 抛异常）
    assert "too_short" in scan_content(None)["hits"]
    assert isinstance(scan_content(object()), dict)
    assert "rejected" in scan_content(object())


def test_bytes_input_decoded():
    """bytes 输入按 UTF-8 解码后扫描"""
    res = scan_content("正常字节内容正常字节内容".encode("utf-8"))
    assert res["rejected"] is False
    res2 = scan_content(("博彩" + "正常内容" * 4).encode("utf-8"))
    assert res2["rejected"] is True


def test_is_allowed_char_basics():
    """字符白名单：中英数字放行，替换字符不放行"""
    assert _is_allowed_char("中")
    assert _is_allowed_char("A")
    assert _is_allowed_char("1")
    assert not _is_allowed_char(GARBLED_CHAR)