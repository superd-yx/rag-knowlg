"""
Task 18 DataSecurityManager 演示 / 验证脚本
==========================================
运行方式 (在 backend/ 目录下):
    python -m scripts.test_data_security
或:
    python scripts/test_data_security.py

不依赖数据库连接, 仅验证加密 / 解密 / 脱敏。
若未配置 DATA_ENCRYPTION_KEY, 会自动演示降级 (PLAIN:) 路径。
"""
from __future__ import annotations

import os
import sys
import base64

# 确保 backend/ 在 sys.path 中, 以便 import app.*
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

# 演示: 若未配置 DATA_ENCRYPTION_KEY, 临时注入一个示例密钥以演示加密路径
# (不影响生产; 仅本脚本运行期间生效)
from app.core.config import settings  # noqa: E402

_DEMO_KEY = settings.DATA_ENCRYPTION_KEY
if not _DEMO_KEY:
    _DEMO_KEY = base64.b64encode(os.urandom(32)).decode("ascii")
    settings.DATA_ENCRYPTION_KEY = _DEMO_KEY
    print("[demo] 未检测到 DATA_ENCRYPTION_KEY, 已临时注入随机密钥用于演示加密路径。")

# 由于 data_security 模块单例在 import 时已读密钥, 这里重新加载以保证读到演示密钥
import importlib  # noqa: E402
import app.core.data_security as _ds_module  # noqa: E402
importlib.reload(_ds_module)

from app.core.data_security import data_security  # noqa: E402


def _hr(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


def test_encrypt_decrypt() -> None:
    _hr("1. AES-256-GCM 加密 / 解密")
    print(f"encryption_enabled = {data_security.encryption_enabled}")

    samples = ["13800138000", "user@example.com", "复杂中文敏感数据 🚀", ""]
    for plain in samples:
        cipher = data_security.encrypt_sensitive_data(plain)
        decrypted = data_security.decrypt_sensitive_data(cipher)
        ok = (decrypted == plain) or (plain == "" and decrypted == "")
        tag = "PLAIN" if cipher.startswith("PLAIN:") else "GCM"
        print(f"  [{tag}] plain={plain!r}")
        print(f"        cipher={cipher[:60]}{'...' if len(cipher) > 60 else ''}")
        print(f"        decrypted={decrypted!r}  -> {'OK' if ok else 'FAIL'}")

    # AAD 校验: 带 aad 加密, 用错误 aad 解密应失败 (降级返回原串)
    cipher = data_security.encrypt_sensitive_data("secret", aad=b"ctx-A")
    good = data_security.decrypt_sensitive_data(cipher, aad=b"ctx-A")
    bad = data_security.decrypt_sensitive_data(cipher, aad=b"ctx-B")
    print(f"  AAD 正确解密: {good!r} (期望 'secret')")
    print(f"  AAD 错误降级: {bad!r} (期望返回原密文串)")


def test_plain_fallback() -> None:
    _hr("2. PLAIN: 降级路径 (模拟密钥未配置)")
    # 临时构造一个未配置密钥的管理器实例
    from app.core.data_security import DataSecurityManager

    inst = DataSecurityManager.__new__(DataSecurityManager)
    inst._aesgcm = None
    inst._key = None
    inst._sync_engine = None
    inst._sync_session_factory = None
    inst._sync_engine_lock = __import__("threading").Lock()
    inst._initialized = True

    plain = "13800138000"
    cipher = inst.encrypt_sensitive_data(plain)
    back = inst.decrypt_sensitive_data(cipher)
    print(f"  plain   = {plain!r}")
    print(f"  cipher  = {cipher!r}")
    print(f"  decrypt = {back!r}  -> {'OK' if back == plain else 'FAIL'}")


def test_mask_single() -> None:
    _hr("3. 单值脱敏 (mask_sensitive_data)")
    cases = [
        ("13812345678", "phone", "138****5678"),
        ("110101199003071234", "id_card", "110***********1234"),
        ("alice@example.com", "email", "a***@example.com"),
        ("6222021234567890123", "bank_card", "6222********1233"),
    ]
    for raw, dtype, _expected in cases:
        masked = data_security.mask_sensitive_data(raw, dtype)
        print(f"  {dtype:10s} {raw} -> {masked}")

    print("\n  auto 自动检测:")
    auto_cases = [
        "13812345678",
        "110101199003071234",
        "alice@example.com",
        "6222021234567890123",
        "普通文本无敏感信息",
    ]
    for raw in auto_cases:
        print(f"    {raw} -> {data_security.mask_sensitive_data(raw)}")


def test_mask_text() -> None:
    _hr("4. 文本批量脱敏 (mask_text)")
    text = (
        "客户张三(手机:13812345678)邮箱alice@example.com, "
        "身份证110101199003071234, 卡号6222021234567890123。"
    )
    masked = data_security.mask_text(text)
    print(f"  原文: {text}")
    print(f"  脱敏: {masked}")


def test_dict() -> None:
    _hr("5. dict 字段级加密 / 解密")
    record = {
        "name": "张三",
        "phone": "13812345678",
        "id_card": "110101199003071234",
        "email": "alice@example.com",
    }
    fields = ["phone", "id_card", "email"]
    enc = data_security.encrypt_dict(record, fields)
    print(f"  加密后: {enc}")
    dec = data_security.decrypt_dict(enc, fields)
    print(f"  解密后: {dec}")
    print(f"  还原一致: {all(dec[f] == record[f] for f in fields)}")


def test_audit_log_degradation() -> None:
    _hr("6. 审计日志降级 (无 DB 连接, 应 warning 跳过, 不抛异常)")
    # 同步: 无 DB 时应降级为 warning
    data_security.audit_log(
        operator_id="00000000-0000-0000-0000-000000000001",
        action="test_action",
        resource_type="test",
        resource_id="00000000-0000-0000-0000-000000000002",
        detail={"k": "v"},
        ip="127.0.0.1",
    )
    print("  同步 audit_log 调用完成 (失败已降级, 未抛异常).")

    # 异步
    import asyncio

    async def _run_async():
        await data_security.audit_log_async(
            operator_id="00000000-0000-0000-0000-000000000001",
            action="test_action_async",
            resource_type="test",
            detail={"k": "v"},
            ip="127.0.0.1",
        )
        print("  异步 audit_log_async 调用完成 (失败已降级, 未抛异常).")

    asyncio.run(_run_async())


def main() -> None:
    print("DataSecurityManager 演示脚本")
    test_encrypt_decrypt()
    test_plain_fallback()
    test_mask_single()
    test_mask_text()
    test_dict()
    test_audit_log_degradation()
    print("\n" + "=" * 60)
    print("全部演示完成。")
    print("=" * 60)


if __name__ == "__main__":
    main()
