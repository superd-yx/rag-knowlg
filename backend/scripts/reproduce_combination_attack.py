"""M5 组合攻击复现样例（可在 backend 容器内运行）

用法:
    docker compose exec -T backend python scripts/reproduce_combination_attack.py

模拟同一会话连续提问、每轮命中 secret 片段，复现 chat.py 的组合攻击防护链路：
1. bump_secret_hits 累计会话 secret 命中数（Redis INCRBY + 首次写入设 30min TTL，滑动窗口）
2. 累计 > COMBINATION_ATTACK_LIMIT（默认 10）触发阈值判定
3. 触发后模拟 chat.py 降级动作：secret 正文替换为审批提示 + _degraded 标记
4. 审计告警 key 置位（同一 30min 窗口只告警一次）

输出可对照 chat.py 3223-3277 行（M5 组合攻击防护）与
backend/app/services/output_protection.py 验证行为一致。
"""
import asyncio
import os
import sys

# 容器内以 scripts/xxx.py 直接运行，/app/scripts 不在 sys.path，需加项目根
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import settings
from app.core.security import get_redis
from app.services.output_protection import (
    SECRET_HITS_TTL,
    attack_alerted_key,
    bump_secret_hits,
    is_combination_attack_exceeded,
    secret_hits_key,
)

LIMIT = settings.COMBINATION_ATTACK_LIMIT   # 默认 10
PER_ROUND_HITS = 2   # 每轮提问命中的 secret 片段数
ROUNDS = 8           # 连续提问轮数（8 轮 × 2 = 16 > 10，第 6 轮起触发）
SESSION_ID = "demo-m5-combination-attack"


async def main() -> None:
    redis = await get_redis()
    # 清理历史 key（幂等复现）
    await redis.delete(secret_hits_key(SESSION_ID))
    await redis.delete(attack_alerted_key(SESSION_ID))

    print(f"复现参数：COMBINATION_ATTACK_LIMIT={LIMIT}，每轮命中 secret={PER_ROUND_HITS}，轮数={ROUNDS}")
    print(f"触发条件：累计命中 > {LIMIT}（预计第 {LIMIT // PER_ROUND_HITS + 1} 轮触发）\n")
    print(f"{'轮次':<4} {'本轮命中':<8} {'累计命中':<8} {'阈值判定':<10} 服务端降级动作")
    print("-" * 72)

    alerted = False
    degraded_round = None
    for rnd in range(1, ROUNDS + 1):
        total = await bump_secret_hits(redis, SESSION_ID, PER_ROUND_HITS)
        exceeded = is_combination_attack_exceeded(total)
        if exceeded:
            # 模拟 chat.py 3244-3248：secret 正文替换为审批提示 + _degraded
            doc = {"content": "（知识库中存在相关密级内容，需审批后查看）", "_degraded": True}
            action = f"secret 正文降级: {doc['content']}，_degraded=True"
            if not alerted:
                alerted = True
                # 模拟 chat.py 3254-3277：窗口内只告警一次
                await redis.set(attack_alerted_key(SESSION_ID), "1", ex=SECRET_HITS_TTL)
                action += "；落审计 combination_attack（窗口内仅一次）"
            if degraded_round is None:
                degraded_round = rnd
        else:
            action = "正常返回 secret 原文（未超阈值）"
        print(f"{rnd:<4} {PER_ROUND_HITS:<8} {total:<8} {'触发' if exceeded else '未触发':<10} {action}")

    print("-" * 72)
    ttl = await redis.ttl(secret_hits_key(SESSION_ID))
    total_now = await redis.get(secret_hits_key(SESSION_ID))
    alerted_flag = await redis.get(attack_alerted_key(SESSION_ID))
    print("验证结果：")
    print(f"  1. 计数器 {secret_hits_key(SESSION_ID)} 累计={total_now}，TTL={ttl}s"
          f"（首次写入设 30min={SECRET_HITS_TTL}s，滑动窗口生效）")
    print(f"  2. 首次触发降级轮次：第 {degraded_round} 轮"
          f"（累计 {PER_ROUND_HITS * degraded_round} > {LIMIT}）")
    print(f"  3. 审计告警去重 key 已置位（窗口内只告警一次）：{alerted_flag}")

    # 清理演示 key（不影响线上会话）
    await redis.delete(secret_hits_key(SESSION_ID))
    await redis.delete(attack_alerted_key(SESSION_ID))
    print("  4. 已清理演示 key")


if __name__ == "__main__":
    asyncio.run(main())
