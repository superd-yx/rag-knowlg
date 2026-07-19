"""rag/generator.py 单元测试

覆盖：
- _build_prompt 包含检索上下文 + 历史对话
- _build_prompt 在 context 为空时仍能构建兜底 prompt
- _fallback_response 空 context 返回提示语
- _fallback_response 有 context 返回首条文档内容
"""
import pytest

from app.rag.generator import ResponseGenerator


@pytest.fixture
def generator_instance():
    """构造 ResponseGenerator 实例（_llm 可能因测试环境未配置 api_key 为 None）"""
    return ResponseGenerator()


def test_build_prompt_contains_context(generator_instance):
    """prompt 包含参考文档内容 + 用户问题"""
    context = [
        {"content": "Python 是一种解释型编程语言", "relevance_score": 0.95},
        {"content": "支持面向对象编程", "relevance_score": 0.80},
    ]
    prompt = generator_instance._build_prompt("什么是 Python", context)
    # 包含参考文档
    assert "Python 是一种解释型编程语言" in prompt
    # 包含相关度标注
    assert "相关度" in prompt
    # 包含用户问题
    assert "什么是 Python" in prompt


def test_build_prompt_contains_history(generator_instance):
    """prompt 包含历史对话最后 3 条"""
    context = [{"content": "测试内容", "relevance_score": 0.9}]
    history = [
        {"role": "user", "content": "历史问题1"},
        {"role": "assistant", "content": "历史回答1"},
        {"role": "user", "content": "历史问题2"},
        {"role": "assistant", "content": "历史回答2"},
        {"role": "user", "content": "最新问题"},
    ]
    prompt = generator_instance._build_prompt("当前问题", context, history)
    # 历史最后 3 条应被包含
    assert "历史问题2" in prompt
    assert "历史回答2" in prompt
    assert "最新问题" in prompt
    # 历史第 1 条应被截断（只保留最后 3 条）
    assert "历史问题1" not in prompt


def test_build_prompt_empty_context(generator_instance):
    """空 context 也能构建 prompt（不抛异常）"""
    prompt = generator_instance._build_prompt("测试问题", [])
    assert "测试问题" in prompt
    # 不应包含参考文档标注
    assert "参考文档 1" not in prompt


def test_fallback_response_empty_context(generator_instance):
    """空 context 兜底回复为提示语"""
    resp = generator_instance._fallback_response("任意问题", [])
    assert "暂时没有找到" in resp or "未找到" in resp


def test_fallback_response_with_context(generator_instance):
    """有 context 兜底回复包含首条文档内容"""
    context = [
        {"content": "这是首条文档的内容"},
        {"content": "这是第二条文档的内容"},
    ]
    resp = generator_instance._fallback_response("测试问题", context)
    # 应包含首条文档内容
    assert "这是首条文档的内容" in resp
    # 不应包含第二条文档内容（避免兜底回复过长）
    assert "这是第二条文档的内容" not in resp


def test_build_prompt_respects_top_k_limit(generator_instance):
    """prompt 只保留 RAG_FINAL_TOP_K 条参考文档（默认 3）"""
    # 构造 5 条 context
    context = [
        {"content": f"文档 {i}", "relevance_score": 0.9 - i * 0.1}
        for i in range(5)
    ]
    prompt = generator_instance._build_prompt("测试", context)
    # 应包含前 3 条文档
    assert "文档 0" in prompt
    assert "文档 1" in prompt
    assert "文档 2" in prompt
    # 不应包含第 4/5 条
    assert "文档 3" not in prompt
    assert "文档 4" not in prompt
