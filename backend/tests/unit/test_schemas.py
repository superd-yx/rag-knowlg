"""Pydantic schema 校验逻辑单元测试"""
import pytest
from pydantic import ValidationError

from app.schemas import UserLogin, ApiResponse


async def test_user_login_requires_username():
    """UserLogin 缺 username 抛 ValidationError"""
    with pytest.raises(ValidationError):
        UserLogin(password="somepassword")


async def test_user_login_requires_password():
    """UserLogin 缺 password 抛 ValidationError"""
    with pytest.raises(ValidationError):
        UserLogin(username="someuser")


async def test_user_login_valid():
    """UserLogin 合法数据构造成功，auth_type 默认 local"""
    login = UserLogin(username="admin", password="admin12345")
    assert login.username == "admin"
    assert login.password == "admin12345"
    assert login.auth_type == "local"


async def test_user_login_auth_type_optional():
    """UserLogin auth_type 可显式指定"""
    login = UserLogin(username="admin", password="admin12345", auth_type="ldap")
    assert login.auth_type == "ldap"


async def test_api_response_defaults():
    """ApiResponse 默认 success=True / message=ok / data=None"""
    resp = ApiResponse()
    assert resp.success is True
    assert resp.message == "ok"
    assert resp.data is None


async def test_api_response_with_data():
    """ApiResponse 可携带任意 data"""
    resp = ApiResponse(message="操作成功", data={"id": 1})
    assert resp.message == "操作成功"
    assert resp.data == {"id": 1}
