"""rag/generator.py 单元测试

覆盖：
- _build_prompt 包含检索上下文 + 历史对话
- _build_prompt 在 context 为空时仍能构建兜底 prompt
- _fallback_response 空 context 返回提示语
- _fallback_response 有 context 返回首条文档内容
"""
import time

import pytest

from app.rag.generator import ResponseGenerator


@pytest.fixture
def generator_instance():
    """构造 ResponseGenerator 实例（_llm 可能因测试环境未配置 api_key 为 None）

    同时预填充 prompt_manager 缓存，避免单测访问真实 DB。
    """
    from app.core.prompt_manager import prompt_manager, DEFAULT_PROMPTS
    for key, tpl in DEFAULT_PROMPTS.items():
        prompt_manager._cache[key] = (tpl, time.time())
    return ResponseGenerator()


async def test_build_prompt_contains_context(generator_instance):
    """prompt 包含参考文档内容 + 用户问题"""
    context = [
        {"content": "Python 是一种解释型编程语言", "relevance_score": 0.95},
        {"content": "支持面向对象编程", "relevance_score": 0.80},
    ]
    prompt = await generator_instance._build_prompt("什么是 Python", context)
    # 包含参考文档
    assert "Python 是一种解释型编程语言" in prompt
    # 包含相关度标注
    assert "相关度" in prompt
    # 包含用户问题
    assert "什么是 Python" in prompt


async def test_build_prompt_contains_history(generator_instance):
    """prompt 包含历史对话最后 3 条"""
    context = [{"content": "测试内容", "relevance_score": 0.9}]
    history = [
        {"role": "user", "content": "历史问题1"},
        {"role": "assistant", "content": "历史回答1"},
        {"role": "user", "content": "历史问题2"},
        {"role": "assistant", "content": "历史回答2"},
        {"role": "user", "content": "最新问题"},
    ]
    prompt = await generator_instance._build_prompt("当前问题", context, history)
    # 历史最后 3 条应被包含
    assert "历史问题2" in prompt
    assert "历史回答2" in prompt
    assert "最新问题" in prompt
    # 历史第 1 条应被截断（只保留最后 3 条）
    assert "历史问题1" not in prompt


async def test_build_prompt_empty_context(generator_instance):
    """空 context 也能构建 prompt（不抛异常）"""
    prompt = await generator_instance._build_prompt("测试问题", [])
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


async def test_build_prompt_respects_top_k_limit(generator_instance, monkeypatch):
    """prompt 只注入 token 预算内的文档，超预算的低相关文档被裁剪

    [Task 7] 固定 3/5/7 条 + 固定字符截断改为按 LLM 上下文 token 预算注入。
    """
    from app.core.config import settings
    # 每条 "文档内容 N" 6 字符 → 估算 4 token；预算 8 token 仅够前 2 条
    monkeypatch.setattr(settings, "RAG_CONTEXT_TOKEN_BUDGET", 8)
    # 构造 5 条 context
    context = [
        {"content": f"文档内容 {i}", "relevance_score": 0.9 - i * 0.1}
        for i in range(5)
    ]
    prompt = await generator_instance._build_prompt("测试", context)
    # 预算内的高相关文档应注入
    assert "文档内容 0" in prompt
    assert "文档内容 1" in prompt
    # 超出预算的低相关文档不应注入
    # （用"文档内容"前缀避免与"[参考文档 N]"标签子串冲突）
    assert "文档内容 2" not in prompt
    assert "文档内容 3" not in prompt
    assert "文档内容 4" not in prompt


# ============================================================
# 问题 7 修复测试：prompt 强化新问题指令 + 附件优先级
# ============================================================

async def test_prompt_emphasizes_new_question_with_history(generator_instance):
    """有历史对话时 prompt 含"新问题"指令和"不要复述"警告

    修复背景：小模型在历史上下文中看到答案时倾向于复述，
    prompt 需明确强调回答新问题、禁止复述历史答案。
    """
    context = [{"content": "参考文档内容", "relevance_score": 0.9}]
    history = [
        {"role": "user", "content": "租赁期限是多久"},
        {"role": "assistant", "content": "租赁期限为12个月"},
    ]
    prompt = await generator_instance._build_prompt("设备租赁合同条款有哪些", context, history)
    # 应包含"新问题"标注
    assert "新问题" in prompt
    # 应包含"不要复述"指令
    assert "不要复述" in prompt
    # 用户问题应被标注
    assert "设备租赁合同条款有哪些" in prompt


async def test_prompt_no_history_no_restate_warning(generator_instance):
    """无历史对话时不追加"不要复述"指令（首轮对话无需此指令）"""
    context = [{"content": "参考文档内容", "relevance_score": 0.9}]
    prompt = await generator_instance._build_prompt("测试问题", context, history=None)
    # 无历史时不应有"不要复述"指令
    assert "不要复述" not in prompt
    # 但仍应有"新问题"标注（统一指令）
    assert "新问题" in prompt


async def test_prompt_attachment_section_prioritized(generator_instance):
    """附件段标注"主要参考来源"，且在截断安全位置上比参考文档更靠近 prompt 尾部

    修复背景：附件是用户主动上传，意图更明确，应作为主要参考来源。
    位置要求：实测确认 Ollama 在 prompt 超出 num_ctx 时从**开头**截断、保留尾部，
    因此附件段被刻意排在「参考文档」静态标题之后、「用户【新问题】」之前——
    相比参考文档更靠近 prompt 尾部，从头截断时更晚被丢弃（截断安全）。
    """
    context = [{"content": "RAG检索结果", "relevance_score": 0.85}]
    attachments = ["附件内容：合同条款明细"]
    prompt = await generator_instance._build_prompt("合同条款", context, attachments=attachments)
    # 附件段应标注"主要参考来源"
    assert "主要参考来源" in prompt
    assert "附件内容" in prompt
    # 位置断言：附件段位于「参考文档」静态标题之后、「用户【新问题】」之前
    doc_pos = prompt.find("参考文档")
    att_pos = prompt.find("主要参考来源")
    question_pos = prompt.find("用户【新问题】")
    assert att_pos != -1 and doc_pos != -1 and question_pos != -1
    assert doc_pos < att_pos, "附件段应在参考文档之后（更靠近 prompt 尾部，截断时更晚丢弃）"
    assert att_pos < question_pos, "附件段应在用户【新问题】之前"


async def test_prompt_attachment_emphasizes_priority_instruction(generator_instance):
    """附件场景下指令含"优先从用户上传附件"作答"""
    context = [{"content": "RAG结果", "relevance_score": 0.8}]
    attachments = ["附件文本"]
    prompt = await generator_instance._build_prompt("问题", context, attachments=attachments)
    assert "优先" in prompt
    assert "用户上传附件" in prompt


async def test_prompt_history_section_warns_no_restate(generator_instance):
    """历史对话段标题含"仅供参考，不要复述其中答案"提示"""
    context = [{"content": "内容", "relevance_score": 0.9}]
    history = [{"role": "user", "content": "旧问题"}]
    prompt = await generator_instance._build_prompt("新问题", context, history)
    assert "仅供参考" in prompt
    assert "不要复述" in prompt
