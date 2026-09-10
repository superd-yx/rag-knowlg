"""权限/合规沙盘演示种子数据脚本（直连 + 全字段索引）

再造 3 篇密级文档并完整写入索引，使 /governance/preview-search 展示
「管理员多 / 受限用户被源头隔离」的真实对比效果：
  - internal     → 「公开流程手册(报销与审批流程)」  受限可见（restricted=1）
  - confidential → 「公司薪酬保密制度」              受限被隔离
  - secret       → 「高管任命决议」                  受限被隔离
  => 管理员视角命中 3 篇，受限视角仅 1 篇，blocked_docs=2

关键：现有 vectorize_chunks.py 写 Milvus 时不带 classification/tenant_id/kb_id
（缺省 internal/空串），会导致权限隔离失效且 tenant 为空召回不到。
本脚本显式写入全字段，保证密级过滤在源头生效。

幂等：按 (kb_id, title) 跳过已存在；每篇 chunk 均写入 PG + Milvus + ES。

用法:
    docker compose exec -T backend python scripts/seed_sandbox_demo.py
"""
import asyncio
import hashlib
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem
from app.models.user import Tenant, User

KB_NAME = "权限沙盘演示库"
TENANT_CODE = "default"
DEMO_QUERY = "公司薪酬保密制度与高管任命流程"

DOCS = [
    {
        "title": "公开流程手册（报销与审批流程）",
        "classification": "internal",
        "tags": ["流程", "审批", "制度"],
        "content": (
            "# 公开流程手册\n"
            "## 高管任命流程\n"
            "公司高管任免依据组织管理规程逐级审批，任命结果由总裁办公会审议后发文公示。\n"
            "## 报销审批流程\n"
            "员工费用报销需提交报销单，经部门负责人与财务依次审批，流程依据公司财务管理制度执行。\n"
            "## 员工入职流程\n"
            "新员工入职按人力资源制度办理，包括入职登记、账号开通与岗前培训。\n"
        ),
    },
    {
        "title": "公司薪酬保密制度",
        "classification": "confidential",
        "tags": ["薪酬", "保密", "HR"],
        "content": (
            "# 公司薪酬保密制度\n"
            "## 保密范围\n"
            "公司薪酬体系、个人工资、奖金与绩效薪酬属机密信息，仅限人力资源部及管理层查阅。\n"
            "## 保密要求\n"
            "禁止向无关人员透露薪酬数据，违反保密制度将按公司纪律处分。\n"
        ),
    },
    {
        "title": "高管任命决议",
        "classification": "secret",
        "tags": ["高管", "任命", "干部"],
        "content": (
            "# 高管任命决议\n"
            "## 高管任命流程\n"
            "公司高管任命流程属绝密级干部管理决策，任免需由董事会审批并形成决议文件。\n"
            "## 任免程序与保密控制\n"
            "高管任命决议及组织调整流程仅限授权人员查阅，审批记录严格保密，外传视为严重违规。\n"
        ),
    },
]


def split_chunks(content: str, title: str) -> list[tuple[str, dict]]:
    """按 Markdown 二级标题(##)分块，保留章节路径作为 chunk_meta.section。"""
    chunks: list[tuple[str, dict]] = []
    current_lines: list[str] = []
    current_section: str | None = None

    def flush() -> None:
        nonlocal current_lines, current_section
        text = "\n".join(current_lines).strip()
        if text:
            chunks.append((text, {"title": title, "section": current_section}))
        current_lines, current_section = [], None

    for line in content.splitlines():
        if line.startswith("## "):
            flush()
            current_section = line[3:].strip()
            current_lines.append(line)
        else:
            current_lines.append(line)
    flush()
    return chunks


