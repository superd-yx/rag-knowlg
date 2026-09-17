"""文档解析异步任务（DEPRECATED，Task 9 / P1-13 数据治理中台已收口）

旧实现：parse_document_task（解析）→ embed_chunks_task（向量化）的 parse→embed 直连链路。

- 自 P1-13 起，上传/建库入口默认切换为治理中台链路
  run_pipeline → publish（版本/效期/密级/向量/图谱/审批联动 + 血缘）；
- 本模块保留不删（Step2 双跑比对基线 + Step3 回滚兼容），仅当
  GOVERNANCE_ENABLE=false 时由旧路径调用；
- generate_qa_pairs_task（旧 QA 生成）由 pipeline.qa_gen（Task 8）收口替代。
"""
import asyncio
import hashlib
import uuid

from app.api.v1.knowledge import chunk_document, extract_chunk_meta, parse_document_content
from app.core.item_status_machine import InvalidTransitionError, transition_status
from app.core.logging import logger
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem, QAPair
from app.rag.qa_generator import qa_generator
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope


def _to_uuid(value) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


@celery_app.task(name="parse_document")
def parse_document_task(document_id: str, file_path: str, file_type: str):
    """异步解析文档（DEPRECATED：仅 GOVERNANCE_ENABLE=false 回滚路径调用）

    读取文件 -> 解析文本 -> 切片 -> 写入 document_chunks -> 更新状态

    复用 app.api.v1.knowledge 中的 parse_document_content / chunk_document 逻辑。
    """
    logger.info(f"[deprecated] parse_document_task 被调用（旧路径），document_id={document_id}")
    item_id = _to_uuid(document_id)
    try:
        # 1. 读取文件二进制内容
        with open(file_path, "rb") as f:
            content_bytes = f.read()

        # 2. 解析为文本（parse_document_content 是 async def，用 asyncio.run 调用）
        ext = (file_type or "").lower()
        text = asyncio.run(parse_document_content(content_bytes, ext, file_path))

        # 3. 切片（读取知识库配置的切片策略，未配置则走 default）
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is None:
                raise ValueError(f"KnowledgeItem 不存在: {document_id}")
            kb = db.get(KnowledgeBase, item.kb_id) if item.kb_id else None
            strategy = (kb.chunk_strategy if kb and kb.chunk_strategy else "default")

        chunks_text = chunk_document(text, strategy=strategy)
        logger.info(f"文档 {document_id} 使用切片策略: {strategy}, 切片数: {len(chunks_text)}")

        # 4. 写入 document_chunks + 更新 KnowledgeItem 状态
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is None:
                raise ValueError(f"KnowledgeItem 不存在: {document_id}")

            # 重试场景：清理旧切片
            db.query(DocumentChunk).filter(
                DocumentChunk.knowledge_id == item_id
            ).delete()

            for idx, ct in enumerate(chunks_text):
                chunk_meta = extract_chunk_meta(ct, idx, text)
                # 合并来源信息
                chunk_meta["source"] = "parse_document_task"
                chunk_meta["file_type"] = ext
                # v12 B-1: 来源标记（parse_source）随 chunk_meta 透出，供检索/前端标注解析来源
                if "[OCR 识别结果]" in ct:
                    chunk_meta["parse_source"] = "ocr"
                elif "[表格]" in ct:
                    chunk_meta["parse_source"] = "table"
                else:
                    chunk_meta["parse_source"] = "text"
                db.add(DocumentChunk(
                    knowledge_id=item_id,
                    chunk_index=idx,
                    content=ct,
                    token_count=len(ct),  # 简易 token 估算
                    chunk_meta=chunk_meta,
                ))

            item.content = text
            try:
                item.status = transition_status(item.status, "parsed")
            except InvalidTransitionError as e:
                logger.warning(f"状态迁移被拒绝，保留原状态: {e}")
            # 内容哈希：基于切片内容拼接计算，与向量化粒度一致；
            # vector_hash 保持不变（不相等）→ 下次 embed 必然执行
            item.content_hash = hashlib.sha256("\n".join(chunks_text).encode("utf-8")).hexdigest()
            # 阶段推进 + 质量评估（旧链路兜底；防御性，异常仅 warning 不阻断）
            try:
                from app.services.doc_quality import evaluate_document_quality_sync
                from app.services.document_lifecycle import advance_lifecycle_to
                advance_lifecycle_to(item, "processing")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[deprecated] parse 阶段置 processing 失败（静默）: {e}")
            try:
                from app.services.doc_quality import evaluate_document_quality_sync
                evaluate_document_quality_sync(item_id)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[deprecated] parse 质量评估失败（静默）: {e}")

        logger.info(f"文档解析完成: {document_id}, 切片数: {len(chunks_text)}")

        # 解析成功后自动触发向量化任务（构成 parse -> embed 任务链）
        try:
            from app.workers.embedding_task import embed_chunks_task
            embed_chunks_task.delay(document_id)
            logger.info(f"已触发向量化任务: {document_id}")
        except Exception as trigger_err:
            # 触发失败不影响 parse 已完成的事实，仅记录错误
            logger.error(f"触发向量化任务失败: {document_id}, {trigger_err}")

        return {"status": "success", "document_id": document_id, "chunk_count": len(chunks_text)}
    except Exception as e:
        logger.error(f"文档解析失败: {document_id}, 错误: {e}")
        _mark_item_failed(item_id)
        return {"status": "error", "document_id": document_id, "error": str(e)}


