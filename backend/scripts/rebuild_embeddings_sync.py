"""全量重向量（同步版，供运维/恢复索引使用）

背景：P0-01 为 Milvus schema 增加 kb_id 后，ensure_collection 检测到旧 schema 会自动
drop + 重建 collection（数据清空）。Celery worker 因 prefork 后 gRPC 通道失效无法写
Milvus，故提供本脚本在后端进程内同步重写全部向量（与 embed_chunks_task 同一实现）。

用法（在 backend 容器内）：
    docker compose exec -T backend python scripts/rebuild_embeddings_sync.py [kb_id]
输出：每项打印 [i/total] item_id Milvus/ES 写入数；结束打印汇总。
"""
import sys

from app.core.logging import logger
from app.models.knowledge import KnowledgeItem
from app.workers.db import sync_session_scope
from app.workers.embedding_task import embed_chunks_task

kb_filter = sys.argv[1] if len(sys.argv) > 1 else None


def main():
    import uuid

    with sync_session_scope() as db:
        query = db.query(KnowledgeItem).filter(
            KnowledgeItem.status.in_(["indexed", "approved", "parsed"])
        )
        if kb_filter:
            try:
                query = query.filter(KnowledgeItem.kb_id == uuid.UUID(kb_filter))
            except Exception:
                pass
        items = query.order_by(KnowledgeItem.created_at.asc()).all()
        item_ids = [str(i.id) for i in items]

    total = len(item_ids)
    print(f"待重向量条目: {total}")
    ok = failed = 0
    for idx, iid in enumerate(item_ids, 1):
        try:
            r = embed_chunks_task(iid, force=True)
            status = r.get("status")
            if status == "success":
                ok += 1
            else:
                failed += 1
                print(f"[{idx}/{total}] {iid} -> {status} {r}")
        except Exception as e:
            failed += 1
            print(f"[{idx}/{total}] {iid} -> EXC {e}")
        if idx % 5 == 0 or idx == total:
            print(f"进度: {idx}/{total} (成功 {ok}, 失败 {failed})")
    print(f"完成: 成功 {ok}, 失败 {failed}, 共 {total}")


if __name__ == "__main__":
    main()