async def main() -> None:
    async with async_session_factory() as db:
        tenant = (
            await db.execute(select(Tenant).where(Tenant.code == TENANT_CODE))
        ).scalar_one()
        admin = (
            await db.execute(select(User).where(User.username == "admin"))
        ).scalar_one()
        tenant_id = str(tenant.id)

        # 1. 知识库（幂等）
        kb = (
            await db.execute(select(KnowledgeBase).where(KnowledgeBase.name == KB_NAME))
        ).scalar_one_or_none()
        if kb is None:
            kb = KnowledgeBase(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                name=KB_NAME,
                description="权限/合规沙盘演示密级文档（internal/confidential/secret）",
                category="governance_demo",
                chunk_strategy="default",
                embedding_model="BGE-M3",
                status="active",
                doc_count=0,
                chunk_count=0,
                default_classification="internal",
                created_by=admin.id,
            )
            db.add(kb)
            await db.flush()
            print(f"[KB] 创建: {KB_NAME} id={kb.id}")
        else:
            print(f"[KB] 复用: {KB_NAME} id={kb.id}")
        kb_id = str(kb.id)

        # 2. 知识条目 + 切片（同一标题幂等；内容变化时更新并重建切片）
        for d in DOCS:
            item = (
                await db.execute(
                    select(KnowledgeItem).where(
                        KnowledgeItem.kb_id == kb.id, KnowledgeItem.title == d["title"]
                    )
                )
            ).scalar_one_or_none()
            if item is not None and (item.content or "") == d["content"]:
                print(f"[跳过] 已存在且内容一致: {d['title']}")
                continue
            if item is None:
                item = KnowledgeItem(
                    id=uuid.uuid4(),
                    kb_id=kb.id,
                    title=d["title"],
                    content=d["content"],
                    content_type="document",
                    file_type="md",
                    file_size=len(d["content"].encode("utf-8")),
                    tags=d["tags"],
                    classification=d["classification"],
                    status="approved",
                    version=1,
                    content_hash=hashlib.sha256(d["content"].encode("utf-8")).hexdigest(),
                    created_by=admin.id,
                )
                db.add(item)
                await db.flush()
                print(f"[新增] {d['title']} (密级={d['classification']})")
            else:
                # 内容变化：更新字段并清空旧切片
                old_chunks = (
                    await db.execute(
                        select(DocumentChunk).where(
                            DocumentChunk.knowledge_id == item.id
                        )
                    )
                ).scalars().all()
                for ch in old_chunks:
                    await db.delete(ch)
                item.content = d["content"]
                item.tags = d["tags"]
                item.classification = d["classification"]
                item.status = "approved"
                item.content_hash = hashlib.sha256(
                    d["content"].encode("utf-8")
                ).hexdigest()
                print(f"[更新] {d['title']} (密级={d['classification']})")
            # 重建切片
            for ci, (txt, meta) in enumerate(split_chunks(d["content"], d["title"])):
                db.add(
                    DocumentChunk(
                        id=uuid.uuid4(),
                        knowledge_id=item.id,
                        chunk_index=ci,
                        content=txt,
                        token_count=len(txt),
                        chunk_meta=meta,
                    )
                )
        await db.commit()

        # 3. 收集本 KB 全部 approved chunks 用于向量化
        rows = (
            await db.execute(
                select(
                    DocumentChunk.content,
                    DocumentChunk.id,
                    DocumentChunk.knowledge_id,
                    KnowledgeItem.classification,
                )
                .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                .where(
                    KnowledgeItem.kb_id == kb.id,
                    KnowledgeItem.status == "approved",
                )
            )
        ).all()
        print(f"[索引] 待向量化本 KB chunks: {len(rows)}")

        # 4. 向量化（BGE-M3 CPU，首次加载较慢）
        from app.rag.embedding import EmbeddingManager
        from app.rag.milvus_client import upsert_chunks_to_milvus

        texts = [(r.content or "")[:2000] for r in rows]
        embedder = EmbeddingManager()
        embeddings = await embedder.embed_texts(texts)
        print(f"[索引] 向量化完成 {len(embeddings)} 条")

        # 5. 写入 Milvus（显式带全字段：classification/tenant_id/kb_id）
        milvus_chunks = [
            {
                "chunk_id": str(r.id),
                "embedding": emb,
                "classification": r.classification,
                "tenant_id": tenant_id,
                "kb_id": kb_id,
            }
            for r, emb in zip(rows, embeddings)
        ]
        n_mv = upsert_chunks_to_milvus(milvus_chunks)
        print(f"[Milvus] 写入 {n_mv} 条（classification/tenant_id/kb_id 全字段）")

        # 6. 写入 ES（classification/tenant_id/knowledge_base_id）
        from app.rag.es_client import es_client, index_chunks_to_es

        if es_client.get_client() is None:
            es_client._connect()
        es_client.ensure_index()
        es_chunks = [
            {
                "chunk_id": str(r.id),
                "content": (r.content or "")[:2000],
                "item_id": str(r.knowledge_id),
                "knowledge_base_id": kb_id,
                "classification": r.classification,
                "tenant_id": tenant_id,
            }
            for r in rows
        ]
        n_es = index_chunks_to_es(es_chunks)
        print(f"[ES] 索引 {n_es} 条（classification/tenant_id/knowledge_base_id 全字段）")

        # 7. 验证（可选）：真实混合检索双视角对比
        verify = len(sys.argv) > 1 and sys.argv[1] in ("--verify",)
        if verify:
            await verify_retrieval(DEMO_QUERY, tenant_id)
        else:
            print("\n提示：造数完成。运行 `--verify` 可本地验证检索隔离效果。")


async def verify_retrieval(query: str, tenant_id: str) -> None:
    from app.rag.retriever import HybridRetriever

    admin_ctx = {
        "user_id": str(uuid.uuid4()),
        "role": "super_admin",
        "tenant_id": tenant_id,
        "kb_memberships": "*",
    }
    restricted_ctx = {
        "user_id": "preview-restricted-user",
        "role": "user",
        "tenant_id": tenant_id,
        "kb_memberships": [],
    }
    r = HybridRetriever()
    admin_res = await r.retrieve(query, top_k=10, user_context=admin_ctx)
    restricted_res = await r.retrieve(query, top_k=10, user_context=restricted_ctx)
    print("\n===== 隔离效果验证 =====")
    print(f"管理员视角命中 {len(admin_res)} 条:")
    for d in admin_res:
        print(f"  - {d.get('title','?')} [{d.get('classification')}] score={d.get('relevance_score')}")
    print(f"受限用户视角命中 {len(restricted_res)} 条:")
    for d in restricted_res:
        print(f"  - {d.get('title','?')} [{d.get('classification')}] score={d.get('relevance_score')}")
    admin_titles = {d.get("title") for d in admin_res}
    restricted_titles = {d.get("title") for d in restricted_res}
    blocked = [
        t for t in admin_titles - restricted_titles
        if any(d.get("classification") in ("confidential", "secret") for d in admin_res if d.get("title") == t)
    ]
    print(f"被隔离(管理员可见/受限不可见)文档: {blocked}")


if __name__ == "__main__":
    asyncio.run(main())