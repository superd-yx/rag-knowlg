"""治理文档详情接口 process_methods 单元测试

覆盖 governance_document_detail 返回的 process_methods / chunk_count / qa_pair_count：
- fulltext_chunking（普通切片：chunk_meta.source_type != 'qa'）
- qa_generation（QAPair 行）
- 两者兼有 / 均无

注意：SQLite 的 JSON `->>` 对缺失键返回 NULL，`NULL != 'qa'` 判等为假，
故 chunk_meta 无 source_type 的普通切片不会被计入 chunk_count。因此「仅切片」
用例显式给普通切片 chunk_meta.source_type='text'，与生产解析链 extract_chunk_meta
的产出（text/heading/table）保持一致。
"""
from app.models.knowledge import DocumentChunk, QAPair

from tests.unit.test_governance_helpers import (
    gov_admin_client,
    seed_knowledge_item,
    seed_tenant_kb,
)


async def _new_item(test_db):
    kb_id = await seed_tenant_kb(test_db)
    return await seed_knowledge_item(test_db, kb_id)


async def _detail(client, kid):
    resp = await client.get(f"/api/v1/governance/documents/{kid}")
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _normal_chunk(kid):
    return DocumentChunk(
        knowledge_id=kid, chunk_index=0, content="正文", token_count=2,
        chunk_meta={"source_type": "text"},
    )


async def test_process_methods_chunk_only(gov_admin_client, test_db):
    """仅普通切片 → fulltext_chunking，chunk_count>=1，qa_pair_count==0"""
    kid = await _new_item(test_db)
    test_db.add(_normal_chunk(kid))
    await test_db.flush()

    data = await _detail(gov_admin_client, kid)
    assert data["process_methods"] == ["fulltext_chunking"]
    assert data["chunk_count"] >= 1
    assert data["qa_pair_count"] == 0


async def test_process_methods_qa_only(gov_admin_client, test_db):
    """仅 QAPair → qa_generation，qa_pair_count==1，chunk_count==0"""
    kid = await _new_item(test_db)
    test_db.add(QAPair(
        knowledge_id=kid, question="问题", answer="答案",
        qa_type="factual", quality_score=0.8, status="approved",
    ))
    await test_db.flush()

    data = await _detail(gov_admin_client, kid)
    assert data["process_methods"] == ["qa_generation"]
    assert data["qa_pair_count"] == 1
    assert data["chunk_count"] == 0


async def test_process_methods_both(gov_admin_client, test_db):
    """普通切片 + QAPair → 两者皆有"""
    kid = await _new_item(test_db)
    test_db.add(_normal_chunk(kid))
    test_db.add(QAPair(
        knowledge_id=kid, question="问题", answer="答案",
        qa_type="factual", quality_score=0.8, status="approved",
    ))
    await test_db.flush()

    data = await _detail(gov_admin_client, kid)
    assert data["process_methods"] == ["fulltext_chunking", "qa_generation"]
    assert data["chunk_count"] == 1
    assert data["qa_pair_count"] == 1


async def test_process_methods_none(gov_admin_client, test_db):
    """无切片无 QA → process_methods==[]"""
    kid = await _new_item(test_db)
    await test_db.flush()

    data = await _detail(gov_admin_client, kid)
    assert data["process_methods"] == []
    assert data["chunk_count"] == 0
    assert data["qa_pair_count"] == 0


async def test_detail_self_heals_stale_chunk_count_issue(gov_admin_client, test_db):
    """快照含「无切片」陈旧项但实际已有切片 → 详情接口重算消除"""
    from app.models.governance import DocumentQuality

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(
        test_db, kb_id, status="approved", content="测试内容段落。" * 30
    )
    test_db.add(DocumentChunk(knowledge_id=item_id, chunk_index=0, content="切片内容一。" * 10))
    test_db.add(DocumentChunk(knowledge_id=item_id, chunk_index=1, content="切片内容二。" * 10))
    test_db.add(DocumentQuality(
        knowledge_id=item_id, total_score=0.5, grade="medium", issue_count=1,
        dimensions={
            "retrievability": {
                "score": 0.0, "weight": 0.2, "label": "可检索性",
                "issues": [{
                    "dimension": "retrievability", "idx": 0, "severity": "high",
                    "description": "无切片（未生成 DocumentChunk）", "deduction": 1.0,
                    "location": "document_chunks", "rule": "chunk_count",
                }],
            }
        },
    ))
    await test_db.flush()

    resp = await gov_admin_client.get(f"/api/v1/governance/documents/{item_id}")
    assert resp.status_code == 200
    issues = resp.json()["data"]["issues"]
    assert not any("无切片" in i.get("description", "") for i in issues)