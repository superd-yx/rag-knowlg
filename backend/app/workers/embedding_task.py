"""向量化异步任务"""
import asyncio
import uuid
from datetime import datetime

from app.core.config import settings
from app.core.item_status_machine import InvalidTransitionError, transition_status
from app.core.logging import logger
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem, QAPair
from app.rag.embedding import embedding_manager
from app.rag.es_client import (
    INDEX_NAME as ES_INDEX,
)
from app.rag.es_client import (
    delete_chunks_from_es,
    es_client,
    index_chunks_to_es,
)
from app.rag.milvus_client import (
    COLLECTION_NAME as MILVUS_COLLECTION,
)
from app.rag.milvus_client import (
    delete_chunks_from_milvus,
    milvus_client,
    upsert_chunks_to_milvus,
)
from app.rag.table_utils import build_table_row_id, split_table_rows
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope


def _to_uuid(value) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _secret_index_route(classification: str) -> tuple[str | None, str | None]:
    """M3: 按条目密级计算写入/删除目标索引

    物理隔离开启且 classification == "secret" → (secret collection, secret index)；
    其余 → (None, None) 表示走公开索引（客户端默认，总开关关闭时 secret 目标也被忽略）。
    """
    if settings.SECRET_PHYSICAL_ISOLATION and classification == "secret":
        return settings.MILVUS_COLLECTION_SECRET, settings.ES_INDEX_SECRET
    return None, None


def lifecycle_skip_reason(effective_at, expire_at, now=None) -> str | None:
    """P0-02: 判断条目是否处于生效期外，返回跳过向量化的原因。

    - "expired"：expire_at 已到（含恰好到期），不得写入索引
    - "not_effective"：effective_at 未到，不得写入索引
    - None：处于有效期内（或未设效期），可向量化
    """
    now = now or datetime.utcnow()
    if expire_at is not None and expire_at <= now:
        return "expired"
    if effective_at is not None and effective_at > now:
        return "not_effective"
    return None