@celery_app.task(name="generate_qa_pairs")
def generate_qa_pairs_task(knowledge_id: str):
    """异步生成问答对（DEPRECATED：旧 QA 生成，由 pipeline.qa_gen（Task 8）收口替代）

    保留兼容既有接口调用；新链路使用 app.rag.pipeline.qa_gen.generate_qa/persist_qa_pairs。
    """
    logger.info(f"[deprecated] generate_qa_pairs_task 被调用（旧 QA 生成路径），knowledge_id={knowledge_id}")
    item_id = _to_uuid(knowledge_id)
    try:
        # 1. 拉取所有 chunks
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is None:
                raise ValueError(f"KnowledgeItem 不存在: {knowledge_id}")

            chunks = (
                db.query(DocumentChunk)
                .filter(DocumentChunk.knowledge_id == item_id)
                .order_by(DocumentChunk.chunk_index.asc())
                .all()
            )
            chunk_data = [(c.id, c.content) for c in chunks]

        if not chunk_data:
            logger.warning(f"无切片可生成问答对: {knowledge_id}")
            return {"status": "success", "knowledge_id": knowledge_id, "qa_count": 0}

        # 2. 调用 QAGenerator 生成 QA 对（generate_qa_pairs 是 async def）
        async def _gen_all():
            results = []
            for chunk_id, content in chunk_data:
                metadata = {"title": item.title} if item else {}
                pairs = await qa_generator.generate_qa_pairs(content, metadata)
                for p in pairs:
                    results.append({
                        "chunk_id": chunk_id,
                        "question": p.get("question", ""),
                        "answer": p.get("answer", ""),
                        "qa_type": p.get("qa_type"),
                        "quality_score": p.get("quality_score"),
                    })
            return results

        qa_rows = asyncio.run(_gen_all())

        # 2.5 [P2] 跨 chunk 全局 QA 生成
        try:
            chunk_texts = [ct for _, ct in chunk_data]
            global_qas = asyncio.run(qa_generator.generate_global_qa(
                chunk_texts,
                metadata={"title": item.title} if item else {},
            ))
            for gq in global_qas:
                qa_rows.append({
                    "chunk_id": None,  # 全局 QA 不属于特定 chunk
                    "question": gq.get("question", ""),
                    "answer": gq.get("answer", ""),
                    "qa_type": gq.get("qa_type"),
                    "quality_score": gq.get("quality_score"),
                })
            if global_qas:
                logger.info(f"全局 QA 生成完成: {knowledge_id}, 数量: {len(global_qas)}")
        except Exception as e:
            logger.warning(f"全局 QA 生成失败: {knowledge_id}, {e}")

        # 3. 写入 qa_pairs 表
        with sync_session_scope() as db:
            for row in qa_rows:
                db.add(QAPair(
                    knowledge_id=item_id,
                    question=row["question"],
                    answer=row["answer"],
                    qa_type=row["qa_type"],
                    quality_score=row["quality_score"],
                    source_chunk_id=row["chunk_id"],
                    status="pending_review",
                ))

        logger.info(f"问答对生成完成: {knowledge_id}, 数量: {len(qa_rows)}")
        return {"status": "success", "knowledge_id": knowledge_id, "qa_count": len(qa_rows)}
    except Exception as e:
        logger.error(f"问答对生成失败: {knowledge_id}, 错误: {e}")
        return {"status": "error", "error": str(e)}


def _mark_item_failed(item_id: uuid.UUID):
    """异常时将 KnowledgeItem.status 置为 failed（独立 session，避免事务污染）"""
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
