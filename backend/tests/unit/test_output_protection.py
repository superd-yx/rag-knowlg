"""M5 输出侧防护 单测（密级隔离安全加固工程 Phase 2）

覆盖：
- 缓存写回跳过判定（has_secret_results / should_skip_semantic_cache / count_secret_hits）
- 组合攻击计数器（bump_secret_hits mock redis：首次设 TTL / 累计；阈值边界）
- 输出侧敏感重叠检测（leak_overlap_ratio：高重叠拦截 / 低重叠放行 / 空输入）
- prompt context 密级标注（annotate_context_with_classification：标注 / top_k / 截断 / 兜底）
"""
import pytest

from app.core.config import settings
from app.rag.retriever import HybridRetriever
from app.services import output_protection as op


def _results(*classifications: str) -> list[dict]:
    """构造检索结果集（按传入密级序列）"""
    return [
        {"chunk_id": f"c{i}", "content": f"片段内容{i}", "classification": c}
        for i, c in enumerate(classifications)
    ]


# ==================== 1. 缓存写回跳过判定 ====================


def test_has_secret_results_true_false():
    """含任一 secret 片段 → True；无 secret → False"""
    assert op.has_secret_results(_results("internal", "secret")) is True
    assert op.has_secret_results(_results("public", "internal", "confidential")) is False
    assert op.has_secret_results([]) is False
    # classification 缺失视为非 secret（与检索器兜底语义一致）
    assert op.has_secret_results([{"chunk_id": "x", "content": "y"}]) is False


def test_retriever_has_secret_results():
    """retriever 轻量方法行为一致（chat.py 判定入口）"""
    assert HybridRetriever.has_secret_results(_results("public", "secret")) is True
    assert HybridRetriever.has_secret_results(_results("public", "internal")) is False
    assert HybridRetriever.has_secret_results([]) is False


def test_should_skip_semantic_cache():
    """secret 命中 → 跳过语义缓存写入（命中读取不受影响）"""
    assert op.should_skip_semantic_cache(_results("secret")) is True
    assert op.should_skip_semantic_cache(_results("secret", "internal")) is True
    assert op.should_skip_semantic_cache(_results("public", "internal")) is False
    assert op.should_skip_semantic_cache([]) is False


def test_count_secret_hits():
    """统计 secret 片段数"""
    assert op.count_secret_hits(_results("internal", "secret", "secret")) == 2
    assert op.count_secret_hits(_results("public", "internal")) == 0
    assert op.count_secret_hits(None) == 0
    assert op.count_secret_hits([]) == 0


# ==================== 2. 组合攻击计数器 ====================


async def test_bump_secret_hits_first_write_sets_ttl(mock_redis):
    """首次累计：INCRBY 返回 == incr，需设置 30min 过期时间"""
    total = await op.bump_secret_hits(mock_redis, "sess-1", 3)
    assert total == 3
    key = op.secret_hits_key("sess-1")
    assert await mock_redis.get(key) == "3"
    ttl = await mock_redis.ttl(key)
    assert ttl > 0 and ttl <= op.SECRET_HITS_TTL


async def test_bump_secret_hits_accumulates_without_reexpire(mock_redis):
    """后续累计：仅累加，不重复设置过期时间"""
    await op.bump_secret_hits(mock_redis, "sess-1", 3)
    total = await op.bump_secret_hits(mock_redis, "sess-1", 4)
    assert total == 7
    assert await mock_redis.get(op.secret_hits_key("sess-1")) == "7"


async def test_bump_secret_hits_nonpositive_noop(mock_redis):
    """非正增量不写 Redis"""
    assert await op.bump_secret_hits(mock_redis, "sess-1", 0) == 0
    assert await op.bump_secret_hits(mock_redis, "sess-1", -1) == 0
    assert await mock_redis.exists(op.secret_hits_key("sess-1")) == 0


def test_combination_attack_threshold_boundary(monkeypatch):
    """阈值边界：累计 == LIMIT 不降级，> LIMIT 降级"""
    monkeypatch.setattr(settings, "COMBINATION_ATTACK_LIMIT", 10)
    assert op.is_combination_attack_exceeded(10) is False
    assert op.is_combination_attack_exceeded(11) is True
    assert op.is_combination_attack_exceeded(0) is False


async def test_combination_attack_end_to_end_counter(monkeypatch, mock_redis):
    """端到端：多轮 secret 命中累计跨过阈值（模拟 chat.py 计数主循环）"""
    monkeypatch.setattr(settings, "COMBINATION_ATTACK_LIMIT", 10)
    total = 0
    # 每轮命中 2 条 secret，共 6 轮 = 12 > 10
    for _ in range(6):
        total = await op.bump_secret_hits(mock_redis, "sess-2", 2)
    assert total == 12
    assert op.is_combination_attack_exceeded(total) is True


# ==================== 3. 输出侧敏感重叠检测 ====================


def test_leak_overlap_ratio_high_overlap_intercepts():
    """高重叠（完全复述 secret 原文）→ 达到拦截阈值"""
    secret = "绝密配方为A物质30克B物质50克在120度下混合30分钟"
    output = "绝密配方为A物质30克B物质50克在120度下混合30分钟"
    ratio = op.leak_overlap_ratio(output, [secret])
    assert ratio >= settings.OUTPUT_LEAK_SIMILARITY


