"""合规报表业务实体维度测试（Task 10）

覆盖 by_business_entity 维度：
1. 报表 summary 含 by_business_entity 字段
2. 按 count 降序排序
3. TOP10 限制
4. 排除 resource_type/resource_id 为 null 的记录

手动触发方式：直接调用 _build_report_summary（通过 AsyncSession.run_sync 复用同一连接，
使测试插入的数据对同步 session 可见）。
"""
import uuid
from datetime import datetime, timedelta, timezone

from app.models.analytics import AuditLog
from app.workers.audit_task import _build_report_summary


def _make_log(
    *,
    resource_type=None,
    resource_id=None,
    action="update",
    created_at=None,
    user_id=None,
):
    """构造一条 AuditLog"""
    return AuditLog(
        user_id=user_id or uuid.uuid4(),
        tenant_id=None,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip_address="127.0.0.1",
        user_agent="test-agent",
        detail={"status": 200, "path": "/test", "method": "PUT", "duration_ms": 10},
        created_at=created_at,
    )


async def test_report_contains_by_business_entity(test_db):
    """插入若干 audit_logs（不同 resource_type+resource_id）→ 触发报表 → 校验 by_business_entity 存在"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    start = now - timedelta(hours=1)
    end = now + timedelta(hours=1)

    for rt in ("knowledge", "drawing", "recipe"):
        test_db.add(_make_log(
            resource_type=rt,
            resource_id=uuid.uuid4(),
            created_at=now,
        ))
    await test_db.commit()

    summary = await test_db.run_sync(_build_report_summary, start, end)
    assert "by_business_entity" in summary
    assert isinstance(summary["by_business_entity"], list)
    assert len(summary["by_business_entity"]) == 3
    for item in summary["by_business_entity"]:
        assert "resource_type" in item
        assert "resource_id" in item
        assert "count" in item


async def test_by_business_entity_sorted_desc(test_db):
    """插入已知 count 的 logs → 触发报表 → 校验 by_business_entity 按 count 降序"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    start = now - timedelta(hours=1)
    end = now + timedelta(hours=1)

    ent_a = uuid.uuid4()
    ent_b = uuid.uuid4()
    ent_c = uuid.uuid4()
    for _ in range(3):
        test_db.add(_make_log(resource_type="knowledge", resource_id=ent_a, created_at=now))
    for _ in range(5):
        test_db.add(_make_log(resource_type="knowledge", resource_id=ent_b, created_at=now))
    for _ in range(2):
        test_db.add(_make_log(resource_type="drawing", resource_id=ent_c, created_at=now))
    await test_db.commit()

    summary = await test_db.run_sync(_build_report_summary, start, end)
    entities = summary["by_business_entity"]
    counts = [e["count"] for e in entities]
    assert counts == sorted(counts, reverse=True)
    # 期望 B(5) > A(3) > C(2)
    assert entities[0]["resource_id"] == str(ent_b)
    assert entities[0]["count"] == 5
    assert entities[1]["resource_id"] == str(ent_a)
    assert entities[1]["count"] == 3
    assert entities[2]["resource_id"] == str(ent_c)
    assert entities[2]["count"] == 2


async def test_by_business_entity_top10_limit(test_db):
    """插入 >10 个不同实体 → 触发报表 → 校验 by_business_entity 长度 ≤ 10"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    start = now - timedelta(hours=1)
    end = now + timedelta(hours=1)

    for _ in range(12):
        test_db.add(_make_log(
            resource_type="knowledge",
            resource_id=uuid.uuid4(),
            created_at=now,
        ))
    await test_db.commit()

    summary = await test_db.run_sync(_build_report_summary, start, end)
    assert len(summary["by_business_entity"]) <= 10


async def test_by_business_entity_excludes_null(test_db):
    """插入 resource_type/resource_id 为 null 的 logs → 触发报表 → 校验 by_business_entity 不含 null 项"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    start = now - timedelta(hours=1)
    end = now + timedelta(hours=1)

    valid_rid = uuid.uuid4()
    # 有效实体
    test_db.add(_make_log(resource_type="knowledge", resource_id=valid_rid, created_at=now))
    # 两者均为 null
    test_db.add(_make_log(resource_type=None, resource_id=None, created_at=now))
    # 仅 resource_id 为 null
    test_db.add(_make_log(resource_type="knowledge", resource_id=None, created_at=now))
    # 仅 resource_type 为 null
    test_db.add(_make_log(resource_type=None, resource_id=uuid.uuid4(), created_at=now))
    await test_db.commit()

    summary = await test_db.run_sync(_build_report_summary, start, end)
    entities = summary["by_business_entity"]
    assert len(entities) == 1
    assert entities[0]["resource_type"] == "knowledge"
    assert entities[0]["resource_id"] == str(valid_rid)
