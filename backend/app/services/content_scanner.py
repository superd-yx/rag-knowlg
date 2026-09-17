"""内容安全前置扫描（Task 9 自动发布防污染治理）

在知识上传 / 导入入口对「内容文本」做轻量前置扫描，命中敏感项即拒绝或转人工复核，
防止恶意/误导内容未经人工闸直接落向量库。

扫描维度（均可通过 rules 覆盖阈值）：
- 敏感词    SENSITIVE_KEYWORDS：内置最小默认词表（贷款/博彩/赌博/诈骗等明显违规词）
- 乱码      GARBLED：内容含大量替换字符 \\ufffd 或非中/英/数字/可见符号占比过高
- 超短无效  too_short：去空白后 < MIN_LENGTH（10）字
- 疑似重复  duplicate：与同 KB 近期条目标题相似度 > 0.95（difflib.SequenceMatcher，
            默认不做库查询，由调用方传入候选标题列表才触发，见 check_duplicate）

接口：
    scan_content(text, rules=None) -> {"hits": [str], "rejected": bool}
    check_duplicate(title, candidates, threshold=0.95) -> bool | None

scan_content 为纯函数、同步、无 I/O：失败也不会抛异常（内部 try/except 兜底），
调用方即使扫描点接入不当也不会阻塞上传主线。rejected = bool(hits)。
"""
import difflib
import re
from typing import Sequence

# 最小默认敏感词表：明显违规/误导词，可按 KB 维度的 rules 覆盖扩展
SENSITIVE_KEYWORDS = [
    "贷款",
    "博彩",
    "赌博",
    "彩票",
    "刷单",
    "裸聊",
    "招嫖",
    "代开发票",
    "高利贷",
    "诈骗",
    "洗钱",
]

# 替换字符（UTF-8 解码失败/乱码标志）
GARBLED_CHAR = "\ufffd"

# 默认阈值
MIN_LENGTH = 10  # 去空白后的最少字数
GARBLE_RATIO = 0.5  # 非正常字符占比超过该值判定为乱码
DUPLICATE_THRESHOLD = 0.95  # 与候选标题相似度阈值


def _is_allowed_char(ch: str) -> bool:
    """是否为「正常」可见字符：中文 / 英文 / 数字 / 常见符号（GPOSC 可见字符）"""
    o = ord(ch)
    if o == 0xFFFD:  # 替换字符 → 非法（乱码）
        return False
    if 0x20 <= o <= 0x7E:  # ASCII 可见字符
        return True
    if 0x4E00 <= o <= 0x9FFF:  # CJK 统一表意文字
        return True
    if ch.isalnum():  # 其他字母/数字（含全角、扩展）
        return True
    return False


def _normalize(text: str) -> str:
    """去空白，用于长度与乱码判定"""
    return re.sub(r"\s", "", text)


def check_duplicate(
    title: str,
    candidates: Sequence[str] | None,
    threshold: float = DUPLICATE_THRESHOLD,
) -> bool | None:
    """判断标题是否与候选标题近似重复（difflib 相似度 > threshold）

    默认 candidates 为 None → 不做库查询，返回 None（留接口）。
    调用方传入同 KB 近期条目标题列表即触发相似度比对。
    """
    if candidates is None:
        return None
    t = (title or "").strip()
    if not t:
        return False
    for cand in candidates:
        c = (cand or "").strip()
        if not c:
            continue
        if difflib.SequenceMatcher(None, t, c).ratio() > threshold:
            return True
    return False


def scan_content(
    text: str | bytes | None,
    rules: dict | None = None,
) -> dict:
    """对单段文本做内容安全扫描

    Args:
        text: 待扫描文本（bytes 先按 UTF-8 解码，失败按 errors='replace' 处理）
        rules: 可选覆盖 {sensitive_keywords, min_length, garble_ratio, duplicate_titles}

    Returns:
        {"hits": [str], "rejected": bool}
        hits 元素形如 "sensitive:贷款" / "too_short" / "garbled" / "duplicate"
    """
    rules = rules or {}
    keywords = rules.get("sensitive_keywords", SENSITIVE_KEYWORDS)
    min_len = int(rules.get("min_length", MIN_LENGTH))
    garble_ratio = float(rules.get("garble_ratio", GARBLE_RATIO))

    try:
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="replace")
        raw = text or ""
        if not isinstance(raw, str):
            raw = str(raw)

        hits: list[str] = []
        t = raw.strip()
        stripped = _normalize(t)

        # 1) 超短无效
        if len(stripped) < min_len:
            hits.append("too_short")

        # 2) 敏感词
        for kw in keywords:
            if kw and kw in t:
                hits.append(f"sensitive:{kw}")

        # 3) 乱码：替换字符占比高，或非正常可见字符占比高
        if stripped:
            length = len(stripped)
            repl_count = stripped.count(GARBLED_CHAR)
            if repl_count and repl_count / length >= min(garble_ratio, 0.9):
                hits.append("garbled")
            else:
                bad = sum(1 for ch in stripped if not _is_allowed_char(ch))
                if bad / length > garble_ratio:
                    hits.append("garbled")

        # 4) 疑似重复提交（内置不做库查询，依赖 rules.duplicate_titles）
        dup = check_duplicate(
            t,
            rules.get("duplicate_titles"),
            threshold=rules.get("duplicate_threshold", DUPLICATE_THRESHOLD),
        )
        if dup is True:
            hits.append("duplicate")

        return {"hits": list(dict.fromkeys(hits)), "rejected": bool(hits)}
    except Exception:  # noqa: BLE001 扫描失败不回抛，避免阻塞上传主线
        return {"hits": [], "rejected": False}