"""M4: 防扩散 DLP 单元测试

覆盖：
- _consume_download_token：原子 UPDATE（active→used）SQL 语义与受影响行数
- 并发双消费：第一请求 rowcount=1（成功消费），第二请求 rowcount=0（已被并发消费）→ 403
- download_item_file 集成：消费失败 403 / 消费成功放行
- secret 下载拒绝：SECRET_ALLOW_DOWNLOAD=False 时 download 一律 403
  （即使 KB 策略 allow_secret_download 已开启、审批人豁免路径同样拦截）；preview 不受影响
- used 令牌再次使用 → 403 提示重新申请
"""
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from fastapi.responses import FileResponse

from app.api.v1.knowledge import (
    _check_document_access_permission,
    _consume_download_token,
    download_item_file,
)
from app.core.config import settings

USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000501")
TOKEN_ID = uuid.UUID("00000000-0000-0000-0000-000000000601")
ITEM_ID = uuid.UUID("00000000-0000-0000-0000-000000000701")
KB_ID = uuid.UUID("00000000-0000-0000-0000-000000000801")
TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000901")


def _ctx() -> dict:
    return {"user_id": str(USER_ID), "role": "user", "tenant_id": str(TENANT_ID)}


def _item(classification: str = "confidential"):
    return MagicMock(id=ITEM_ID, kb_id=KB_ID, classification=classification, extra_meta={})


def _kb(allow_confidential_download=False, allow_secret_download=True):
    kb = MagicMock(id=KB_ID, tenant_id=TENANT_ID)
    kb.allow_confidential_preview = True
    kb.allow_confidential_download = allow_confidential_download
    kb.allow_secret_preview = True
    kb.allow_secret_download = allow_secret_download
    return kb


async def _silence_audit(monkeypatch):
    monkeypatch.setattr(
        "app.services.audit_classification.audit_classification_event", AsyncMock()
    )


# ==================== 1. 令牌原子单次消费（_consume_download_token） ====================

async def test_consume_download_token_sql_marks_used():
    """原子 UPDATE：仅当 status='active' 时可消费，置为 used + used_at"""
    db = AsyncMock()
    db.execute.return_value = MagicMock(rowcount=1)

    n = await _consume_download_token(db, TOKEN_ID)

    assert n == 1
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "document_access_tokens" in sql
    assert "status='used'" in sql
    assert "status = 'active'" in sql  # 原子条件：仅 active 可被本次消费


async def test_consume_download_token_concurrent_returns_zero():
    """令牌已被并发消费（状态非 active）→ 受影响行数为 0"""
    db = AsyncMock()
    db.execute.return_value = MagicMock(rowcount=0)

    n = await _consume_download_token(db, TOKEN_ID)

    assert n == 0


async def test_consume_download_token_double_consume_second_zero():
    """并发双消费模拟：第一次成功（1），第二次（同令牌）已被消费 → 0"""
    db = AsyncMock()
    db.execute.side_effect = [MagicMock(rowcount=1), MagicMock(rowcount=0)]

    first = await _consume_download_token(db, TOKEN_ID)
    second = await _consume_download_token(db, TOKEN_ID)

    assert first == 1
    assert second == 0
    # 两次 UPDATE 都必须携带 status='active' 原子条件
    for call in db.execute.await_args_list:
        sql = str(call.args[0].compile(compile_kwargs={"literal_binds": True}))
        assert "status = 'active'" in sql


# ==================== 2. download_item_file 集成：令牌消费 ====================

async def _patch_file_deps(monkeypatch, *, item, hit_token, consumed):
    from app.api.v1 import knowledge as knowledge_mod
    monkeypatch.setattr(
        knowledge_mod, "_get_item_with_tenant_check", AsyncMock(return_value=item)
    )
    monkeypatch.setattr(
        knowledge_mod, "_check_document_access_permission", AsyncMock(return_value=hit_token)
    )
    monkeypatch.setattr(knowledge_mod, "_consume_download_token", AsyncMock(return_value=consumed))
    # 审批人计数查询（跳过密级校验分支）：返回 0
    db = AsyncMock()
    db.execute.return_value = MagicMock(scalar=lambda: 0)
    return db


