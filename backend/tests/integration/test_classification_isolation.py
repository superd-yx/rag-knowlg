"""密级隔离阶段 A 单元测试

覆盖检索层（retriever）按「KB 成员角色 + KB 密级直访策略」判定 confidential/secret 可见性：
- _build_milvus_filter：源头过滤表达式（kb_admin 全可见 / kb_editor+策略开关 / 非成员）
- _post_filter_by_permission：兜底过滤
"""
from app.rag.retriever import HybridRetriever

retriever = HybridRetriever()

TENANT = "11111111-1111-1111-1111-111111111111"
KB = "22222222-2222-2222-2222-222222222222"

# 策略全关的 KB（对应"权限沙盘演示库"现状）
POLICY_OFF = {KB: {"allow_confidential_preview": False, "allow_secret_preview": False}}
# 允许直接预览机密、禁止绝密的 KB
POLICY_CONF_ONLY = {KB: {"allow_confidential_preview": True, "allow_secret_preview": False}}


def _ctx(role_in_kb: str, policies: dict | None = None):
    return {
        "user_id": "u1",
        "tenant_id": TENANT,
        "role": "user",
        "kb_memberships": {KB: role_in_kb},
        "kb_policies": policies or POLICY_OFF,
    }


# ==================== Milvus 源头过滤 ====================
def test_milvus_filter_kb_admin_sees_all():
    """kb_admin：该库 confidential/secret 均可见"""
    expr = retriever._build_milvus_filter(_ctx("kb_admin"))
    assert "confidential" in expr and "secret" in expr
    assert KB in expr


def test_milvus_filter_editor_policy_off_blocks_conf_secret():
    """kb_editor + 策略全关：confidential/secret 均不可见，仅 public/internal"""
    expr = retriever._build_milvus_filter(_ctx("kb_editor"))
    assert '"confidential"' not in expr and '"secret"' not in expr
    assert 'classification in ["public", "internal"]' in expr


def test_milvus_filter_editor_conf_allowed_secret_blocked():
    """kb_editor + allow_confidential_preview=True：仅 confidential 可见，secret 拦截"""
    expr = retriever._build_milvus_filter(_ctx("kb_editor", POLICY_CONF_ONLY))
    assert '"confidential"' in expr
    assert '"secret"' not in expr


def test_milvus_filter_viewer_policy_off():
    """kb_viewer + 策略全关：同 editor，仅 public/internal"""
    expr = retriever._build_milvus_filter(_ctx("kb_viewer"))
    assert '"confidential"' not in expr and '"secret"' not in expr


def test_milvus_filter_non_member():
    """非成员：仅 public/internal"""
    expr = retriever._build_milvus_filter({
        "user_id": "u2", "tenant_id": TENANT, "role": "user",
        "kb_memberships": {}, "kb_policies": {},
    })
    assert '"confidential"' not in expr and '"secret"' not in expr


def test_milvus_filter_super_admin():
    """super_admin：不加过滤"""
    assert retriever._build_milvus_filter({"role": "super_admin", "tenant_id": None}) is None


# ==================== 兜底过滤 ====================
def _result(classification: str) -> dict:
    return {"title": "t", "classification": classification, "kb_id": KB, "content": "x"}


def test_post_filter_editor_policy_off_drops_conf_secret():
    """兜底：kb_editor + 策略全关 → confidential 丢弃，secret 改为 M9 脱敏披露保留"""
    results = [_result("public"), _result("internal"), _result("confidential"), _result("secret")]
    out = retriever._post_filter_by_permission(results, _ctx("kb_editor"))
    assert len(out) == 3  # public/internal + secret（masked）
    assert [r["classification"] for r in out] == ["public", "internal", "secret"]
    assert out[2]["masked"] is True
    assert out[2]["need_approval"] is True
    assert retriever.masked_count == 1
    assert retriever.permission_filtered_count == 1  # confidential（低于 secret 起点）丢弃


def test_post_filter_kb_admin_keeps_all():
    """兜底：kb_admin 全部保留"""
    results = [_result("public"), _result("confidential"), _result("secret")]
    out = retriever._post_filter_by_permission(results, _ctx("kb_admin"))
    assert len(out) == 3


def test_post_filter_editor_conf_allowed_keeps_conf():
    """兜底：kb_editor + allow_confidential_preview=True → confidential 保留、secret 脱敏披露"""
    results = [_result("confidential"), _result("secret")]
    out = retriever._post_filter_by_permission(results, _ctx("kb_editor", POLICY_CONF_ONLY))
    titles = [r["classification"] for r in out]
    assert titles == ["confidential", "secret"]
    assert out[1]["masked"] is True


def test_post_filter_non_member_drops_all_conf_secret():
    """兜底：非成员 confidential 丢弃、secret 脱敏披露保留（masked）"""
    results = [_result("confidential"), _result("secret")]
    out = retriever._post_filter_by_permission(
        results, {"role": "user", "tenant_id": TENANT, "kb_memberships": {}, "kb_policies": {}}
    )
    assert len(out) == 1
    assert out[0]["classification"] == "secret"
    assert out[0]["masked"] is True
