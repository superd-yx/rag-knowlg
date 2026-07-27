"""保留策略制造业合规增强测试（Task 11）

覆盖：
1. user 级 hold 跳过清理
2. resource 级 hold 跳过清理
3. permanent_resource_types 跳过清理
4. hold 解除后正常清理
5. 归档文件生成 .sha256 签名
6. WORM 模式防止覆盖
7. download API 返回 X-Archive-Sha256 头
8. hold CRUD API（list/create/delete + 校验）
9. active-check API（user/resource/过期）
10. update_retention permanent_resource_types 持久化

手动触发方式：直接调用 _run_retention_cleanup（通过 AsyncSession.run_sync 复用同一连接，
使测试插入的数据对同步 session 可见）。
"""
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, func, delete

from app.core.config import settings
from app.core.security import get_current_user
from app.main import app
from app.models.analytics import AuditLog
from app.models.audit import AuditRetentionHold, AuditReport
from app.models.ops import OpsConfig
from app.workers.audit_task import _run_retention_cleanup


SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
    "username": "admin",
}


# ============================================================
# Fixtures
# ============================================================

@pytest.fixture
def admin_client(client):
    """注入 super_admin 上下文（绕过 audit:view / ops:config 权限校验）"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    yield client
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def archive_dir(tmp_path, monkeypatch):
    """重定向归档输出目录到临时路径，关闭 WORM 模式"""
    monkeypatch.setattr(settings, "AUDIT_REPORT_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "AUDIT_ARCHIVE_WORM_ENABLED", False)
    yield tmp_path


# ============================================================
# Helpers
# ============================================================

def _make_log(*, user_id=None, resource_type=None, resource_id=None,
              action="update", days_ago=100):
    """构造一条过期的 AuditLog（默认 100 天前，超过 30 天保留期）"""
    created = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days_ago)
    return AuditLog(
        user_id=user_id,
        tenant_id=None,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        ip_address="127.0.0.1",
        user_agent="test-agent",
        detail={"status": 200, "path": "/test", "method": "PUT", "duration_ms": 10},
        created_at=created,
    )


async def _set_config(test_db, **kwargs):
    """写入 ops_config.audit.{key} = value（JSON 列）"""
    for key, value in kwargs.items():
        existing = (await test_db.execute(
            select(OpsConfig).where(
                OpsConfig.category == "audit",
                OpsConfig.key == key,
            )
        )).scalar_one_or_none()
        if existing:
            existing.value = value
        else:
            test_db.add(OpsConfig(category="audit", key=key, value=value))
    await test_db.commit()


async def _count_logs(test_db) -> int:
    return (await test_db.execute(select(func.count()).select_from(AuditLog))).scalar() or 0


async def _remaining_logs(test_db):
    return (await test_db.execute(select(AuditLog))).scalars().all()


# ============================================================
# 1. user 级 hold 跳过清理
# ============================================================

async def test_user_hold_skips_cleanup(test_db, archive_dir):
    """user 级 hold：被 hold 用户的审计日志不被清理，其他用户正常归档"""
    held_user = uuid.uuid4()
    other_user = uuid.uuid4()

    test_db.add(_make_log(user_id=held_user))
    test_db.add(_make_log(user_id=other_user))
    await test_db.commit()

    test_db.add(AuditRetentionHold(
        user_id=held_user,
        hold_type="user",
        reason="诉讼保留",
        expires_at=None,
    ))
    await test_db.commit()

    await _set_config(test_db, retention_days=30)
    await test_db.run_sync(_run_retention_cleanup)

    remaining = await _remaining_logs(test_db)
    assert len(remaining) == 1, "被 hold 用户的日志应保留，其他应清理"
    assert remaining[0].user_id == held_user


# ============================================================
# 2. resource 级 hold 跳过清理
# ============================================================

async def test_resource_hold_skips_cleanup(test_db, archive_dir):
    """resource 级 hold：被 hold 资源的审计日志不被清理"""
    held_rid = uuid.uuid4()
    other_rid = uuid.uuid4()

    test_db.add(_make_log(resource_type="knowledge", resource_id=held_rid))
    test_db.add(_make_log(resource_type="knowledge", resource_id=other_rid))
    await test_db.commit()

    test_db.add(AuditRetentionHold(
        resource_type="knowledge",
        resource_id=held_rid,
        hold_type="resource",
        reason="诉讼保留",
        expires_at=None,
    ))
    await test_db.commit()

    await _set_config(test_db, retention_days=30)
    await test_db.run_sync(_run_retention_cleanup)

    remaining = await _remaining_logs(test_db)
    assert len(remaining) == 1
    assert remaining[0].resource_id == held_rid


# ============================================================
# 3. permanent_resource_types 跳过清理
# ============================================================

async def test_permanent_resource_types_skips_cleanup(test_db, archive_dir):
    """permanent_resource_types 配置的资源类型不被清理"""
    test_db.add(_make_log(resource_type="drawing"))
    test_db.add(_make_log(resource_type="recipe"))
    test_db.add(_make_log(resource_type="knowledge"))
    test_db.add(_make_log(resource_type=None))
    await test_db.commit()

    await _set_config(
        test_db,
        retention_days=30,
        permanent_resource_types=["drawing", "recipe"],
    )
    await test_db.run_sync(_run_retention_cleanup)

    remaining = await _remaining_logs(test_db)
    remaining_types = sorted(
        [r.resource_type for r in remaining], key=lambda x: x or ""
    )
    assert len(remaining) == 2
    assert "drawing" in remaining_types
    assert "recipe" in remaining_types
    assert "knowledge" not in remaining_types
    assert None not in remaining_types


# ============================================================
# 4. hold 解除后正常清理
# ============================================================

async def test_hold_released_then_cleanup(test_db, archive_dir):
    """hold 期间日志保留，hold 解除后下次清理正常归档删除"""
    held_user = uuid.uuid4()
    test_db.add(_make_log(user_id=held_user))
    await test_db.commit()

    hold = AuditRetentionHold(
        user_id=held_user,
        hold_type="user",
        reason="诉讼保留",
        expires_at=None,
    )
    test_db.add(hold)
    await test_db.commit()
    hold_id = hold.id

    await _set_config(test_db, retention_days=30)
    await test_db.run_sync(_run_retention_cleanup)
    assert await _count_logs(test_db) == 1, "hold 期间日志应保留"

    # 解除 hold
    await test_db.execute(
        delete(AuditRetentionHold).where(AuditRetentionHold.id == hold_id)
    )
    await test_db.commit()

    await test_db.run_sync(_run_retention_cleanup)
    assert await _count_logs(test_db) == 0, "hold 解除后日志应被清理"


# ============================================================
# 5. 归档文件生成 .sha256 签名
# ============================================================

async def test_archive_generates_sha256(test_db, archive_dir):
    """归档完成后生成 .sha256 签名清单文件，哈希值与归档文件一致"""
    test_db.add(_make_log(resource_type="knowledge", resource_id=uuid.uuid4()))
    await test_db.commit()

    await _set_config(test_db, retention_days=30)
    await test_db.run_sync(_run_retention_cleanup)

    archive_files = [
        f for f in os.listdir(archive_dir)
        if f.startswith("archive_") and f.endswith(".json")
    ]
    assert len(archive_files) == 1, "应生成 1 个归档文件"
    archive_file = os.path.join(archive_dir, archive_files[0])

    sha_file = f"{archive_file}.sha256"
    assert os.path.exists(sha_file), "应生成 .sha256 签名文件"

    with open(sha_file, "r", encoding="utf-8") as f:
        content = f.read().strip()
    assert content.startswith("sha256:"), "签名文件应以 sha256: 开头"
    hash_part = content.split("sha256:", 1)[1].split()[0]
    assert len(hash_part) == 64, "SHA-256 哈希应为 64 位 hex"

    with open(archive_file, "rb") as f:
        expected = hashlib.sha256(f.read()).hexdigest()
    assert hash_part == expected, "签名文件哈希应与归档文件实际哈希一致"


# ============================================================
# 6. WORM 模式防止覆盖
# ============================================================

class _FixedDateTime(datetime):
    """固定时间替身，控制归档文件名时间戳

    now() 返回固定时间 2026-01-01 12:00:00，使归档文件名为
    archive_20260101_120000.json，可预先创建同名文件触发 WORM 跳过。
    """
    _fixed = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls._fixed.replace(tzinfo=None)
        return cls._fixed

    @classmethod
    def fromisoformat(cls, s):
        return datetime.fromisoformat(s)


async def test_worm_mode_prevents_overwrite(test_db, archive_dir, monkeypatch):
    """WORM 模式下归档文件已存在时跳过写入，不删除记录"""
    from app.workers import audit_task

    monkeypatch.setattr(audit_task, "datetime", _FixedDateTime)

    # 预创建归档文件（模拟已存在归档）
    archive_name = "archive_20260101_120000.json"
    archive_path = os.path.join(archive_dir, archive_name)
    original_content = '{"existing": true}'
    with open(archive_path, "w", encoding="utf-8") as f:
        f.write(original_content)

    # 启用 WORM
    monkeypatch.setattr(settings, "AUDIT_ARCHIVE_WORM_ENABLED", True)

    # 插入一条过期日志（2025-09-01 早于 cutoff 2025-12-02）
    test_db.add(AuditLog(
        user_id=uuid.uuid4(),
        tenant_id=None,
        action="update",
        resource_type="knowledge",
        resource_id=uuid.uuid4(),
        ip_address="127.0.0.1",
        user_agent="test-agent",
        detail={"status": 200, "path": "/test", "method": "PUT", "duration_ms": 10},
        created_at=datetime(2025, 9, 1),
    ))
    await test_db.commit()
    assert await _count_logs(test_db) == 1

    await _set_config(test_db, retention_days=30)
    await test_db.run_sync(_run_retention_cleanup)

    # WORM 跳过：日志未被删除
    assert await _count_logs(test_db) == 1, "WORM 模式不应删除记录"

    # 归档文件内容未被覆盖
    with open(archive_path, "r", encoding="utf-8") as f:
        assert f.read() == original_content, "WORM 模式不应覆盖已存在文件"

    # 不应生成 .sha256 签名文件
    assert not os.path.exists(f"{archive_path}.sha256"), \
        "WORM 跳过时不应生成签名文件"

    # 不应创建 AuditReport 记录
    report_count = (await test_db.execute(
        select(func.count()).select_from(AuditReport)
        .where(AuditReport.period_type == "archive")
    )).scalar() or 0
    assert report_count == 0, "WORM 跳过时不应创建归档报表记录"


# ============================================================
# 7. download API 返回 X-Archive-Sha256 头
# ============================================================

async def test_download_returns_sha256_header(test_db, archive_dir, admin_client):
    """下载归档文件时响应头返回 X-Archive-Sha256，值与文件实际哈希一致"""
    test_db.add(_make_log(resource_type="knowledge", resource_id=uuid.uuid4()))
    await test_db.commit()

    await _set_config(test_db, retention_days=30)
    await test_db.run_sync(_run_retention_cleanup)

    report = (await test_db.execute(
        select(AuditReport).where(AuditReport.period_type == "archive")
    )).scalar_one()
    assert report.file_path is not None

    with open(report.file_path, "rb") as f:
        expected_sha = hashlib.sha256(f.read()).hexdigest()

    resp = await admin_client.get(f"/api/v1/ops/audit/reports/{report.id}/download")
    assert resp.status_code == 200, resp.text
    assert "x-archive-sha256" in {k.lower() for k in resp.headers.keys()}, \
        "响应头应含 X-Archive-Sha256"
    header_sha = resp.headers.get("x-archive-sha256") or resp.headers.get("X-Archive-Sha256")
    assert header_sha == expected_sha, "响应头哈希应与文件实际哈希一致"


# ============================================================
# 8. hold CRUD API
# ============================================================

async def test_create_user_hold_api(test_db, admin_client):
    """POST /audit/holds 创建 user 级 hold"""
    user_id = uuid.uuid4()
    resp = await admin_client.post("/api/v1/ops/audit/holds", json={
        "hold_type": "user",
        "user_id": str(user_id),
        "reason": "诉讼保留",
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["hold_type"] == "user"
    assert data["user_id"] == str(user_id)
    assert data["reason"] == "诉讼保留"
    assert data["expires_at"] is None


async def test_create_resource_hold_api(test_db, admin_client):
    """POST /audit/holds 创建 resource 级 hold"""
    rid = uuid.uuid4()
    resp = await admin_client.post("/api/v1/ops/audit/holds", json={
        "hold_type": "resource",
        "resource_type": "knowledge",
        "resource_id": str(rid),
        "reason": "诉讼保留",
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["hold_type"] == "resource"
    assert data["resource_type"] == "knowledge"
    assert data["resource_id"] == str(rid)


async def test_create_hold_invalid_type(test_db, admin_client):
    """POST /audit/holds 无效 hold_type 返回 400"""
    resp = await admin_client.post("/api/v1/ops/audit/holds", json={
        "hold_type": "invalid",
        "user_id": str(uuid.uuid4()),
    })
    assert resp.status_code == 400


async def test_create_hold_missing_user_id(test_db, admin_client):
    """POST /audit/holds hold_type=user 缺少 user_id 返回 400"""
    resp = await admin_client.post("/api/v1/ops/audit/holds", json={
        "hold_type": "user",
    })
    assert resp.status_code == 400


async def test_create_hold_missing_resource_fields(test_db, admin_client):
    """POST /audit/holds hold_type=resource 缺少 resource_type/resource_id 返回 400"""
    resp = await admin_client.post("/api/v1/ops/audit/holds", json={
        "hold_type": "resource",
        "resource_type": "knowledge",
    })
    assert resp.status_code == 400


async def test_create_hold_with_expiry(test_db, admin_client):
    """POST /audit/holds 创建带过期时间的 hold"""
    user_id = uuid.uuid4()
    future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    resp = await admin_client.post("/api/v1/ops/audit/holds", json={
        "hold_type": "user",
        "user_id": str(user_id),
        "reason": "限时保留",
        "expires_at": future,
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["expires_at"] is not None


async def test_list_holds_with_filter(test_db, admin_client):
    """GET /audit/holds?hold_type=user 按 hold_type 筛选"""
    for _ in range(2):
        test_db.add(AuditRetentionHold(
            user_id=uuid.uuid4(),
            hold_type="user",
            reason="user hold",
        ))
    test_db.add(AuditRetentionHold(
        resource_type="knowledge",
        resource_id=uuid.uuid4(),
        hold_type="resource",
        reason="resource hold",
    ))
    await test_db.commit()

    resp = await admin_client.get("/api/v1/ops/audit/holds?hold_type=user")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 2
    for item in data["items"]:
        assert item["hold_type"] == "user"


async def test_list_holds_pagination(test_db, admin_client):
    """GET /audit/holds 分页"""
    for _ in range(5):
        test_db.add(AuditRetentionHold(
            user_id=uuid.uuid4(),
            hold_type="user",
            reason="pagination test",
        ))
    await test_db.commit()

    resp = await admin_client.get(
        "/api/v1/ops/audit/holds?page=1&page_size=2"
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 5
    assert len(data["items"]) == 2
    assert data["page"] == 1
    assert data["page_size"] == 2


async def test_delete_hold_api(test_db, admin_client):
    """DELETE /audit/holds/{id} 解除 hold"""
    hold = AuditRetentionHold(
        user_id=uuid.uuid4(),
        hold_type="user",
        reason="temp hold",
    )
    test_db.add(hold)
    await test_db.commit()
    await test_db.refresh(hold)
    hold_id = hold.id

    resp = await admin_client.delete(f"/api/v1/ops/audit/holds/{hold_id}")
    assert resp.status_code == 200, resp.text

    remaining = (await test_db.execute(
        select(AuditRetentionHold).where(AuditRetentionHold.id == hold_id)
    )).scalar_one_or_none()
    assert remaining is None


async def test_delete_hold_not_found(admin_client):
    """DELETE /audit/holds/{id} 不存在的 hold 返回 404"""
    fake_id = uuid.uuid4()
    resp = await admin_client.delete(f"/api/v1/ops/audit/holds/{fake_id}")
    assert resp.status_code == 404


# ============================================================
# 9. active-check API
# ============================================================

async def test_active_check_user_held(test_db, admin_client):
    """GET /audit/holds/active-check 已被 hold 的用户返回 held=true"""
    user_id = uuid.uuid4()
    test_db.add(AuditRetentionHold(
        user_id=user_id,
        hold_type="user",
        reason="active hold",
        expires_at=None,
    ))
    await test_db.commit()

    resp = await admin_client.get(
        "/api/v1/ops/audit/holds/active-check",
        params={"user_id": str(user_id)},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["held"] is True
    assert len(data["holds"]) == 1


async def test_active_check_not_held(test_db, admin_client):
    """GET /audit/holds/active-check 未被 hold 的用户返回 held=false"""
    resp = await admin_client.get(
        "/api/v1/ops/audit/holds/active-check",
        params={"user_id": str(uuid.uuid4())},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["held"] is False


async def test_active_check_resource_held(test_db, admin_client):
    """GET /audit/holds/active-check 资源级 hold 查询"""
    rid = uuid.uuid4()
    test_db.add(AuditRetentionHold(
        resource_type="knowledge",
        resource_id=rid,
        hold_type="resource",
        reason="resource hold",
        expires_at=None,
    ))
    await test_db.commit()

    resp = await admin_client.get(
        "/api/v1/ops/audit/holds/active-check",
        params={"resource_type": "knowledge", "resource_id": str(rid)},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["held"] is True


async def test_active_check_expired_hold(test_db, admin_client):
    """GET /audit/holds/active-check 已过期 hold 返回 held=false"""
    user_id = uuid.uuid4()
    expired = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    test_db.add(AuditRetentionHold(
        user_id=user_id,
        hold_type="user",
        reason="expired hold",
        expires_at=expired,
    ))
    await test_db.commit()

    resp = await admin_client.get(
        "/api/v1/ops/audit/holds/active-check",
        params={"user_id": str(user_id)},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["held"] is False, "已过期 hold 应视为未 hold"


async def test_active_check_missing_params(admin_client):
    """GET /audit/holds/active-check 缺少查询参数返回 400"""
    resp = await admin_client.get("/api/v1/ops/audit/holds/active-check")
    assert resp.status_code == 400


# ============================================================
# 10. update_retention permanent_resource_types
# ============================================================

async def test_update_retention_permanent_types(test_db, admin_client):
    """PUT /audit/retention 更新 permanent_resource_types，GET 返回持久化值"""
    resp = await admin_client.put("/api/v1/ops/audit/retention", json={
        "permanent_resource_types": ["drawing", "recipe"],
    })
    assert resp.status_code == 200, resp.text

    resp = await admin_client.get("/api/v1/ops/audit/retention")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["permanent_resource_types"] == ["drawing", "recipe"]


async def test_update_retention_invalid_types(test_db, admin_client):
    """PUT /audit/retention permanent_resource_types 非列表返回 400"""
    resp = await admin_client.put("/api/v1/ops/audit/retention", json={
        "permanent_resource_types": "drawing",
    })
    assert resp.status_code == 400


async def test_get_retention_default_permanent_types(test_db, admin_client):
    """GET /audit/retention 未配置时 permanent_resource_types 默认空列表"""
    resp = await admin_client.get("/api/v1/ops/audit/retention")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["permanent_resource_types"] == []
