"""M3: 存量 secret 条目回填脚本——将 classification=="secret" 的条目全量重向量化到 secret 索引

用途：启用 SECRET_PHYSICAL_ISOLATION 后，把存量（已写入公开索引的）secret 条目
按密级路由重向量化到独立 secret collection/index（复用 embed_chunks_task 的
按密级路由写入逻辑，写入前按 chunk_id 删除旧向量保证幂等）。

执行顺序（运维手册）：
    1. 建索引：服务启动（_connect）时在开关开启下会自动预建 secret collection/index，
       本脚本第 1 步也会幂等确保存在；
    2. 回填：运行本脚本（等价于对每个 secret 条目触发 embed_chunks_task(force=True)）；
    3. 开检索路由：SECRET_PHYSICAL_ISOLATION=true 后，检索器按用户密级资格双索引并行。

注意：回填后公开索引中可能残留该批 secret 条目的历史向量副本
（其 classification 元数据仍为 "secret"，无 secret 资格用户因源头过滤不会召回；
有资格用户经 RRF 按 chunk_id 去重），如需彻底清理可另行按 chunk_id 删除公开索引副本。

用法（在 backend 容器内）：
    docker compose exec -T backend python scripts/rebuild_secret_index.py [kb_id]
输出：每项打印 [i/total] item_id Milvus/ES 写入数；结束打印汇总。
"""
import sys

from app.core.config import settings
from app.core.logging import logger
from app.models.knowledge import KnowledgeItem
from app.rag.es_client import es_client
from app.rag.milvus_client import milvus_client
from app.workers.db import sync_session_scope
from app.workers.embedding_task import embed_chunks_task

kb_filter = sys.argv[1] if len(sys.argv) > 1 else None


def main():
    import uuid

    if not settings.SECRET_PHYSICAL_ISOLATION:
        print(
            "SECRET_PHYSICAL_ISOLATION 未开启，secret 条目将写入公开索引，无需回填。"
            "请先在配置中开启该开关后重试。"
        )
        return

    # 1. 幂等确保 secret collection / index 存在（schema 与公开一致）
    try:
        milvus_client.ensure_collection(settings.MILVUS_COLLECTION_SECRET)
        es_client.ensure_index(settings.ES_INDEX_SECRET)
        print(
            f"secret 索引已就绪: Milvus={settings.MILVUS_COLLECTION_SECRET}, "
            f"ES={settings.ES_INDEX_SECRET}"
        )
    except Exception as e:
        print(f"secret 索引初始化失败（仍继续回填，写入时将降级跳过）: {e}")

    # 2. 查询全部 secret 条目，逐个触发重向量化（按密级路由写入 secret 索引）
    with sync_session_scope() as db:
        query = db.query(KnowledgeItem).filter(
            KnowledgeItem.status.in_(["indexed", "approved", "parsed"]),
            KnowledgeItem.classification == "secret",
        )
        if kb_filter:
            try:
                query = query.filter(KnowledgeItem.kb_id == uuid.UUID(kb_filter))
            except Exception:
                pass
        items = query.order_by(KnowledgeItem.created_at.asc()).all()
        item_ids = [str(i.id) for i in items]

    total = len(item_ids)
    print(f"待回填 secret 条目: {total}")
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
