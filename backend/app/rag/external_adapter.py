"""
Task 18 (P2-15) Dify/外部编排引擎集成：ExternalSkillAdapter

将外部编排引擎（Dify App / Workflow）包装为本系统可调用的外部技能：
- chat-messages：Dify 聊天应用对话（POST {base_url}/v1/chat-messages）
- workflow-run：  Dify 工作流执行（POST {base_url}/v1/workflows/run）
- mock：测试/演示模式（base_url 含 "mock" 或 config.mock=True 时返回固定示例），
  用于无真实 Dify 实例环境下的接入验证与集成测试

安全边界（由调用方保证）：
- 触发走统一网关鉴权（JWT/api-key）
- 出站调用由调用方写入审计（AuditLog action=skill.external_call）
- 超时/错误映射为结构化错误，不抛出未捕获异常
"""
from __future__ import annotations

import time
from typing import Any

import httpx

from app.core.logging import logger

DIFY_TIMEOUT_SECONDS = 60.0


class ExternalSkillError(Exception):
    """外部技能调用失败（结构化错误，供调用方友好返回）"""


class ExternalSkillAdapter:
    """外部编排引擎适配器（单例）"""

    async def execute(
        self,
        config: dict[str, Any],
        input_text: str,
        input_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """执行外部技能

        config:
        - provider: dify（当前支持）
        - base_url: Dify 服务地址（含 "mock" 时走 mock 模式）
        - api_key:  Dify 侧密钥（Dify App API Key，DATASET-xxx / app-xxx）
        - endpoint_type: chat-messages | workflow-run
        - user: 透传用户标识（默认 "system"）

        返回: {provider, endpoint, output_text, duration_ms, ok, error}
        """
        provider = (config.get("provider") or "dify").lower()
        base_url = (config.get("base_url") or "").rstrip("/")
        endpoint_type = config.get("endpoint_type") or "chat-messages"
        api_key = config.get("api_key") or ""
        user = config.get("user") or "system"

        if provider != "dify":
            raise ExternalSkillError(f"不支持的提供方: {provider}")

        # v12 C-1: 显式 mode=live/mock 优先；缺省时回退原判定（base_url 含 mock 或 mock=True）
        mode = (config.get("mode") or "").lower()
        if mode == "mock" or (not mode and (config.get("mock") or "mock" in base_url)):
            return self._mock_result(endpoint_type, input_text, input_params)

        if not base_url or not api_key:
            raise ExternalSkillError("缺少 Dify base_url / api_key 配置")

        start = time.time()
        try:
            if endpoint_type == "workflow-run":
                url = f"{base_url}/v1/workflows/run"
                payload: dict[str, Any] = {
                    "inputs": input_params or {"query": input_text},
                    "response_mode": "blocking",
                    "user": user,
                }
            else:
                url = f"{base_url}/v1/chat-messages"
                payload = {
                    "inputs": input_params or {},
                    "query": input_text,
                    "response_mode": "blocking",
                    "user": user,
                }
            headers = {"Authorization": f"Bearer {api_key}"}
            async with httpx.AsyncClient(timeout=DIFY_TIMEOUT_SECONDS) as client:
                resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                raise ExternalSkillError(f"Dify 返回错误 {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            output_text = self._extract_output(data, endpoint_type)
            return {
                "provider": provider,
                "endpoint": endpoint_type,
                "output_text": output_text,
                "duration_ms": int((time.time() - start) * 1000),
                "ok": True,
                "error": None,
            }
        except ExternalSkillError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[external_skill] Dify 调用失败: {e}")
            raise ExternalSkillError(f"Dify 调用失败: {e}") from e

    def _extract_output(self, data: dict[str, Any], endpoint_type: str) -> str:
        """从 Dify 响应中提取文本结果"""
        if endpoint_type == "workflow-run":
            outputs = data.get("data", {}).get("outputs") or {}
            return outputs.get("text") or outputs.get("result") or str(outputs)
        answer = data.get("answer")
        if answer is not None:
            return str(answer)
        return data.get("message") or str(data)

    def _mock_result(self, endpoint_type: str, input_text: str, input_params: dict[str, Any] | None) -> dict[str, Any]:
        """mock 示例：模拟 Dify 外部技能返回"""
        note = "（mock 模式：未连接真实 Dify 实例）"
        return {
            "provider": "dify",
            "endpoint": endpoint_type,
            "output_text": f"【外部技能 mock 应答{note}】已收到输入：{input_text[:100]}" +
                           (f"；参数：{input_params}" if input_params else ""),
            "duration_ms": 1,
            "ok": True,
            "error": None,
            "mock": True,
        }


external_skill_adapter = ExternalSkillAdapter()
