"""一次性向量化脚本：将 document_chunks 表中的 chunks 写入 Milvus + ES

用途：端到端验证 RAG 检索链路（seed 数据只有元数据，无向量）

运行（容器内）:
    docker exec rag-knowlg-backend-1 python /app/scripts/vectorize_chunks.py
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select
from app.core.database import async_session_factory
from app.models.knowledge import DocumentChunk, KnowledgeItem
from app.rag.embedding import EmbeddingManager
from app.rag.milvus_client import upsert_chunks_to_milvus
from app.rag.es_client import index_chunks_to_es, es_client, INDEX_NAME
from app.core.logging import logger


async def main():
    async with async_session_factory() as db:
        # 读取所有 chunks（含 content + item_id + kb_id）
        result = await db.execute(
            select(
                DocumentChunk.id,
                DocumentChunk.content,
                DocumentChunk.knowledge_id,
                KnowledgeItem.kb_id,
            )
            .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
            .where(KnowledgeItem.status == "approved")
        )
        rows = result.all()
        print(f"[vectorize] 读取到 {len(rows)} 条 chunks")

        if not rows:
            print("[vectorize] 无 chunks，退出")
            return

        # 1. 向量化（BGE-M3 CPU）
        print("[vectorize] 开始向量化（BGE-M3 CPU 加载中，首次约 30-60s）...")
        embedder = EmbeddingManager()
        texts = [(r.content or "")[:2000] for r in rows]  # 截断防 OOM
        embeddings = await embedder.embed_texts(texts)
        print(f"[vectorize] 向量化完成: {len(embeddings)} 条, dim={len(embeddings[0])}")

        # 2. 写入 Milvus
        milvus_chunks = [
            {"chunk_id": str(r.id), "embedding": emb}
            for r, emb in zip(rows, embeddings)
        ]
        n_milvus = upsert_chunks_to_milvus(milvus_chunks)
        print(f"[vectorize] Milvus 写入: {n_milvus}")

        # 3. 写入 ES（先确保索引存在，降级 standard 分词器）
        if es_client.get_client() is None:
            print("[vectorize] ES client 未初始化，重新连接...")
            es_client._connect()
        # 再次确保索引存在（降级逻辑在 ensure_index 内）
        es_client.ensure_index()

        es_chunks = [
            {
                "chunk_id": str(r.id),
                "content": r.content or "",
                "item_id": str(r.knowledge_id),
                "knowledge_base_id": str(r.kb_id),
            }
            for r in rows
        ]
        n_es = index_chunks_to_es(es_chunks)
        print(f"[vectorize] ES 索引: {n_es}")

        # 4. 校验
        from pymilvus import connections, Collection
        connections.connect(host="milvus", port="19530")
        col = Collection("document_chunks")
        col.flush()
        print(f"[vectorize] Milvus 实体数: {col.num_entities}")
        if es_client.get_client() and es_client.get_client().indices.exists(index=INDEX_NAME):
            cnt = es_client.get_client().count(index=INDEX_NAME)["count"]
            print(f"[vectorize] ES 文档数: {cnt}")

        print("[vectorize] 完成！现在可以发起带检索的 RAG 对话")


if __name__ == "__main__":
    asyncio.run(main())