async def test_download_item_file_token_already_consumed_403(monkeypatch):
    """命中令牌但原子消费受影响行数为 0（已被并发消费）→ 403"""
    db = await _patch_file_deps(
        monkeypatch, item=_item("confidential"), hit_token=MagicMock(id=TOKEN_ID), consumed=0,
    )

    with pytest.raises(HTTPException) as exc:
        await download_item_file(ITEM_ID, _ctx(), db, request=None, token=None)

    assert exc.value.status_code == 403
    assert "下载令牌已被使用" in exc.value.detail


async def test_download_item_file_token_consumed_ok(monkeypatch, tmp_path):
    """令牌消费成功（rowcount=1）→ 正常返回 FileResponse"""
    f = tmp_path / "doc.pdf"
    f.write_bytes(b"%PDF-1.4 test")
    item = _item("confidential")
    item.file_path = str(f)
    item.file_type = "pdf"
    item.title = "doc"
    db = await _patch_file_deps(
        monkeypatch, item=item, hit_token=MagicMock(id=TOKEN_ID), consumed=1,
    )

    resp = await download_item_file(ITEM_ID, _ctx(), db, request=None, token=None)

    assert isinstance(resp, FileResponse)
    # 令牌消费函数确实被调用（单次消费语义）
    from app.api.v1 import knowledge as knowledge_mod
    knowledge_mod._consume_download_token.assert_awaited_once()


# ==================== 3. secret 下载拒绝（SECRET_ALLOW_DOWNLOAD=False） ====================

async def test_secret_download_blocked_even_policy_enabled(monkeypatch):
    """SECRET_ALLOW_DOWNLOAD=False：即使 KB 策略 allow_secret_download=True 也一律 403"""
    await _silence_audit(monkeypatch)
    assert settings.SECRET_ALLOW_DOWNLOAD is False

    with pytest.raises(HTTPException) as exc:
        await _check_document_access_permission(
            AsyncMock(), _item("secret"), _kb(allow_secret_download=True), _ctx(), "download"
        )

    assert exc.value.status_code == 403
    assert "绝密文件仅允许预览" in exc.value.detail


async def test_secret_preview_unaffected(monkeypatch):
    """SECRET_ALLOW_DOWNLOAD=False 不影响 preview：策略放行 + 成员 → 直接通过"""
    await _silence_audit(monkeypatch)
    from app.api.v1 import knowledge as knowledge_mod
    monkeypatch.setattr(
        knowledge_mod, "_check_kb_member", AsyncMock(return_value=MagicMock())
    )

    result = await _check_document_access_permission(
        AsyncMock(), _item("secret"), _kb(allow_secret_download=False), _ctx(), "preview"
    )

    assert result is None  # 非令牌放行路径


async def test_secret_download_allowed_when_config_enabled(monkeypatch):
    """SECRET_ALLOW_DOWNLOAD=True 时恢复策略判断（放行路径不再被 M4 拦截）"""
    monkeypatch.setattr(settings, "SECRET_ALLOW_DOWNLOAD", True)
    await _silence_audit(monkeypatch)
    from app.api.v1 import knowledge as knowledge_mod
    monkeypatch.setattr(
        knowledge_mod, "_check_kb_member", AsyncMock(return_value=MagicMock())
    )

    result = await _check_document_access_permission(
        AsyncMock(), _item("secret"), _kb(allow_secret_download=True), _ctx(), "download"
    )

    assert result is None


async def test_download_item_file_secret_blocked_approver_exempt(monkeypatch):
    """审批人豁免路径同样拦截 secret 下载（"一律拒绝"不因豁免绕过）"""
    from app.api.v1 import knowledge as knowledge_mod
    item = _item("secret")
    item.file_path = "x.pdf"
    monkeypatch.setattr(
        knowledge_mod, "_get_item_with_tenant_check", AsyncMock(return_value=item)
    )

    with pytest.raises(HTTPException) as exc:
        await download_item_file(ITEM_ID, _ctx(), AsyncMock(), request=None, token=None)

    assert exc.value.status_code == 403
    assert "绝密文件仅允许预览" in exc.value.detail


