"""M5: 输出侧防护——密级输出安全工具（密级隔离安全加固工程 Phase 2）

纯函数集合（便于单测），chat.py / generator.py 接入：
- secret 片段判定 / 计数（语义缓存写回跳过、组合攻击计数）
- 会话级组合攻击计数器（Redis INCRBY + TTL，首次设置过期时间）
- 输出侧敏感重叠检测（字符级 n-gram 重叠率）
- prompt context 密级标注（[密级:xxx]）

不依赖重库；Redis 操作用 async 参数传入，测试可 mock。
"""
from app.core.config import settings

SECRET_CLASSIFICATION = "secret"

# 会话级组合攻击计数器 TTL（秒，30 分钟）
SECRET_HITS_TTL = 30 * 60


# ==================== secret 片段判定 / 计数 ====================


def count_secret_hits(results: list[dict]) -> int:
    """统计检索结果集中 classification == "secret" 的片段数"""
    if not results:
        return 0
    return sum(1 for r in results if (r.get("classification") or "") == SECRET_CLASSIFICATION)


def has_secret_results(results: list[dict]) -> bool:
    """检索结果集是否含 secret 片段（用于语义缓存写回跳过判定）"""
    return count_secret_hits(results) > 0


def should_skip_semantic_cache(results: list[dict]) -> bool:
    """secret 命中 → 该次问答跳过语义缓存写入（命中读取不受影响）"""
    return has_secret_results(results)


# ==================== 会话级组合攻击计数器 ====================


def secret_hits_key(session_id: str) -> str:
    """Redis key：会话 secret 命中计数"""
    return f"session:secret_hits:{session_id}"


def attack_alerted_key(session_id: str) -> str:
    """Redis key：会话组合攻击审计告警标记（只告警一次）"""
    return f"session:secret_attack_alerted:{session_id}"


def is_combination_attack_exceeded(total_hits: int) -> bool:
    """组合攻击阈值判定：累计 secret 命中数超过 COMBINATION_ATTACK_LIMIT"""
    return total_hits > settings.COMBINATION_ATTACK_LIMIT


async def bump_secret_hits(redis, session_id: str, incr: int, ttl: int = SECRET_HITS_TTL) -> int:
    """累计会话 secret 命中数（INCRBY，首次设置 TTL），返回累计值

    - 首次写入（incrby 返回 == incr）时设置 30min 过期，保证窗口滑动
    - Redis 异常上抛，由调用方按防护降级处理（不阻断主流程）
    """
    if incr <= 0:
        return 0
    key = secret_hits_key(session_id)
    total = await redis.incrby(key, incr)
    if total == incr:
        # 首次写入：设置过期时间（key 不存在或此前已归零）
        await redis.expire(key, ttl)
    return int(total)


# ==================== 输出侧敏感重叠检测 ====================


def _char_ngrams(text: str, n: int = 3) -> set[str]:
    """字符级 n-gram 集合（去空白；不足 n 字符退化为整段）"""
    compact = "".join(text.split())
    if not compact:
        return set()
    if len(compact) < n:
        return {compact}
    return {compact[i:i + n] for i in range(len(compact) - n + 1)}


def leak_overlap_ratio(output: str, secret_contents: list[str]) -> float:
    """输出文本与 secret 片段的重叠率（0~1）

    简单实现：字符级 3-gram，对每个 secret 片段计算
    「输出 gram 中命中 secret gram 的比例」并取最大值——
    反映输出有多大比例在复述 secret 原文（对"长片段+短输出"场景更敏感）。

    >= OUTPUT_LEAK_SIMILARITY 视为复述受保护内容，应拦截。
    """
    if not output or not secret_contents:
        return 0.0
    out_grams = _char_ngrams(output)
    if not out_grams:
        return 0.0
    best = 0.0
    for sec in secret_contents:
        sec_grams = _char_ngrams(sec or "")
        if not sec_grams:
            continue
        hit = len(out_grams & sec_grams) / len(out_grams)
        best = max(best, hit)
    return round(best, 4)


# ==================== prompt context 密级标注 ====================


def annotate_context_with_classification(
    context: list[dict],
    top_k: int,
    char_limit: int,
) -> str:
    """组装 context 文本：每段标注 [密级:xxx]（如 [密级:secret] 片段内容）

    保持既有 [参考文档 N (相关度: xx%)] 标签格式，追加密级标注，
    classification 缺失时按 internal 处理（与检索器兜底语义一致）。
    """
    if not context:
        return ""
    context_text = ""
    for i, doc in enumerate(context[:top_k]):
        relevance = doc.get("relevance_score")
        if relevance is not None:
            try:
                pct = int(float(relevance) * 100)
            except (TypeError, ValueError):
                pct = 0
            label = f"[参考文档 {i + 1} (相关度: {pct}%)]"
        else:
            label = f"[参考文档 {i + 1}]"
        classification = doc.get("classification") or "internal"
        content = (doc.get("content") or "")[:char_limit]
        context_text += f"\n{label}[密级:{classification}]: {content}\n"
    return context_text