def test_leak_overlap_ratio_partial_quote_intercepts():
    """部分复述（大面积引用原文）→ 仍达拦截阈值"""
    secret = "车间温度为25度，湿度60%，设备转速每分钟1200转，气压0.8兆帕"
    output = "根据资料，车间温度为25度，湿度60%，设备转速每分钟1200转"
    ratio = op.leak_overlap_ratio(output, [secret])
    assert ratio >= settings.OUTPUT_LEAK_SIMILARITY


def test_leak_overlap_ratio_low_overlap_passes():
    """低重叠（无关输出）→ 放行"""
    secret = "绝密配方为A物质30克B物质50克在120度下混合30分钟"
    output = "今天天气很好，适合户外运动，周末可以去爬山踏青。"
    assert op.leak_overlap_ratio(output, [secret]) < settings.OUTPUT_LEAK_SIMILARITY


def test_leak_overlap_ratio_multi_secret_takes_max():
    """多个 secret 片段取最大重叠率"""
    secret_a = "绝密配方为A物质30克B物质50克在120度下混合30分钟"
    secret_b = "安全生产规范要求操作人员必须佩戴防护手套和护目镜"
    output = "安全生产规范要求操作人员必须佩戴防护手套和护目镜"
    ratio = op.leak_overlap_ratio(output, [secret_a, secret_b])
    assert ratio >= settings.OUTPUT_LEAK_SIMILARITY


def test_leak_overlap_ratio_empty_inputs():
    """空输出 / 空 secret 列表 → 0（不拦截）"""
    assert op.leak_overlap_ratio("", ["secret内容"]) == 0.0
    assert op.leak_overlap_ratio("任意输出", []) == 0.0
    assert op.leak_overlap_ratio("任意输出", ["", None]) == 0.0


# ==================== 4. prompt context 密级标注 ====================


def test_annotate_context_with_classification():
    """每段标注 [密级:xxx]，保留既有参考文档标签"""
    docs = [
        {"content": "公开内容", "classification": "public", "relevance_score": 0.9},
        {"content": "内部内容", "classification": "internal"},
        {"content": "绝密内容", "classification": "secret", "relevance_score": 0.7},
    ]
    text = op.annotate_context_with_classification(docs, top_k=3, char_limit=1000)
    assert "[参考文档 1 ｜ 类型:正文 ｜ 相关度:90%][密级:public]: 公开内容" in text
    assert "[参考文档 2 ｜ 类型:正文][密级:internal]: 内部内容" in text
    assert "[参考文档 3 ｜ 类型:正文 ｜ 相关度:70%][密级:secret]: 绝密内容" in text


def test_annotate_context_includes_source_metadata():
    """来源元信息写入标签：标题/章节/类型；缺失字段整段省略；类型按 source_type 映射"""
    docs = [
        {
            "title": "设备参数表.xlsx",
            "section_path": "第3章 > 3.2 主轴参数",
            "source_type": "table",
            "content": "表格内容",
            "classification": "internal",
            "relevance_score": 0.81,
        },
        {
            "title": "工艺卡.docx",
            "source_type": "qa",
            "content": "问答内容",
            "classification": "public",
        },
        {"content": "无元信息内容", "classification": "public"},
    ]
    text = op.annotate_context_with_classification(docs, top_k=3, char_limit=1000)
    # 来源 + 章节 + 类型（表格）+ 相关度均标注
    assert (
        "[参考文档 1 ｜ 来源:设备参数表.xlsx ｜ 章节:第3章 > 3.2 主轴参数 ｜ 类型:表格 ｜ 相关度:81%]"
        "[密级:internal]: 表格内容"
    ) in text
    # 无 section_path：章节字段整段省略（不输出 None / 空占位）
    assert "[参考文档 2 ｜ 来源:工艺卡.docx ｜ 类型:问答对][密级:public]: 问答内容" in text
    # 元信息全缺失：仅保留编号 + 类型兜底"正文"
    assert "[参考文档 3 ｜ 类型:正文][密级:public]: 无元信息内容" in text



def test_annotate_context_respects_top_k():
    """top_k 截断：只标注前 N 段"""
    docs = [
        {"content": f"内容{i}", "classification": "internal"}
        for i in range(5)
    ]
    text = op.annotate_context_with_classification(docs, top_k=2, char_limit=100)
    assert "内容0" in text and "内容1" in text
    assert "内容2" not in text


def test_annotate_context_respects_char_limit():
    """char_limit 截断每条 content"""
    docs = [{"content": "长内容" * 500, "classification": "secret"}]
    text = op.annotate_context_with_classification(docs, top_k=1, char_limit=10)
    assert "长内容长内容" in text
    # 截断后 content 恰好 10 字符，12 字符的整串不应出现
    assert ("长内容" * 4) not in text


def test_annotate_context_default_internal_and_empty():
    """classification 缺失 → 按 internal 兜底；空列表 → 空串"""
    text = op.annotate_context_with_classification([{"content": "x"}], 1, 100)
    assert "[密级:internal]" in text
    assert op.annotate_context_with_classification([], 3, 100) == ""
