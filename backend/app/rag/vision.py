"""
v12 B-2: 图纸/流程图视觉理解（VLM）

- extract_document_vision: 对图纸/流程图图片调用本地化 Qwen-VL（ollama 或 OpenAI 兼容端点）
 提取关键参数/流程节点文本，返回结构 {params, nodes}。
- 优雅降级：VLM 未启用 / 模型不可用 / 调用失败时返回空 dict，
  由调用方切到 RAG_VLM_FALLBACK（如纯 OCR 文本），不阻塞主链路。
- 复用 llm_router._build_llm 构造 OpenAI 兼容客户端（per-task 配置或全局默认）。

用法：
    from app.rag.vision import extract_document_vision
    result = await extract_document_vision(image_bytes, doc_type="drawing")
"""
from __future__ import annotations

import base64

from app.core.config import settings
from app.core.logging import logger
from app.rag.llm_router import _build_llm


def _image_data_uri(image_bytes: bytes) -> str:
    """图片 bytes → data URI（base64）"""
    return "data:image/png;base64," + base64.b64encode(image_bytes).decode("utf-8")


def _build_prompt(doc_type: str) -> str:
    """按文档类型构造视觉理解 prompt（要求 JSON 结构输出）"""
    if doc_type == "drawing":
        return (
            "这是一张设备图纸/示意图。请提取其中的关键参数、尺寸数值、部件名称与标注，"
            "以及它们之间的关系。以 JSON 返回，格式："
            '{"params": {"参数名": "值"}, "nodes": [{"id":"部件/参数名","attrs":"描述"}]}。'
        )
    if doc_type == "flowchart":
        return (
            "这是一张流程图。请提取所有流程节点名称及其先后顺序（连线）；如含并行/分支请标注。"
            "以 JSON 返回，格式："
            '{"nodes": [{"id":"节点名","seq": 序号}], "edges": [{"from":"源","to":"目标"}]}。'
        )
    return (
        "请描述这张图片中的关键信息，特别是表格/图纸/流程相关的结构。"
        '以 JSON 返回，格式：{"params": {"字段":"值"}, "nodes": []}。'
    )


async def extract_document_vision(
    image_bytes: bytes, doc_type: str = "drawing"
) -> dict:
    """图纸/流程图 → {"params": dict, "nodes": list}。失败/未启用返回空 dict。"""
    if not settings.RAG_ENABLE_VLM:
        return {}
    try:
        from langchain_core.messages import HumanMessage
    except ImportError:
        logger.warning("[vision] langchain_core 不可用，VLM 降级")
        return {}

    llm = _build_llm(
        model=settings.LLM_VISION_MODEL,
        base_url=settings.LLM_BASE_URL or settings.LLM_DEFAULT_BASE_URL,
        api_key=settings.LLM_API_KEY,
        temperature=0.0,
        max_tokens=512,
    )
    if llm is None:
        logger.warning(
            f"[vision] VLM 客户端不可用（model={settings.LLM_VISION_MODEL}），"
            f"降级策略 RAG_VLM_FALLBACK={settings.RAG_VLM_FALLBACK}"
        )
        return {}

    content = [
        {
            "type": "text",
            "text": _build_prompt(doc_type),
        },
        {
            "type": "image_url",
            "image_url": {"url": _image_data_uri(image_bytes)},
        },
    ]
    try:
        resp = await llm.ainvoke([HumanMessage(content=content)])
        text = getattr(resp, "content", "") or ""
        return _parse_json(text)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[vision] 视觉理解失败: {e}")
        return {}


def _parse_json(text: str) -> dict:
    """从 VLM 输出提取 JSON dict（容忍 markdown 代码块包裹）"""
    if not text:
        return {}
    s = text.strip()
    if s.startswith("```"):
        # 去掉 ```json ... ``` 包裹
        s = s.split("```", 2)[1] if "```" in s else s
        s = s.strip()
        if s.startswith(("json\n", "json")):
            s = s[4:].strip()
    try:
        import json

        data = json.loads(s)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        logger.warning(f"[vision] VLM 输出非合法 JSON，原样返回文本: {text[:120]}")
        return {"raw": text[:2000]}