# ==================== 4. used 令牌再次使用 → 提示重新申请 ====================

async def test_download_used_token_asks_reapply(monkeypatch):
    """无 active 令牌但存在 used 令牌 → 403 提示重新申请（单次消费后的再次访问）"""
    await _silence_audit(monkeypatch)
    db = AsyncMock()
    # 第一次 execute：_get_active_access_token 无 active 令牌
    # 第二次 execute：存在 status='used' 的 download 令牌
    db.execute.side_effect = [
        MagicMock(scalar_one_or_none=lambda: None),
        MagicMock(scalar_one_or_none=lambda: MagicMock()),
    ]

    with pytest.raises(HTTPException) as exc:
        await _check_document_access_permission(
            db, _item("confidential"), _kb(), _ctx(), "download"
        )

    assert exc.value.status_code == 403
    detail = exc.value.detail
    assert "下载令牌已使用" in detail["message"]
    assert detail["need_approval"] is True
    # used 检查 SQL 带 status='used' 条件
    used_stmt = db.execute.await_args_list[1].args[0]
    sql = str(used_stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "status = 'used'" in sql


# ==================== 5. access-status 水印/下载开关运行时下发（M4） ====================

async def test_access_status_returns_watermark_switches(monkeypatch):
    """access-status 响应含 watermark_enabled / secret_allow_download（运行时下发，公开密级分支）"""
    from app.api.v1 import knowledge as knowledge_mod
    item = MagicMock(classification="internal")
    monkeypatch.setattr(
        knowledge_mod, "_get_item_with_tenant_check", AsyncMock(return_value=item)
    )

    resp = await knowledge_mod.get_document_access_status(ITEM_ID, _ctx(), AsyncMock())

    assert resp.data["watermark_enabled"] is settings.WATERMARK_ENABLED
    assert resp.data["secret_allow_download"] is settings.SECRET_ALLOW_DOWNLOAD
    assert resp.data["preview"]["allowed"] is True


async def test_access_status_secret_returns_switches(monkeypatch):
    """敏感密级分支同样下发水印/下载开关（与审批状态共存）"""
    from app.api.v1 import knowledge as knowledge_mod
    item = MagicMock(classification="secret")
    monkeypatch.setattr(
        knowledge_mod, "_get_item_with_tenant_check", AsyncMock(return_value=item)
    )
    monkeypatch.setattr(
        knowledge_mod, "_get_active_access_token", AsyncMock(return_value=None)
    )
    # 审批进度查询含 PostgreSQL JSONB astext 语法（SQLite 不可编译），
    # mock 模型 + select + execute 绕过真实 SQL 构造，仅断言响应结构
    monkeypatch.setattr(knowledge_mod, "ApprovalRequest", MagicMock())
    monkeypatch.setattr(knowledge_mod, "select", MagicMock(return_value=MagicMock()))
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = None

    resp = await knowledge_mod.get_document_access_status(ITEM_ID, _ctx(), db)

    assert resp.data["watermark_enabled"] is settings.WATERMARK_ENABLED
    assert resp.data["secret_allow_download"] is settings.SECRET_ALLOW_DOWNLOAD
    assert resp.data["download"]["allowed"] is False
    assert resp.data["download"]["need_approval"] is True


async def test_access_status_watermark_switch_follows_settings(test_db, monkeypatch):
    """开关随 settings 运行时下发：WATERMARK_ENABLED=False 时响应为 False"""
    from app.api.v1 import knowledge as knowledge_mod
    monkeypatch.setattr(settings, "WATERMARK_ENABLED", False)
    item = MagicMock(classification="internal")
    monkeypatch.setattr(
        knowledge_mod, "_get_item_with_tenant_check", AsyncMock(return_value=item)
    )

    resp = await knowledge_mod.get_document_access_status(ITEM_ID, _ctx(), AsyncMock())

    assert resp.data["watermark_enabled"] is False
    assert resp.data["secret_allow_download"] is settings.SECRET_ALLOW_DOWNLOAD
