"""凭证擦洗兜底工具（H1/H3/M2/L1 安全加固）

用途
----
对「可能含明文凭证」的任意文本（异常消息、错误摘要、日志行、API 回显）做**正则兜底擦洗**，
作为凭证输出的最后一道防线。典型来源：
- 数据库 DSN：``mysql+pymysql://user:password@host:3306/db``
- ``key=value`` / ``key: value`` 形式的 password / token / secret / dsn 等
- HTTP ``Authorization`` 头（Bearer / Basic）
- 独立的 ``Bearer <token>``
- ``vault://cred/<uuid>`` 引用

用法
----
``scrub_secrets(value)``：任意对象（str/Exception/其它）先 ``str()`` 再擦洗，返回擦洗后的字符串。
``scrub_mapping(mapping)``：递归擦洗 dict 中的字符串值（返回新 dict）。

局限（务必知晓）
----------------
1. 正则擦洗是**兜底**，不是 vault 的替代品。凭证的正解是经 ``app.services.vault`` 加密落库、
   config 只存 ``vault://cred/<id>`` 引用；本模块只用于「万一明文已经出现在文本里」的兜底。
2. 只能识别已知模式，非结构化/变形/多行拆分的凭证可能漏擦。
3. 取舍：**宁可过度打码也不放过凭证**——命中敏感 key 时无条件打码，
   可能对含敏感词的无害文本（如 ``passenger=3``）产生副作用，这是有意为之。
4. 无密码的 URL userinfo（``scheme://user@host``）保持不变，仅打掉 ``:password@`` 段。

幂等性
------
对已擦洗文本再次擦洗结果不变（见 ``tests/unit/test_redaction.py``）。
"""
from __future__ import annotations

import re
from typing import Any

# ===== 规则 3：Authorization 头（Bearer / Basic），保留 scheme，仅打掉凭证 =====
_AUTH_HEADER_RE = re.compile(
    r"(?P<key>authorization)(?P<sep>\s*[:=]\s*)(?P<scheme>bearer|basic)\s+(?P<token>\S+)",
    re.IGNORECASE,
)

# ===== 规则 4：独立 Bearer <token>（长度 >= 8）=====
_BEARER_RE = re.compile(
    r"(?P<scheme>\bbearer)\s+(?P<token>[A-Za-z0-9\-._~+/=]{8,})",
    re.IGNORECASE,
)

# ===== 规则 1：URL userinfo scheme://user:password@host（密码段用贪婪匹配以吞掉密码内的 @）=====
_URL_USERINFO_RE = re.compile(
    r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]*://)"
    r"(?P<user>[^/:@\s]+):"
    r"(?P<pwd>[^/\s]+)@"
)

# ===== 规则 2：key=value / key: value =====
_KV_RE = re.compile(
    r"(?P<key>[A-Za-z0-9_][A-Za-z0-9_.\-]{0,40})"
    r"(?P<sep>\s*[:=]\s*)"
    r"(?P<val>\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)

# ===== 规则 5：vault 引用（负向前瞻避免二次擦洗时把占位符再次替换，保证幂等）=====
_VAULT_REF_RE = re.compile(r"vault://cred/(?!xxxxxxxx…)[0-9a-zA-Z\-]{1,}")

# 敏感 key 的归一化片段（去掉 -_ . 空格后小写再做子串判定）。
# 注意：故意不含 authorization（由规则 3 单独处理，以保留 scheme 形态）。
_SECRET_KEY_FRAGMENTS: tuple[str, ...] = (
    "password", "passwd", "pwd", "pass",
    "secret", "token", "apikey", "accesskey", "accesskeyid",
    "privatekey", "saslpassword", "dsn", "connectionstring", "connstr",
    "credential",
)

# vault 引用的擦洗占位（与 vault.mask_value 的展示口径一致：统一以「已加密」结尾）
_VAULT_REF_PLACEHOLDER = "vault://cred/xxxxxxxx…（已加密）"

# 规范化：去掉 -_. 与空白后小写
_NORM_RE = re.compile(r"[-_.\s]")


def _norm_key(key: str) -> str:
    return _NORM_RE.sub("", key).lower()


def _is_secret_key(key: str) -> bool:
    norm = _norm_key(key)
    return any(frag in norm for frag in _SECRET_KEY_FRAGMENTS)


def _auth_header_repl(m: re.Match) -> str:
    return f"{m.group('key')}{m.group('sep')}{m.group('scheme')} ***"


def _bearer_repl(m: re.Match) -> str:
    return f"{m.group('scheme')} ***"


def _url_userinfo_repl(m: re.Match) -> str:
    return f"{m.group('scheme')}{m.group('user')}:***@"


def _kv_repl(m: re.Match) -> str:
    if not _is_secret_key(m.group("key")):
        return m.group(0)
    return f"{m.group('key')}{m.group('sep')}***"


def scrub_secrets(value: Any) -> str:
    """擦洗任意对象中的明文凭证，返回擦洗后的字符串。

    入参可为 str / Exception / 任意对象（内部先 ``str()``）；None 返回空串。
    规则见模块 docstring，输出对同一文本幂等。
    """
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    if not text:
        return text

    text = _AUTH_HEADER_RE.sub(_auth_header_repl, text)
    text = _BEARER_RE.sub(_bearer_repl, text)
    text = _URL_USERINFO_RE.sub(_url_userinfo_repl, text)
    text = _KV_RE.sub(_kv_repl, text)
    text = _VAULT_REF_RE.sub(_VAULT_REF_PLACEHOLDER, text)
    return text


def scrub_mapping(mapping: Any) -> Any:
    """递归擦洗 dict/list 中的字符串值（返回新对象，不修改入参）。

    非 dict/list 的输入原样返回。
    """
    if isinstance(mapping, dict):
        out: dict = {}
        for k, v in mapping.items():
            if isinstance(v, str):
                out[k] = scrub_secrets(v)
            elif isinstance(v, dict | list):
                out[k] = scrub_mapping(v)
            else:
                out[k] = v
        return out
    if isinstance(mapping, list):
        out_list: list = []
        for item in mapping:
            if isinstance(item, dict | list):
                out_list.append(scrub_mapping(item))
            elif isinstance(item, str):
                out_list.append(scrub_secrets(item))
            else:
                out_list.append(item)
        return out_list
    return mapping
