"""
文档解析异步任务
"""
from app.workers.celery_app import celery_app
from app.core.logging import logger


@celery_app.task(name="parse_document")
def parse_document_task(document_id: str, file_path: str, file_type: str):
    """异步解析文档"""
    logger.info(f"开始解析文档: {document_id}, 类型: {file_type}")
    try:
        # TODO: 实际文档解析 + 向量化入库
        logger.info(f"文档解析完成: {document_id}")
        return {"status": "success", "document_id": document_id}
    except Exception as e:
        logger.error(f"文档解析失败: {document_id}, 错误: {e}")
        return {"status": "error", "document_id": document_id, "error": str(e)}


@celery_app.task(name="generate_qa_pairs")
def generate_qa_pairs_task(knowledge_id: str):
    """异步生成问答对"""
    logger.info(f"开始生成问答对: {knowledge_id}")
    try:
        # TODO: 实际问答对生成
        return {"status": "success", "knowledge_id": knowledge_id}
    except Exception as e:
        logger.error(f"问答对生成失败: {knowledge_id}, 错误: {e}")
        return {"status": "error", "error": str(e)}