@celery_app.task(name="embed_chunks")
def embed_chunks_task(knowledge_id: str, chunk_ids: list = None, force: bool = False):
    """异步向量化文档切片：embed -> 写入 Milvus + ES -> 更新状态为 indexed

    chunk_ids 为空时，向量化该 KnowledgeItem 的全部切片。

    force=False（默认）：当 item.vector_hash == item.content_hash 且状态已
    indexed/approved 时跳过（内容未变，避免审批通过后重复向量化）；
    force=True：跳过哈希比对强制执行（索引重建/全量重向量场景）。
    """
    from app.metrics import inc_service
    inc_service("知识入库")
    logger.info(f"开始向量化: {knowledge_id}, 指定切片数: {len(chunk_ids) if chunk_ids else 0}")
    item_id = _to_uuid(knowledge_id)
    try:
        # 1. 拉取切片 + KnowledgeItem + KnowledgeBase（A3: 取 classification/tenant_id 用于权限过滤）
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is None:
                raise ValueError(f"KnowledgeItem 不存在: {knowledge_id}")

            # P0-02: 生命周期过滤——已过期/未生效的条目跳过向量化，
            # 避免把不可用文档写入 Milvus/ES（标记原因供每小时生命周期任务恢复）
            skip_reason = lifecycle_skip_reason(item.effective_at, item.expire_at)
            if skip_reason:
                _meta = dict(item.extra_meta or {})
                _meta["lifecycle_skip_reason"] = skip_reason
                item.extra_meta = _meta
                logger.info(
                    f"跳过向量化: {knowledge_id} (reason={skip_reason}, "
                    f"effective_at={item.effective_at}, expire_at={item.expire_at})"
                )
                return {"status": "skipped", "reason": skip_reason, "knowledge_id": knowledge_id}

            query = db.query(DocumentChunk).filter(DocumentChunk.knowledge_id == item_id)
            if chunk_ids:
                try:
                    parsed_ids = [_to_uuid(c) for c in chunk_ids]
                except Exception:
                    parsed_ids = []
                if parsed_ids:
                    query = query.filter(DocumentChunk.id.in_(parsed_ids))
            chunks = query.order_by(DocumentChunk.chunk_index.asc()).all()

            kb_id = item.kb_id
            # A3: 取 classification（来自 KnowledgeItem）和 tenant_id（来自 KnowledgeBase）
            classification = item.classification or "internal"
            kb = db.get(KnowledgeBase, kb_id)
            tenant_id = str(kb.tenant_id) if kb and kb.tenant_id else ""
            chunk_payload = [(c.id, c.content) for c in chunks]

            # 表格切片：额外生成「表头 + 单行」的行级子切片（作为独立条目写入 Milvus/ES）
            # 元组：(父切片id, 行文本列表, 历史行数)
            # 历史行数取自父切片 chunk_meta["table_row_count"]，用于内容变短时清理残留
            table_row_specs: list[tuple[uuid.UUID, list[str], int]] = []
            for c in chunks:
                meta = c.chunk_meta or {}
                if meta.get("source_type") != "table":
                    continue
                rows = split_table_rows(c.content or "")
                if not rows:
                    continue
                try:
                    prev_rows = int(meta.get("table_row_count") or 0)
                except (TypeError, ValueError):
                    prev_rows = 0
                table_row_specs.append((c.id, rows, prev_rows))

        # 哈希比对短路：内容未变且已向量化时跳过（审批通过后重复触发场景）
        # content_hash 为空表示尚未解析（无哈希可比对），正常执行
        from app.services.document_lifecycle import is_vectorized
        if not force and is_vectorized(item):
            logger.info(f"内容未变化，跳过重复向量化: {knowledge_id} (reason=content_unchanged)")
            # 跳过分支补一次质量刷新：愈合 validate 阶段 0 切片等陈旧快照（失败仅告警）
            try:
                from app.services.doc_quality import evaluate_document_quality_sync
                evaluate_document_quality_sync(item_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[embed_chunks] 跳过分支质量刷新失败: {item_id}, {e}")
            return {"status": "skipped", "reason": "content_unchanged", "knowledge_id": knowledge_id}

        if not chunk_payload:
            logger.warning(f"无切片可向量化: {knowledge_id}")
            return {"status": "success", "chunk_count": 0}

        texts = [c[1] for c in chunk_payload]

        # 行级子切片的合成 ID 与文本（顺序一致，便于按序取 embedding）
        table_row_payload: list[tuple[str, str]] = [
            (build_table_row_id(str(pid), i), row_text)
            for pid, rows, _ in table_row_specs
            for i, row_text in enumerate(rows, start=1)
        ]
        row_texts = [t for _, t in table_row_payload]

        # 2. 调用 EmbeddingManager 向量化（async，先 load_model 再 embed_texts）
        #    父切片文本在前、行级子切片文本在后，故父切片 embedding 索引仍为 0..len-1 不变
        async def _embed():
            await embedding_manager.load_model()
            return await embedding_manager.embed_texts(texts + row_texts)

        embeddings = asyncio.run(_embed())
        row_embeddings = embeddings[len(chunk_payload):]

        # 3. 写入 Milvus 前先按 chunk_id 删除旧向量（幂等：审批通过后再次触发不会产生重复向量）
        chunk_id_strs = [str(c[0]) for c in chunk_payload]
        # 行级子切片 ID 由「父 ID + 行序号」确定性生成：枚举可能的历史行号一并删除，
        # 避免重复向量；max(当前行数, 历史行数) 保证内容变短时能清掉多余的历史行级条目
        table_row_delete_ids: list[str] = [
            build_table_row_id(str(pid), i)
            for pid, rows, prev_rows in table_row_specs
            for i in range(1, max(len(rows), prev_rows) + 1)
        ]
        # M3: 按条目当前密级路由删除（物理隔离开启时 secret 条目清理 secret 索引）
        secret_collection, secret_index = _secret_index_route(classification)
        delete_chunks_from_milvus(chunk_id_strs + table_row_delete_ids, collection=secret_collection)
        # ES 父切片用 chunk_id 作 _id，index 是 upsert 天然幂等，无需先删除；
        # 行级子切片需显式删除历史 ID（内容变短时清除多余条目）
        if table_row_delete_ids:
            delete_chunks_from_es(table_row_delete_ids, index=secret_index)

        # 4. 写入 Milvus（A3: 含 classification/tenant_id 元数据用于权限过滤；
        #    M3: secret 条目在物理隔离开启时写入 secret collection）
        milvus_rows = [
            {
                "chunk_id": str(chunk_payload[i][0]),
                "embedding": embeddings[i],
                "classification": classification,
                "tenant_id": tenant_id,
                # P0-01: 写入 KB 归属，供密级 + KB 成员源头过滤
                "kb_id": str(kb_id) if kb_id else "",
            }
            for i in range(len(chunk_payload))
        ]
        # 行级子切片向量与父切片同时存在（父切片保留原状），继承父切片的权限元数据
        milvus_rows += [
            {
                "chunk_id": table_row_payload[k][0],
                "embedding": row_embeddings[k],
                "classification": classification,
                "tenant_id": tenant_id,
                "kb_id": str(kb_id) if kb_id else "",
            }
            for k in range(len(table_row_payload))
        ]
        milvus_n = upsert_chunks_to_milvus(milvus_rows, collection=secret_collection)

        # 5. 写入 ES（A3: 含 classification/tenant_id 元数据；M3: secret 条目写入 secret index）
        es_rows = [
            {
                "chunk_id": str(chunk_payload[i][0]),
                "content": chunk_payload[i][1],
                "item_id": str(item_id),
                "knowledge_base_id": str(kb_id),
                "classification": classification,
                "tenant_id": tenant_id,
            }
            for i in range(len(chunk_payload))
        ]
        # 行级子切片的 ES content 写行文本（表头 + 单行），其余字段继承父切片
        es_rows += [
            {
                "chunk_id": table_row_payload[k][0],
                "content": table_row_payload[k][1],
                "item_id": str(item_id),
                "knowledge_base_id": str(kb_id),
                "classification": classification,
                "tenant_id": tenant_id,
            }
            for k in range(len(table_row_payload))
        ]
        es_n = index_chunks_to_es(es_rows, index=secret_index)

        # 6. 更新 KnowledgeItem 状态：先置为 indexed；若该条目已有审批通过的请求，
        #    再把 indexed 补推进 approved（需求：仅向量化入库完成才走到「已通过」）
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is not None and item.status in ("parsed", "failed"):
                try:
                    item.status = transition_status(item.status, "indexed")
                except InvalidTransitionError as e:
                    logger.warning(f"状态迁移被拒绝，保留原状态: {e}")
            # 审批可能早于向量化完成（上传即建审批，审批与向量化并行）：
            # 若存在 knowledge_item 类型的已通过审批请求，则把置好的 indexed 补推进 approved
            if item is not None and item.status == "indexed":
                from app.models.approval import ApprovalRequest
                approved_req = db.query(ApprovalRequest).filter(
                    ApprovalRequest.knowledge_id == item_id,
                    ApprovalRequest.status == "approved",
                    ApprovalRequest.request_type == "knowledge_item",
                ).first()
                if approved_req is not None:
                    try:
                        item.status = transition_status("indexed", "approved")
                        logger.info(
                            f"向量化完成且审批已通过，补推进 approved: item_id={item_id}"
                        )
                    except InvalidTransitionError as e:
                        logger.warning(f"补推进 approved 被拒绝，保留 indexed: {e}")
            # 阶段推进：向量化完成 → published（旧链路兜底，幂等；失败仅 warning）
            if item is not None:
                try:
                    from app.services.document_lifecycle import advance_lifecycle_to
                    advance_lifecycle_to(item, "published")
                except Exception as e:  # noe BLE001
                    logger.warning(f"阶段置 published 失败: {item_id}, {e}")
            # 三写一致性：向量化成功后记录本次向量化的内容哈希，
            # 下次触发时 content_hash == vector_hash 直接跳过，避免重复向量化
            if item is not None and item.content_hash:
                item.vector_hash = item.content_hash
            # P0-02: 向量化成功后清除生命周期跳过/过期标记（条目已重新可检索）
            # A3: 记账实际向量化切片数与时间（vectorized_chunk_count / total_chunks / indexed_at UTC iso）
            if item is not None:
                _meta = dict(item.extra_meta or {})
                _meta.pop("lifecycle_skip_reason", None)
                _meta.pop("lifecycle_expired", None)
                _meta["vectorized_chunk_count"] = len(chunk_payload)
                _meta["total_chunks"] = len(chunks)
                _meta["indexed_at"] = datetime.utcnow().isoformat()
                item.extra_meta = _meta

            # 记录父表格切片当前行数：下次重新向量化时据此枚举历史行级 ID，
            # 保证内容变短（行数减少）时也能清掉多余的历史行级条目
            for pid, rows, prev_rows in table_row_specs:
                if len(rows) == prev_rows:
                    continue
                chunk = db.get(DocumentChunk, pid)
                if chunk is not None:
                    meta = dict(chunk.chunk_meta or {})
                    meta["table_row_count"] = len(rows)
                    chunk.chunk_meta = meta

        # 向量化完成、vector_hash 已提交后，防御性刷新文档质量：
        # 消除「切片已向量化但仍提示未向量化（embedding_id 空）」的陈旧 issue
        # （老质量行在 validate 后未随向量化完成重算）。失败仅 warning，不阻断主流程。
        try:
            from app.services.doc_quality import evaluate_document_quality_sync
            evaluate_document_quality_sync(item_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[embed_chunks] 向量化后刷新文档质量失败: {item_id}, {e}")

        logger.info(
            f"向量化完成: {knowledge_id}, 切片数: {len(chunk_payload)}, "
            f"表格行级子切片: {len(table_row_payload)}, "
            f"Milvus: {milvus_n}, ES: {es_n}"
        )
        return {
            "status": "success",
            "chunk_count": len(chunk_payload),
            "table_row_count": len(table_row_payload),
            "milvus_count": milvus_n,
            "es_count": es_n,
        }
    except Exception as e:
        logger.error(f"向量化失败: {knowledge_id}, 错误: {e}")
        _mark_item_failed(item_id)
        return {"status": "error", "error": str(e)}
    finally:
        # 全量重建期间每个子任务完成后累计进度
        _mark_rebuild_done()


def _mark_rebuild_done():
    """全量重建期间子任务完成回调：更新共享进度"""
    try:
        from app.services import rebuild_state
        rebuild_state.mark_done()
    except Exception:
        pass


@celery_app.task(name="rebuild_index")
def rebuild_index_task(kb_id: str = None):
    """重建索引：删除并重建 Milvus collection + ES index，再对 parsed 文档重新向量化

    kb_id 为空时全量重建。
    """
    logger.info(f"开始重建索引: kb_id={kb_id or 'ALL'}")
    try:
        # 1. 删除 Milvus collection
        try:
            from pymilvus import utility
            if utility.has_collection(MILVUS_COLLECTION):
                utility.drop_collection(MILVUS_COLLECTION)
                logger.info(f"Milvus collection 已删除: {MILVUS_COLLECTION}")
            # 重置缓存的 collection 句柄并重建
            milvus_client._collection = None
            milvus_client.ensure_collection()
        except Exception as e:
            logger.warning(f"Milvus 重建失败: {e}")

        # 2. 删除 ES index 并重建
        try:
            client = es_client.get_client()
            if client is not None:
                if client.indices.exists(index=ES_INDEX):
                    client.indices.delete(index=ES_INDEX, ignore=[400, 404])
                    logger.info(f"ES index 已删除: {ES_INDEX}")
            es_client.ensure_index()
        except Exception as e:
            logger.warning(f"ES 重建失败: {e}")

        # 3. 查询所有 status='parsed' 的 KnowledgeItem，逐个重新向量化
        with sync_session_scope() as db:
            query = db.query(KnowledgeItem).filter(KnowledgeItem.status == "parsed")
            if kb_id:
                try:
                    query = query.filter(KnowledgeItem.kb_id == _to_uuid(kb_id))
                except Exception:
                    pass
            items = query.all()
            item_ids = [str(i.id) for i in items]

        triggered = 0
        for item_id in item_ids:
            try:
                embed_chunks_task.delay(item_id, force=True)
                triggered += 1
            except Exception as e:
                logger.warning(f"触发向量化失败: {item_id}, {e}")

        logger.info(f"索引重建完成: 触发 {triggered}/{len(item_ids)} 个文档重新向量化")
        return {
            "status": "success",
            "kb_id": kb_id,
            "triggered": triggered,
            "total_parsed": len(item_ids),
        }
    except Exception as e:
        logger.error(f"重建索引失败: kb_id={kb_id}, 错误: {e}")
        return {"status": "error", "error": str(e)}


@celery_app.task(name="rebuild_all_embeddings")
def rebuild_all_embeddings_task(kb_id: str = None):
    """A6: 全量重向量任务——为所有已索引文档重新写入 embedding（含 classification/tenant_id 元数据）

    与 rebuild_index_task 的区别：
    - rebuild_index_task：drop + 重建 Milvus/ES 索引，仅对 status='parsed' 的文档重新向量化
    - rebuild_all_embeddings_task：不 drop 索引（A1 已自动检测重建），对 status in ('indexed','approved','parsed')
      的全部文档重新向量化，确保旧数据补写 classification/tenant_id 元数据

    用于 A1 Milvus schema 重建后，补写全量向量数据。
    """
    logger.info(f"A6: 开始全量重向量: kb_id={kb_id or 'ALL'}")
    try:
        with sync_session_scope() as db:
            # 查询所有已索引/已审批/已解析的文档（这些都有向量数据需要补写元数据）
            query = db.query(KnowledgeItem).filter(
                KnowledgeItem.status.in_(["indexed", "approved", "parsed"])
            )
            if kb_id:
                try:
                    query = query.filter(KnowledgeItem.kb_id == _to_uuid(kb_id))
                except Exception:
                    pass
            items = query.all()
            item_ids = [str(i.id) for i in items]

        # 记录共享进度（供 /admin/rebuild-embeddings/status 轮询）
        from app.services import rebuild_state
        rebuild_state.start(kb_id, total=len(item_ids))

        triggered = 0
        failed = 0
        for item_id in item_ids:
            if rebuild_state.snapshot()["status"] == "paused":
                logger.info("A6: 重建已暂停，停止派发新任务")
                break
            try:
                embed_chunks_task.delay(item_id, force=True)
                triggered += 1
            except Exception as e:
                logger.warning(f"A6: 触发重向量失败: {item_id}, {e}")
                failed += 1

        logger.info(
            f"A6: 全量重向量任务已提交: 触发 {triggered}/{len(item_ids)} 个文档"
            f"（失败 {failed}），预计 30-60 分钟完成（BGE-M3 CPU 推理）"
        )
        rebuild_state.finish()
        rebuild_state.add_history({
            "kind": "embeddings",
            "kb_id": kb_id,
            "total": len(item_ids),
            "triggered": triggered,
            "failed": failed,
            "status": "completed",
        })
        return {
            "status": "success",
            "kb_id": kb_id,
            "triggered": triggered,
            "failed": failed,
            "total": len(item_ids),
        }
    except Exception as e:
        logger.error(f"A6: 全量重向量失败: kb_id={kb_id}, 错误: {e}")
        return {"status": "error", "error": str(e)}


def _mark_item_failed(item_id: uuid.UUID):
    """异常时将 KnowledgeItem.status 置为 failed（独立 session）"""
    try:
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is not None:
                try:
                    item.status = transition_status(item.status, "failed")
                except InvalidTransitionError as e:
                    logger.warning(f"状态迁移被拒绝，保留原状态: {e}")
    except Exception as inner:
        logger.error(f"更新失败状态失败: {item_id}, {inner}")


@celery_app.task(name="embed_qa_pairs")
def embed_qa_pairs_task(knowledge_id: str, qa_ids: list = None):
    """异步向量化 QA 对：将审批通过的 QAPair 写入索引（DocumentChunk + Milvus + ES）

    复用 DocumentChunk 表，chunk_meta 标记 source_type='qa' + qa_id，便于后续按 QA 删除。
    每条 QA 对生成一个 chunk，content = "Q: {question}\\nA: {answer}"。
    重复执行幂等：先按 qa_id 删除旧 chunk，再写入新 chunk。

    Args:
        knowledge_id: 关联的 KnowledgeItem.id（用于回查 kb_id 写 ES）
        qa_ids: 待向量化的 QAPair.id 列表（字符串）；为空时向量该 knowledge_id 下所有 approved QA 对
    """
    logger.info(f"开始向量化 QA 对: knowledge_id={knowledge_id}, qa_ids={qa_ids}")
    item_id = _to_uuid(knowledge_id)
    try:
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is None:
                raise ValueError(f"KnowledgeItem 不存在: {knowledge_id}")
            kb_id = item.kb_id
            # A3: 取 classification/tenant_id 用于权限过滤
            classification = item.classification or "internal"
            kb = db.get(KnowledgeBase, kb_id)
            tenant_id = str(kb.tenant_id) if kb and kb.tenant_id else ""

            # 拉取待向量化的 QA 对
            q = db.query(QAPair).filter(QAPair.knowledge_id == item_id)
            if qa_ids:
                try:
                    parsed_qa_ids = [_to_uuid(x) for x in qa_ids]
                except Exception:
                    parsed_qa_ids = []
                if parsed_qa_ids:
                    q = q.filter(QAPair.id.in_(parsed_qa_ids))
            qa_list = q.all()
            if not qa_list:
                logger.warning(f"无 QA 对可向量化: knowledge_id={knowledge_id}")
                return {"status": "success", "qa_count": 0}

            qa_id_strs = [str(qa.id) for qa in qa_list]

            # 1. 删除旧 chunk（按 chunk_meta.qa_id 匹配）
            old_chunks = db.query(DocumentChunk).filter(
                DocumentChunk.knowledge_id == item_id,
                DocumentChunk.chunk_meta.op('->>')('source_type') == 'qa',
            ).all()
            old_chunk_ids_to_delete = []
            for c in old_chunks:
                meta = c.chunk_meta or {}
                if meta.get('qa_id') in qa_id_strs:
                    old_chunk_ids_to_delete.append(str(c.id))
            if old_chunk_ids_to_delete:
                # 从 DB 删除
                for c in old_chunks:
                    if (c.chunk_meta or {}).get('qa_id') in qa_id_strs:
                        db.delete(c)
                db.flush()
                # M3: 从 Milvus + ES 删除（按条目当前密级路由到对应索引）
                secret_collection_del, secret_index_del = _secret_index_route(classification)
                delete_chunks_from_milvus(old_chunk_ids_to_delete, collection=secret_collection_del)
                delete_chunks_from_es(old_chunk_ids_to_delete, index=secret_index_del)
                logger.info(f"清理旧 QA chunks: {len(old_chunk_ids_to_delete)} 条")

            # 2. 创建新 chunk + 记录 question/answer 以便构造 embedding 文本
            new_chunks = []
            for qa in qa_list:
                chunk_content = f"Q: {qa.question}\nA: {qa.answer}"
                chunk = DocumentChunk(
                    knowledge_id=item_id,
                    chunk_index=-1,  # QA 对 chunk_index 用 -1 标记，区别于文档切片
                    content=chunk_content,
                    token_count=len(chunk_content),
                    chunk_meta={
                        "source_type": "qa",
                        "qa_id": str(qa.id),
                        "question": qa.question,
                        "answer": qa.answer,
                    },
                )
                db.add(chunk)
                new_chunks.append((chunk, chunk_content))
            db.flush()

            chunk_payload = [(str(c.id), text) for c, text in new_chunks]
            texts = [text for _, text in new_chunks]

        if not chunk_payload:
            return {"status": "success", "qa_count": 0}

        # 3. 调用 EmbeddingManager 向量化
        async def _embed():
            await embedding_manager.load_model()
            return await embedding_manager.embed_texts(texts)

        embeddings = asyncio.run(_embed())

        # 4. 写入 Milvus（A3: 含 classification/tenant_id 元数据；
        #    M3: secret 条目在物理隔离开启时写入 secret collection）
        secret_collection, secret_index = _secret_index_route(classification)
        milvus_rows = [
            {
                "chunk_id": chunk_payload[i][0],
                "embedding": embeddings[i],
                "classification": classification,
                "tenant_id": tenant_id,
                # P0-01: 写入 KB 归属，供密级 + KB 成员源头过滤
                "kb_id": str(kb_id) if kb_id else "",
            }
            for i in range(len(chunk_payload))
        ]
        milvus_n = upsert_chunks_to_milvus(milvus_rows, collection=secret_collection)

        # 5. 写入 ES（A3: 含 classification/tenant_id 元数据；M3: secret 条目写入 secret index）
        es_rows = [
            {
                "chunk_id": chunk_payload[i][0],
                "content": chunk_payload[i][1],
                "item_id": str(item_id),
                "knowledge_base_id": str(kb_id),
                "classification": classification,
                "tenant_id": tenant_id,
            }
            for i in range(len(chunk_payload))
        ]
        es_n = index_chunks_to_es(es_rows, index=secret_index)

        logger.info(
            f"QA 向量化完成: knowledge_id={knowledge_id}, QA 数: {len(chunk_payload)}, "
            f"Milvus: {milvus_n}, ES: {es_n}"
        )
        return {
            "status": "success",
            "qa_count": len(chunk_payload),
            "milvus_count": milvus_n,
            "es_count": es_n,
        }
    except Exception as e:
        logger.error(f"QA 向量化失败: knowledge_id={knowledge_id}, 错误: {e}")
        return {"status": "error", "error": str(e)}


@celery_app.task(name="cleanup_expired_query_cache")
def cleanup_expired_query_cache_task():
    """清理过期的语义缓存记录（每小时由 celery-beat 触发）

    两阶段清理：
    1. 按 expires_at 删除已过期记录
    2. 兜底 LRU：每 tenant+fingerprint 保留最新 max_entries 条，删除多余
    """
    from datetime import datetime

    from sqlalchemy import text

    from app.core.config import settings
    from app.models.knowledge import QueryCache
    with sync_session_scope() as db:
        # 阶段 1：删除已过期
        deleted_expired = db.query(QueryCache).filter(
            QueryCache.expires_at < datetime.utcnow()
        ).delete(synchronize_session=False)
        db.commit()

        # 阶段 2：兜底 LRU 配额管控
        max_entries = settings.SEMANTIC_CACHE_MAX_ENTRIES
        evicted = 0
        if max_entries > 0:
            try:
                result = db.execute(text(
                    "WITH ranked AS ("
                    "  SELECT id, ROW_NUMBER() OVER ("
                    "    PARTITION BY COALESCE(tenant_id::text, ''), fingerprint "
                    "    ORDER BY created_at DESC"
                    "  ) AS rn FROM query_cache"
                    ") "
                    "DELETE FROM query_cache WHERE id IN (SELECT id FROM ranked WHERE rn > :max_n) "
                    "RETURNING id"
                ), {"max_n": max_entries})
                evicted = result.rowcount or 0
                db.commit()
            except Exception as e:
                logger.warning(f"LRU 兜底清理失败: {e}")
                db.rollback()

        logger.info(f"清理语义缓存：过期 {deleted_expired} 条，LRU 兜底 {evicted} 条")
