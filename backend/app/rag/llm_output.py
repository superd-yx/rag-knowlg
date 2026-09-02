"""
LLM 输出校验层：JSON 结构化输出解析容错 + 基础结构校验

背景：
- qa_generator._parse_llm_qa_response 与 agent.py 的 JSON 解析容错各自实现，
  此处抽公共：剥 markdown 代码块 → json.loads → 失败重试 → 返回 None
- 供 QA 生成、Agent 自动编排等依赖 LLM 输出 JSON 的场景复用
"""
import json
from collections.abc import Callable
from typing import Any


def strip_markdown_code_block(text: str) -> str:
    """去除可能的 markdown 代码块标记 ```json ... ```"""
    text = (text or "").strip()
    if text.startswith("```"):
        lines = text.split("\n")
        if lines and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
        return "\n".join(lines[1:]).strip()
    return text


def parse_json_llm_output(
    text: str,
    retry_callable: Callable[[], str] | None = None,
    retries: int = 1,
) -> Any | None:
    """解析 LLM 输出的 JSON（剥 markdown 代码块 + 失败重试）

    Args:
        text: LLM 原始输出
        retry_callable: 失败时重新调用 LLM 的函数（返回新文本）；None 则不重试
        retries: 重试次数（默认 1）

    Returns:
        解析成功的 JSON 对象；最终失败返回 None（调用方兜底）
    """
    for attempt in range(retries + 1):
        cleaned = strip_markdown_code_block(text)
        try:
            return json.loads(cleaned)
        except (json.JSONDecodeError, TypeError, ValueError):
            if attempt < retries and retry_callable is not None:
                try:
                    text = retry_callable()
                except Exception:
                    return None
            else:
                return None
    return None


def validate_structured_output(value: Any, expected_type: type = list) -> bool:
    """对解析结果做基础结构校验（type/length/必填字段）"""
    if value is None or not isinstance(value, expected_type):
        return False
    if expected_type is list:
        # 列表需非空，且元素为 dict
        return len(value) > 0 and all(isinstance(item, dict) for item in value)
    if expected_type is dict:
        return len(value) > 0
    return True
