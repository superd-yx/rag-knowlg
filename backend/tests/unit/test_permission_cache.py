"""M6: 权限变更闭环——缓存失效 / 令牌吊销 / 会话历史过滤 单元测试

覆盖：
- invalidate_user_kb_access 删除 Redis key（key 与 chat.py _build_user_context 一致）
- invalidate_kb_members_access 批量失效该 KB 全部成员缓存
- revoke_kb_member_tokens / revoke_item_access_tokens 批量吊销 active 令牌（UPDATE status='revoked'）
- 成员移除组合：缓存失效 + 令牌吊销
- 会话历史 sources 权限过滤纯函数（隐藏无权限 confidential/secret 明细，保留数据）
"""
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.security import get_redis
from app.services.permission_cache import (
    invalidate_kb_members_access,
    invalidate_user_kb_access,
    revoke_item_access_tokens,
    revoke_kb_member_tokens,
)

# ==================== 缓存失效 ====================

async def test_invalidate_user_kb_access_deletes_redis_key(mock_redis):
    """invalidate_user_kb_access 删除 user:kb_access:{user_id}（key 格式与 chat.py 一致）"""
    user_id = "00000000-0000-0000-0000-000000000001"
    key = f"user:kb_access:{user_id}"
    await mock_redis.set(key, '{"members": {}, "policies": {}}')

    await invalidate_user_kb_access(user_id)

    assert await mock_redis.get(key) is None


async def test_invalidate_user_kb_access_none_is_noop(mock_redis):
    """user_id 为 None 时不操作"""
    await invalidate_user_kb_access(None)  # 不应抛异常


async def test_invalidate_kb_members_access_invalidates_all_members(mock_redis):
    """invalidate_kb_members_access 查 KB 全部成员并逐个删除缓存 key"""
    member_ids = [
        uuid.UUID("00000000-0000-0000-0000-000000000001"),
        uuid.UUID("00000000-0000-0000-0000-000000000002"),
    ]
    for uid in member_ids:
        await mock_redis.set(f"user:kb_access:{uid}", "x")

    db = AsyncMock()
    db.execute.return_value = MagicMock(all=lambda: [(uid,) for uid in member_ids])

    await invalidate_kb_members_access(db, uuid.UUID("00000000-0000-0000-0000-000000000010"))

    for uid in member_ids:
        assert await mock_redis.get(f"user:kb_access:{uid}") is None
    # 不相关用户的缓存不受影响
    other = await mock_redis.get("user:kb_access:other-user")
    assert other is None


async def test_invalidate_kb_members_access_db_error_degrades_gracefully(mock_redis):
    """DB 查询异常时静默降级，不抛异常"""
    db = AsyncMock()
    db.execute.side_effect = RuntimeError("db down")
    await invalidate_kb_members_access(db, uuid.uuid4())  # 不应抛异常


# ==================== 令牌联动吊销 ====================

async def test_revoke_kb_member_tokens_updates_active_tokens():
    """成员移除时吊销该成员在 KB 下全部 active 令牌，返回吊销条数"""
    db = AsyncMock()
    db.execute.return_value = MagicMock(rowcount=2)

    n = await revoke_kb_member_tokens(
        db,
        uuid.UUID("00000000-0000-0000-0000-000000000010"),
        uuid.UUID("00000000-0000-0000-0000-000000000001"),
    )

    assert n == 2
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "document_access_tokens" in sql
    assert "status='revoked'" in sql


async def test_revoke_item_access_tokens_updates_active_tokens():
    """条目密级变更时吊销该条目相关全部 active 令牌"""
    db = AsyncMock()
    db.execute.return_value = MagicMock(rowcount=1)

    n = await revoke_item_access_tokens(db, uuid.UUID("00000000-0000-0000-0000-000000000020"))

    assert n == 1
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "document_access_tokens" in sql
    assert "status='revoked'" in sql


