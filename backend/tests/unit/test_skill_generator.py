"""skill_generator 单元测试：需求 → 技能草稿的规范化与兜底"""
import json

import pytest

from app.rag import skill_generator as sg


class TestCleanSkillName:
    def test_chinese_name(self):
        assert sg._clean_skill_name("设备维护报告") == "设备维护报告"

    def test_digit_leading(self):
        name = sg._clean_skill_name("123报告")
        assert not name[0].isdigit()

    def test_illegal_chars(self):
        name = sg._clean_skill_name("工单 整理/报告!")
        assert " " not in name and "/" not in name and "!" not in name

    def test_empty_fallback(self):
        assert sg._clean_skill_name("") == "ai_skill"

    def test_over_length(self):
        name = sg._clean_skill_name("很" * 100)
        assert len(name) <= 50


class TestNormalizeSkillDraft:
    def test_valid_draft(self):
        raw = {
            "display_name": "设备维护报告",
            "description": "生成设备维护报告",
            "category": "document_processing",
            "prompt_config": {
                "role": "报告专家",
                "task": "生成设备维护报告",
                "output_format": "markdown",
                "constraints": ["不超过500字", "禁止编造"],
                "input_params": [
                    {"name": "device", "label": "设备", "type": "text",
                     "required": True, "description": "设备名"}
                ],
                "execution_steps": [
                    {"step_no": "1", "name": "收集工单", "action": "汇总维护工单"},
                    {"step_no": "2", "name": "生成报告", "action": "输出报告"},
                ],
                "output_spec": {"format": "markdown",
                                "required_fields": ["summary", "cost"],
                                "template": "## {{ summary }}"},
                "follow_up": {"mandatory_actions": ["人工复核后发布"]},
            },
        }
        draft = sg._normalize_skill_draft(raw, "需求")
        assert draft["skill_name"] == "设备维护报告"
        assert draft["category"] == "document_processing"
        assert draft["icon"] == "FileTextOutlined"
        assert draft["prompt_config"]["output_format"] == "markdown"
        assert len(draft["prompt_config"]["execution_steps"]) == 2
        assert draft["prompt_config"]["execution_steps"][0]["step_no"] == "1"
        assert draft["parameter_schema"]["device"]["required"] is True
        assert draft["enable_rag"] is True
        assert draft["enable_attachment"] is True

    def test_category_fallback(self):
        raw = {"display_name": "x", "category": "unknown_cat",
               "prompt_config": {"task": "t"}}
        draft = sg._normalize_skill_draft(raw, "r")
        assert draft["category"] == "other"
        assert draft["icon"] == "ToolOutlined"

    def test_missing_task_fallback_to_requirement(self):
        raw = {"display_name": "x", "prompt_config": {}}
        draft = sg._normalize_skill_draft(raw, "帮我总结文档")
        assert draft["prompt_config"]["task"] == "帮我总结文档"

    def test_invalid_output_format_clamped(self):
        raw = {"display_name": "x",
               "prompt_config": {"output_format": "table"}}
        draft = sg._normalize_skill_draft(raw, "r")
        assert draft["prompt_config"]["output_format"] in {"paragraph", "list", "markdown", "json"}

    def test_not_dict_raises(self):
        with pytest.raises(ValueError):
            sg._normalize_skill_draft("not a dict", "r")


class TestLenientParsing:
    def test_parse_json_text_markdown_block(self):
        text = '```json\n{"display_name": "x", "category": "other"}\n```'
        assert sg._parse_json_text(text)["display_name"] == "x"

    def test_extract_json_object_with_prose(self):
        text = ('好的，下面是技能定义：\n{"display_name": "工单汇总", "prompt_config": {"task": "t"}}\n以上就是全部。')
        parsed = sg._extract_json_object(text)
        assert parsed is not None and parsed["display_name"] == "工单汇总"

    def test_extract_json_object_nested(self):
        text = '前缀 {"a": {"b": [1,2,{"c":3}]}} 后缀'
        parsed = sg._extract_json_object(text)
        assert parsed == {"a": {"b": [1, 2, {"c": 3}]}}

    def test_extract_json_object_no_brace(self):
        assert sg._extract_json_object("没有花括号") is None

    def test_extract_json_object_broken(self):
        assert sg._extract_json_object('前缀 {"a": 1, 后缀') is None


class FakeResponse:
    def __init__(self, content):
        self.content = content


class FakeLLM:
    def __init__(self, content):
        self._content = content

    async def ainvoke(self, messages):
        return FakeResponse(self._content)


@pytest.mark.asyncio
async def test_generate_success(monkeypatch):
    raw = {"display_name": "工单汇总", "category": "data_analysis",
           "prompt_config": {"task": "汇总工单", "output_format": "list"}}
    fake = FakeLLM(json.dumps(raw, ensure_ascii=False))
    monkeypatch.setattr("app.rag.skill_generator.get_llm_for", lambda task: fake)
    result = await sg.generate_skill_from_requirement("汇总所有维护工单")
    assert result["fallback"] is False
    assert result["skill"]["display_name"] == "工单汇总"
    assert result["skill"]["category"] == "data_analysis"
    assert result["skill"]["prompt_config"]["task"] == "汇总工单"


@pytest.mark.asyncio
async def test_generate_markdown_json(monkeypatch):
    """LLM 输出含 markdown 代码块也能被 parse_json_llm_output 解析"""
    content = '```json\n{"display_name": "翻译", "prompt_config": {"task": "中译英", "output_format": "translation"}}\n```'
    fake = FakeLLM(content)
    monkeypatch.setattr("app.rag.skill_generator.get_llm_for", lambda task: fake)
    result = await sg.generate_skill_from_requirement("将英文翻译成中文")
    assert result["fallback"] is False
    assert result["skill"]["display_name"] == "翻译"
    # 非法枚举收敛为 paragraph
    assert result["skill"]["prompt_config"]["output_format"] == "paragraph"


@pytest.mark.asyncio
async def test_generate_invalid_json_fallback(monkeypatch):
    fake = FakeLLM("这不是 JSON")
    monkeypatch.setattr("app.rag.skill_generator.get_llm_for", lambda task: fake)
    result = await sg.generate_skill_from_requirement("汇总工单")
    assert result["fallback"] is True
    assert result["skill"]["skill_name"] == "ai_knowledge_qa"


@pytest.mark.asyncio
async def test_generate_llm_none_fallback(monkeypatch):
    monkeypatch.setattr("app.rag.skill_generator.get_llm_for", lambda task: None)
    result = await sg.generate_skill_from_requirement("汇总工单")
    assert result["fallback"] is True


@pytest.mark.asyncio
async def test_generate_empty_requirement(monkeypatch):
    result = await sg.generate_skill_from_requirement("  ")
    assert result["fallback"] is True
