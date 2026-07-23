"""启动时幂等创建 Milvus collection + ES index"""
from app.rag.milvus_client import milvus_client
from app.rag.es_client import es_client


def init_all_indexes():
    """初始化所有向量/搜索索引（幂等）"""
    try:
        milvus_client.ensure_collection()
        print("[init_indexes] Milvus collection ready")
    except Exception as e:
        print(f"[init_indexes] Milvus init failed: {e}")
    try:
        es_client.ensure_index()
        print("[init_indexes] ES index ready")
    except Exception as e:
        print(f"[init_indexes] ES init failed: {e}")


if __name__ == "__main__":
    init_all_indexes()
