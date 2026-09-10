"""
LLM 任务类型路由：按任务从 LLM_ROUTING 配置构造 ChatOpenAI 客户端（per-task 单例）

任务类型：
- main:          主对话生成
- rewrite:       查询改写
- intent:        意图识别 LLM 兜底
- qa_generate:   QA 对生成 LLM 兜底
- chitchat:      闲聊生成（备用）
- agent_plan:    Agent 自动编排拆解步骤
- agent_diagnose: 运维/链路 AI 诊断

路由规则：
- LLM_ROUTING 中配置了该 task → 用该 task 的模型配置构造（per-task 单例缓存）
- 未配置 → 回退全局默认（settings.LLM_MODEL/LLM_BASE_URL/LLM_API_KEY +
  LLM_TEMPERATURE/LLM_MAX_TOKENS/LLM_SEED）
- LangChain 不可用或 api_key 为空 → 返回 None（调用方降级）

默认行为与改造前完全一致：LLM_ROUTING 为空 dict 时全部任务走全局默认。
"""
from typing import Optional

from app.core.config import settings
from app.core.logging import logger

# 任务类型常量
TASK_MAIN = "main"
TASK_REWRITE = "rewrite"
TASK_INTENT = "intent"
TASK_QA_GENERATE = "qa_generate"
TASK_CHITCHAT = "chitchat"
TASK_AGENT_PLAN = "agent_plan"
TASK_AGENT_DIAGNOSE = "agent_diagnose"
TASK_SKILL_GENERATE = "skill_generate"
TASK_TEXT2SQL = "text2sql"  # P1-08: Text-to-SQL 生成（LLM 路由可选配置）

ALL_TASKS = (
    TASK_MAIN, TASK_REWRITE, TASK_INTENT, TASK_QA_GENERATE,
    TASK_CHITCHAT, TASK_AGENT_PLAN, TASK_AGENT_DIAGNOSE,
    TASK_SKILL_GENERATE, TASK_TEXT2SQL,
)

# per-task 单例缓存
_llm_cache: dict[str, Optional["ChatOpenAI"]] = {}

_langchain_available = False
try:
    from langchain_openai import ChatOpenAI
    _langchain_available = True
except ImportError:
    ChatOpenAI = None


def _build_llm(model: str, base_url: str | None, api_key: str,
               temperature: float, max_tokens: int) -> Optional["ChatOpenAI"]:
    """构造 ChatOpenAI 客户端（seed 必须作为顶层参数传入，不能放 model_kwargs）"""
    if not _langchain_available or not api_key:
        return None
    try:
        init_kwargs = {
            "model": model,
            "api_key": api_key,
            "base_url": base_url or settings.LLM_DEFAULT_BASE_URL,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "streaming": True,
            "timeout": settings.LLM_REQUEST_TIMEOUT,
        }
        if settings.LLM_SEED is not None:
            init_kwargs["seed"] = settings.LLM_SEED
        return ChatOpenAI(**init_kwargs)
    except Exception as e:
        logger.warning(f"LLM 客户端初始化失败: {e}")
        return None


def get_llm_for(task: str) -> Optional["ChatOpenAI"]:
    """按任务返回 ChatOpenAI 客户端（per-task 单例缓存；未配置回退全局默认）"""
    if task in _llm_cache:
        return _llm_cache[task]

    routing_cfg = (settings.LLM_ROUTING or {}).get(task)
    if routing_cfg:
        llm = _build_llm(
            model=routing_cfg.get("model") or settings.LLM_MODEL,
            base_url=routing_cfg.get("base_url") or settings.LLM_BASE_URL,
            api_key=routing_cfg.get("api_key") or settings.LLM_API_KEY,
            temperature=float(routing_cfg.get("temperature", settings.LLM_TEMPERATURE)),
            max_tokens=int(routing_cfg.get("max_tokens", settings.LLM_MAX_TOKENS)),
        )
    else:
        # 回退全局默认（与改造前 generator._init_llm 行为一致）
        llm = _build_llm(
            model=settings.LLM_MODEL,
            base_url=settings.LLM_BASE_URL,
            api_key=settings.LLM_API_KEY,
            temperature=settings.LLM_TEMPERATURE,
            max_tokens=settings.LLM_MAX_TOKENS,
        )
    _llm_cache[task] = llm
    return llm


def get_task_llm_config(task: str) -> dict:
    """返回任务的 (model/base_url/api_key/temperature/max_tokens) 配置

    供 httpx 直连 OpenAI 兼容接口的场景（如查询改写）复用路由配置；
    未配置该 task 时回退全局默认，保证与现状行为一致。
    """
    routing_cfg = (settings.LLM_ROUTING or {}).get(task) or {}
    return {
        "model": routing_cfg.get("model") or settings.LLM_MODEL,
        "base_url": routing_cfg.get("base_url") or settings.LLM_BASE_URL or settings.LLM_DEFAULT_BASE_URL,
        "api_key": routing_cfg.get("api_key") or settings.LLM_API_KEY or "ollama",
        "temperature": float(routing_cfg.get("temperature", settings.LLM_TEMPERATURE)),
        "max_tokens": int(routing_cfg.get("max_tokens", settings.LLM_MAX_TOKENS)),
    }


def clear_llm_cache() -> None:
    """清空 per-task 缓存（配置变更后调用）"""
    _llm_cache.clear()
