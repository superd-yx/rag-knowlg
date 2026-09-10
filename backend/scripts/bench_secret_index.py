"""M3 双索引检索 p95 基准：单索引基线 vs 无资格(单公开索引) vs 有资格(双索引并行)

在 backend 容器内运行（需真实 Milvus + embedding 模型）:
    docker compose exec -T backend python scripts/bench_secret_index.py

对比三种场景的检索延迟 p50/p95，验证双索引并行对 p95 的影响：
- A: SECRET_PHYSICAL_ISOLATION=False（单索引基线，现状）
- B: SECRET_PHYSICAL_ISOLATION=True + 无 secret 直访资格（只查公开索引）
- C: SECRET_PHYSICAL_ISOLATION=True + 有 secret 直访资格（公开 + 绝密双索引并行）

指标口径与 scripts/bench_permission_filter.py 一致（毫秒，p50/p95/p99）。
"""
import asyncio
import os
import statistics
import sys
import time

# 容器内以 scripts/bench_secret_index.py 直接运行，/app/scripts 不在 sys.path，
# 需把项目根（/app）加入路径以导入 app 包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import settings
from app.rag.embedding import embedding_manager
from app.rag.retriever import retriever

N = int(os.environ.get("BENCH_N", "10"))
QUERY = os.environ.get("BENCH_QUERY", "数控机床维护流程与点检标准")

# 有资格用户：kb_policies 中 allow_secret_preview=True 的成员
USER_WITH_SECRET = {
    "user_id": "bench-user-secret",
    "tenant_id": "default",
    "role": "user",
    "kb_memberships": {"kb-1": "member"},
    "kb_policies": {"kb-1": {"allow_confidential_preview": True, "allow_secret_preview": True}},
}
# 无资格用户：仅公开/内部可见
USER_WITHOUT_SECRET = {
    "user_id": "bench-user-plain",
    "tenant_id": "default",
    "role": "user",
    "kb_memberships": {"kb-1": "member"},
    "kb_policies": {"kb-1": {"allow_confidential_preview": True}},
}


async def bench_retrieve(user_context: dict | None, n: int) -> list[float]:
    """端到端检索（含 embedding/向量/关键词/兜底过滤），返回毫秒耗时列表"""
    times: list[float] = []
    for _ in range(n):
        t0 = time.perf_counter()
        try:
            await retriever.retrieve(QUERY, top_k=10, user_context=user_context)
            times.append((time.perf_counter() - t0) * 1000)
        except Exception as e:  # noqa: BLE001
            print(f"  [skip] 检索异常: {e}")
            break
    return times


def stats(times: list[float]) -> dict:
    if not times:
        return {"count": 0}

    def pct(s: list[float], p: float) -> float:
        i = min(len(s) - 1, int(len(s) * p))
        return round(s[i], 1)

    s = sorted(times)
    return {
        "count": len(s),
        "p50": pct(s, 0.50),
        "p95": pct(s, 0.95),
        "p99": pct(s, 0.99),
        "avg": round(statistics.mean(s), 1),
    }


async def main() -> None:
    await embedding_manager.load_model()
    print(f"query={QUERY!r} n={N}")

    # warmup：开关开启状态下先确保 secret 索引存在，并预热两场景
    # （secret collection 首次 load/建索引有额外开销，须在 warmup 内完成）
    settings.SECRET_PHYSICAL_ISOLATION = True
    try:
        from app.rag.es_client import es_client
        from app.rag.milvus_client import milvus_client

        milvus_client.ensure_collection(settings.MILVUS_COLLECTION_SECRET)
        es_client.ensure_index(settings.ES_INDEX_SECRET)
    except Exception as e:  # noqa: BLE001
        print(f"[warn] secret 索引创建失败（场景 C 将走降级）: {e}")
    print("warmup...")
    await bench_retrieve(USER_WITHOUT_SECRET, 3)
    await bench_retrieve(USER_WITH_SECRET, 3)
    settings.SECRET_PHYSICAL_ISOLATION = False

    # 场景 A：开关关闭（单索引基线）
    settings.SECRET_PHYSICAL_ISOLATION = False
    ta = await bench_retrieve(USER_WITHOUT_SECRET, N)
    # 场景 B：开关开启 + 无资格（单公开索引）
    settings.SECRET_PHYSICAL_ISOLATION = True
    tb = await bench_retrieve(USER_WITHOUT_SECRET, N)
    # 场景 C：开关开启 + 有资格（双索引并行）
    tc = await bench_retrieve(USER_WITH_SECRET, N)
    # 复位开关
    settings.SECRET_PHYSICAL_ISOLATION = False

    sa, sb, sc = stats(ta), stats(tb), stats(tc)
    rows = [("A 单索引基线(开关关)", sa), ("B 无资格·单公开索引", sb), ("C 有资格·双索引并行", sc)]
    print("\n=== 检索延迟对比 (ms) ===")
    print(f"{'场景':<24} {'count':>5} {'p50':>8} {'p95':>8} {'p99':>8} {'avg':>8}")
    for name, s in rows:
        print(f"{name:<24} {s.get('count', 0):>5} {s.get('p50', '-'):>8} "
              f"{s.get('p95', '-'):>8} {s.get('p99', '-'):>8} {s.get('avg', '-'):>8}")

    # p95 delta（C vs A）：负值表示更快（更优），仅当劣化 >10% 时告警
    if sa.get("p95") and sc.get("p95"):
        delta = (sc["p95"] - sa["p95"]) / sa["p95"] * 100
        verdict = "OK(≤10%劣化)" if delta <= 10 else "WARN(劣化>10%)"
        print(f"\nC vs A p95 delta: {delta:+.1f}% [{verdict}]")
    if sa.get("p95") and sb.get("p95"):
        delta_b = (sb["p95"] - sa["p95"]) / sa["p95"] * 100
        print(f"B vs A p95 delta: {delta_b:+.1f}%")
    # 双索引并行开销（C vs B）：两者同为开关开启态，差异即双索引并行的净开销
    if sb.get("p95") and sc.get("p95"):
        delta_cb = (sc["p95"] - sb["p95"]) / sb["p95"] * 100
        print(f"C vs B p95 delta(双索引净开销): {delta_cb:+.1f}% "
              f"[{'OK(≤10%)' if delta_cb <= 10 else 'WARN(>10%)'}]")


if __name__ == "__main__":
    asyncio.run(main())
