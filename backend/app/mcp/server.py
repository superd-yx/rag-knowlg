"""
Task 17 (P2-11) MCP Server：将本系统核心能力封装为标准 MCP 工具

工具清单（与 /api/v1/open/* 共用同一套 api-key 鉴权 + 配额 + 审计）：
- retrieve       混合检索（向量+关键词+图谱，按调用者密级/租户过滤）
- graph_explore  知识图谱实体邻域探查
- approval_list  审批请求查询

传输方式：
- SSE：FastAPI 挂载 /mcp（生产）
- stdio：`python -m app.mcp.server`（本地开发 / Claude Desktop 集成）

每个工具将 `api_key`（sk- 前缀）作为入参，调用 authenticate_api_key 完成
配额计数与审计落库；失败时返回结构化 error，不抛异常。
"""
from __future__ import annotations

import uuid

from app.core.database import async_session_factory


def _make_mcp() -> "object":
    """延迟创建 FastMCP 实例（mcp 未安装时主应用不受影响）"""
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("rag-knowlg", instructions="企业知识库 RAG 系统开放能力（检索/图谱/审批），所有工具需传入 sk- 开头的 API Key。")

    @mcp.tool()
    async def retrieve(query: str, top_k: int = 5, api_key: str = "") -> dict:
        """混合检索知识库。query: 检索问题/关键词; top_k: 返回条数(1-20); api_key: sk- 开头 API Key"""
        from app.api.v1.chat import _build_user_context
        from app.api.v1.open_api import authenticate_api_key
        from app.rag.retriever import HybridRetriever

        try:
            async with async_session_factory() as db:
                ctx = await authenticate_api_key(db, api_key)
                user_context = await _build_user_context(
                    db, ctx, uuid.UUID(ctx["tenant_id"]) if ctx.get("tenant_id") else None
                )
            retriever = HybridRetriever()
            results = await retriever.retrieve(
                query, top_k=min(max(int(top_k), 1), 20), user_context=user_context
            )
            return {
                "total": len(results),
                "results": [
                    {
                        "title": r.get("title"),
                        "content": (r.get("content") or "")[:500],
                        "source": r.get("source"),
                        "score": round(float(r.get("score") or 0), 4),
                        "item_id": str(r["item_id"]) if r.get("item_id") else None,
                        "kb_id": str(r["kb_id"]) if r.get("kb_id") else None,
                        "start_line": r.get("start_line"),
                        "end_line": r.get("end_line"),
                    }
                    for r in results
                ],
            }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e), "results": [], "total": 0}

    @mcp.tool()
    async def graph_explore(entity: str, api_key: str = "") -> dict:
        """知识图谱实体邻域探查。entity: 实体名; api_key: sk- 开头 API Key"""
        from app.api.v1.open_api import authenticate_api_key
        from app.rag.graph_client import graph_client

        try:
            async with async_session_factory() as db:
                await authenticate_api_key(db, api_key)
            if not graph_client._ensure_driver():
                return {"available": False, "entity": entity, "error": "知识图谱未启用/不可用"}
            records = []
            async with graph_client._driver.session() as session:
                result = await session.run(
                    """
                    MATCH (e:Entity {name: $entity})
                    OPTIONAL MATCH (e)-[r]-(n)
                    WHERE (n:Entity OR n:KnowledgeItem)
                    RETURN n.id AS nid, n.name AS nname, n.title AS ntitle,
                           labels(n) AS nlabels, type(r) AS rtype, r.kb_id AS rkb
                    LIMIT 100
                    """,
                    {"entity": entity},
                )
                async for rec in result:
                    records.append(
                        {
                            "id": str(rec.get("nid") or rec.get("nname") or ""),
                            "name": rec.get("nname") or rec.get("ntitle") or str(rec.get("nid") or ""),
                            "labels": list(rec.get("nlabels") or []),
                            "relation_type": rec.get("rtype"),
                            "kb_id": rec.get("rkb"),
                        }
                    )
            mentions = await graph_client.search_by_entities([entity], top_k=10)
            return {"available": True, "entity": entity, "neighbors": records, "mentions": mentions}
        except Exception as e:  # noqa: BLE001
            return {"available": False, "entity": entity, "error": str(e)}

    @mcp.tool()
    async def approval_list(status: str = "pending", api_key: str = "") -> dict:
        """查询审批请求。status: pending|approved|rejected|all; api_key: sk- 开头 API Key"""
        from sqlalchemy import select

        from app.api.v1.open_api import authenticate_api_key
        from app.models.approval import ApprovalRequest, ApprovalWorkflow

        try:
            async with async_session_factory() as db:
                ctx = await authenticate_api_key(db, api_key)
                stmt = (
                    select(ApprovalRequest)
                    .join(ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id, isouter=True)
                    .order_by(ApprovalRequest.created_at.desc())
                    .limit(20)
                )
                if status != "all":
                    stmt = stmt.where(ApprovalRequest.status == status)
                if ctx.get("tenant_id"):
                    stmt = stmt.where(ApprovalWorkflow.tenant_id == uuid.UUID(ctx["tenant_id"]))
                rows = (await db.execute(stmt)).scalars().all()
                return {
                    "total": len(rows),
                    "items": [
                        {
                            "id": str(r.id),
                            "knowledge_id": str(r.knowledge_id),
                            "status": r.status,
                            "request_type": r.request_type,
                            "created_at": r.created_at.isoformat(),
                        }
                        for r in rows
                    ],
                }
        except Exception as e:  # noqa: BLE001
            return {"error": str(e), "items": [], "total": 0}

    return mcp


def get_mcp() -> "object":
    """全局单例（FastAPI 挂载 SSE 时复用）"""
    global _mcp
    if _mcp is None:
        _mcp = _make_mcp()
    return _mcp


def get_mcp_app() -> "object":
    """返回可挂载到 FastAPI 的 ASGI 应用（SSE 传输，路径 /mcp）"""
    mcp = get_mcp()
    if hasattr(mcp, "sse_app"):
        return mcp.sse_app(path="/mcp")
    if hasattr(mcp, "streamable_http_app"):
        return mcp.streamable_http_app()
    raise RuntimeError("当前 mcp 版本不支持 SSE/HTTP 传输")


_mcp = None


if __name__ == "__main__":
    # stdio 模式：python -m app.mcp.server
    import asyncio

    mcp = get_mcp()
    asyncio.run(mcp.run(transport="stdio"))
