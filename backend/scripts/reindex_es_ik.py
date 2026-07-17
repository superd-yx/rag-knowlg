"""ES 重新索引脚本：仅将 document_chunks 重新写入 ES（使用 IK 分词器）

用途：安装 IK 分词器后，重建 ES 索引内容（不重新向量化，Milvus 数据保留）

运行（容器内）:
    docker exec rag-knowlg-backend-1 python /app/scripts/reindex_es_ik.py
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select
from app.core.database import async_session_factory
from app.models.knowledge import DocumentChunk, KnowledgeItem
from app.rag.es_client import index_chunks_to_es, es_client, INDEX_NAME


async def main():
    async with async_session_factory() as db:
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
        print(f"[reindex-es] 读取到 {len(rows)} 条 chunks")

        if not rows:
            print("[reindex-es] 无 chunks，退出")
            return

        if es_client.get_client() is None:
            print("[reindex-es] ES client 未初始化，重新连接...")
            es_client._connect()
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
        print(f"[reindex-es] ES 索引完成: {n_es} 条")

        if es_client.get_client() and es_client.get_client().indices.exists(index=INDEX_NAME):
            cnt = es_client.get_client().count(index=INDEX_NAME)["count"]
            print(f"[reindex-es] ES 文档总数: {cnt}")

        # 强制刷新使分词生效
        es_client.get_client().indices.refresh(index=INDEX_NAME)
        print("[reindex-es] 刷新完成，IK 分词已生效")


if __name__ == "__main__":
    asyncio.run(main())