async def test_member_removal_invalidates_cache_and_revokes_tokens(mock_redis):
    """成员移除组合：缓存失效 + 令牌吊销（对应 delete_kb_member 接线）"""
    user_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    kb_id = uuid.UUID("00000000-0000-0000-0000-000000000010")
    await mock_redis.set(f"user:kb_access:{user_id}", "x")

    db = AsyncMock()
    db.execute.return_value = MagicMock(rowcount=3)

    revoked = await revoke_kb_member_tokens(db, kb_id, user_id)
    await invalidate_user_kb_access(user_id)

    assert revoked == 3
    assert await mock_redis.get(f"user:kb_access:{user_id}") is None
    sql = str(db.execute.await_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "status='revoked'" in sql


# ==================== 会话历史 sources 权限过滤（纯函数） ====================

from app.api.v1.chat import _filter_message_sources_by_permission, _source_visible_to_user

_MEMBER_CTX = {
    "role": "user", "tenant_id": "t1",
    "kb_memberships": {"kb1": "kb_viewer", "kb2": "kb_admin"},
    "kb_policies": {
        "kb1": {"allow_confidential_preview": True, "allow_secret_preview": False},
    },
}


def test_source_visible_user_not_member():
    """非成员：confidential/secret 一律不可见"""
    ctx = {"role": "user", "tenant_id": "t1", "kb_memberships": {}}
    assert not _source_visible_to_user({"classification": "secret", "kb_id": "kb1"}, ctx)
    assert not _source_visible_to_user({"classification": "confidential", "kb_id": "kb1"}, ctx)


def test_source_visible_member_with_policy():
    """kb_viewer + 策略开启：confidential 可见、secret 不可见"""
    assert _source_visible_to_user({"classification": "confidential", "kb_id": "kb1"}, _MEMBER_CTX)
    assert not _source_visible_to_user({"classification": "secret", "kb_id": "kb1"}, _MEMBER_CTX)


def test_source_visible_kb_admin():
    """kb_admin：无需策略即可直访全部密级"""
    assert _source_visible_to_user({"classification": "secret", "kb_id": "kb2"}, _MEMBER_CTX)
    assert _source_visible_to_user({"classification": "confidential", "kb_id": "kb2"}, _MEMBER_CTX)


def test_source_visible_public_and_internal():
    """public/internal 直接可见（无需成员资格）"""
    assert _source_visible_to_user({"classification": "public", "kb_id": "other"}, _MEMBER_CTX)
    assert _source_visible_to_user({"classification": "internal", "kb_id": "other"}, _MEMBER_CTX)


def test_source_visible_admin_all():
    """admin/super_admin 全部可见"""
    admin_ctx = {"role": "admin", "tenant_id": "t1"}
    assert _source_visible_to_user({"classification": "secret", "kb_id": "other"}, admin_ctx)
    assert _source_visible_to_user({"classification": "secret", "kb_id": None}, admin_ctx)


def test_filter_message_sources_hides_unauthorized_details():
    """无权限的 confidential/secret source：明细隐藏、保留条目、标记 permission_hidden"""
    messages = [{
        "id": "m1", "role": "assistant",
        "sources": [
            {"title": "公开文档", "content": "公开内容", "classification": "internal", "kb_id": "kb0"},
            {"title": "绝密文档", "content": "绝密内容", "classification": "secret", "kb_id": "kb1", "chunk_id": "c1"},
            {"title": "机密文档", "content": "机密内容", "classification": "confidential", "kb_id": "kb1", "chunk_id": "c2"},
        ],
    }]
    out = _filter_message_sources_by_permission(messages, _MEMBER_CTX)
    sources = out[0]["sources"]

    # 可见来源原样保留
    assert sources[0]["title"] == "公开文档"
    assert "permission_hidden" not in sources[0]

    # 不可见的 secret：明细脱敏 + 占位提示 + 非敏感字段保留
    assert sources[1]["permission_hidden"] is True
    assert sources[1]["title"] == "该内容在当前权限下不可见"
    assert sources[1]["content"] == "该内容在当前权限下不可见"
    assert sources[1]["chunk_id"] == "c1"

    # 可见的 confidential（策略开启）：保留
    assert sources[2]["title"] == "机密文档"
    assert "permission_hidden" not in sources[2]


def test_filter_message_sources_admin_keeps_all():
    """admin 查看历史：所有 sources 明细保留"""
    messages = [{
        "id": "m1", "role": "assistant",
        "sources": [{"title": "绝密", "content": "x", "classification": "secret", "kb_id": "kb9"}],
    }]
    out = _filter_message_sources_by_permission(messages, {"role": "admin", "tenant_id": "t1"})
    assert out[0]["sources"][0]["title"] == "绝密"
    assert "permission_hidden" not in out[0]["sources"][0]


def test_filter_message_sources_keeps_data_not_deletes():
    """保留数据不删除：过滤后 sources 列表条目数不变"""
    messages = [{
        "id": "m1", "role": "assistant",
        "sources": [
            {"title": "a", "content": "x", "classification": "secret", "kb_id": "kb1"},
            {"title": "b", "content": "y", "classification": "internal", "kb_id": "kb0"},
        ],
    }]
    out = _filter_message_sources_by_permission(messages, _MEMBER_CTX)
    assert len(out[0]["sources"]) == 2
