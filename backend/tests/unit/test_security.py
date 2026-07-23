"""core/security.py 单元测试

覆盖：
- 密码 hash + verify（正确/错误密码）
- access_token 创建 + decode（正常流程）
- 过期 token decode 抛 401
- 错误签名 token decode 抛 401
- file_access_token 签发 + 校验
"""
import time
import pytest
from datetime import timedelta

from app.core.security import (
    hash_password, verify_password,
    create_access_token, decode_token,
    create_file_access_token, verify_file_access_token,
)


def test_password_hash_and_verify():
    """密码 hash 后能正确 verify"""
    plain = "MySecret@1234"
    hashed = hash_password(plain)
    assert hashed != plain
    assert verify_password(plain, hashed) is True


def test_password_verify_wrong_password():
    """错误密码 verify 返回 False"""
    hashed = hash_password("correct")
    assert verify_password("wrong", hashed) is False


async def test_access_token_create_and_decode():
    """access_token 创建后能正确 decode 还原 sub"""
    data = {"sub": "user-123", "role": "user"}
    token = create_access_token(data)
    assert isinstance(token, str)
    payload = decode_token(token)
    assert payload["sub"] == "user-123"
    assert payload["role"] == "user"
    assert payload["type"] == "access"
    assert "jti" in payload
    assert "exp" in payload


async def test_access_token_expired_raises_401():
    """过期 token decode 抛 401"""
    from fastapi import HTTPException
    data = {"sub": "user-123"}
    token = create_access_token(data, expires_delta=timedelta(seconds=-10))
    with pytest.raises(HTTPException) as exc_info:
        decode_token(token)
    assert exc_info.value.status_code == 401


async def test_access_token_invalid_signature_raises_401():
    """错误签名 token decode 抛 401"""
    from fastapi import HTTPException
    from jose import jwt as _jwt
    from app.core.config import settings
    # 用错误密钥签发 token
    bad_token = _jwt.encode(
        {"sub": "user-123", "exp": 9999999999},
        "wrong-secret-key",
        algorithm=settings.JWT_ALGORITHM,
    )
    with pytest.raises(HTTPException) as exc_info:
        decode_token(bad_token)
    assert exc_info.value.status_code == 401


async def test_file_access_token_create_and_verify():
    """file_access_token 签发 + 校验，返回 user_id"""
    user_id = "00000000-0000-0000-0000-000000000001"
    token = create_file_access_token(user_id)
    assert isinstance(token, str)
    verified_user_id = verify_file_access_token(token)
    assert verified_user_id == user_id


async def test_file_access_token_wrong_type_raises_401():
    """普通 access_token 不能作为 file_access_token 使用"""
    from fastapi import HTTPException
    data = {"sub": "user-123", "type": "access"}
    token = create_access_token(data)
    with pytest.raises(HTTPException) as exc_info:
        verify_file_access_token(token)
    assert exc_info.value.status_code == 401
