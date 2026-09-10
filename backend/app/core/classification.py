"""密级工具：密级排序与比较（M1 密级上限校验）

密级取值：public(外部公开)/internal(内部公开)/confidential(机密)/secret(绝密)
排序：public=0 < internal=1 < confidential=2 < secret=3
未知/空值一律按 internal=1 处理（安全默认，不放大权限）。
"""

# 密级 → 级别数值（数值越大密级越高）
CLASSIFICATION_ORDER: dict[str, int] = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "secret": 3,
}

# 未知值兜底级别（internal）
_DEFAULT_LEVEL = 1


def cls_level(cls: str | None) -> int:
    """密级 → 级别数值；未知/空值按 internal=1 处理"""
    return CLASSIFICATION_ORDER.get(cls or "", _DEFAULT_LEVEL)


def cls_gt(a: str | None, b: str | None) -> bool:
    """a 的密级严格高于 b"""
    return cls_level(a) > cls_level(b)


def cls_ge(a: str | None, b: str | None) -> bool:
    """a 的密级高于或等于 b"""
    return cls_level(a) >= cls_level(b)
