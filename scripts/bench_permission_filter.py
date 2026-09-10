"""P0-01 预压测：权限过滤对检索延迟的影响（p99 delta ≤ 10%）

在 backend 容器内运行: docker compose exec -T backend python scripts/bench_permission_filter.py
对 Milvus 分别测：tenant-only 过滤 vs 完整权限过滤(含 classification+kb 预过滤 + 源头拦截 count 查询)，
对比 p50/p99 延迟。
"""
import asyncio
import time

from app.core.config import settings
from app.rag.embedding import embedding_manager
from app.rag.milvus_client import milvus_client
from app.rag.retriever import retriever

N = 10


async def bench_one(filter_expr):
    emb = await embedding_manager.embed_query("数控机床维护流程与点检标准")
    times = []
    for _ in range(N):
        t0 = time.perf_counter()
        await asyncio.to_thread(
            milvus_client.search, emb, top_k=10, filter_expr=filter_expr
        )
        times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    return times


async def main():
    await embedding_manager.load_model()
    # 受限用户：tenant + 密级/KB 源头预过滤
    full_expr = (
        'tenant_id == "default" and (classification in ["public", "internal"] or '
        '(classification in ["confidential", "secret"] and kb_id in ["kb-1", "kb-2"]))'
    )
    tenant_expr = 'tenant_id == "default"'
    print("warmup...")
    await bench_one(tenant_expr)
    t_tenant = await bench_one(tenant_expr)
    t_full = await bench_one(full_expr)
    # 额外测源头拦截 count（受限用户一次）
    c_times = []
    for _ in range(N):
        t0 = time.perf_counter()
        try:
            await asyncio.to_thread(
                milvus_client.get_collection().query,
                expr='tenant_id == "default" and classification in ["confidential", "secret"] and kb_id not in ["kb-1", "kb-2"]',
                output_fields=["count(*)"],
            )
        except Exception as e:
            c_times.append(-1)
            break
        c_times.append((time.perf_counter() - t0) * 1000)

    def stats(t):
        t = sorted(t for t in t if t > 0)
        if not t:
            return {"p50": -1, "p99": -1, "n": 0}
        p50 = t[len(t) // 2]
        p99 = t[int(len(t) * 0.99) - 1]
        return {"p50": round(p50, 2), "p99": round(p99, 2), "n": len(t)}

    s_tenant = stats(t_tenant)
    s_full = stats(t_full)
    s_count = stats(c_times)
    print(f"tenant-only  : {s_tenant} ms")
    print(f"permission   : {s_full} ms")
    print(f"count query  : {s_count} ms")
    delta_p99 = (s_full["p99"] - s_tenant["p99"]) / max(s_tenant["p99"], 0.001) * 100
    print(f"p99 delta    : {delta_p99:.1f}%  (目标 ≤10%)")
    print("RESULT:", "PASS" if delta_p99 <= 10 else "FAIL")


if __name__ == "__main__":
    asyncio.run(main())
