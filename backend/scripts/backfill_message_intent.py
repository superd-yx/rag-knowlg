"""一次性回填历史 user 消息的 intent，供数据看板"热门检索关键词/意图"聚合统计。

- 仅对 intent 为 NULL 的 user 消息补全
- 使用规则路径（<5ms，无 LLM 调用），规则未命中时回退 knowledge_qa（与线上 classify 默认一致）
用法: python scripts/backfill_message_intent.py
"""
import asyncio
from sqlalchemy import select, update, func
from app.core.database import async_session_factory
from app.models.chat import ChatMessage
from app.rag.intent import intent_classifier, INTENT_KNOWLEDGE_QA


async def main() -> None:
    updated = 0
    async with async_session_factory() as db:
        total = (await db.execute(
            select(func.count()).select_from(ChatMessage).where(
                ChatMessage.role == "user", ChatMessage.intent.is_(None)
            )
        )).scalar() or 0
        print(f"待回填的 user 消息: {total}")

        # 分页处理，避免一次性加载过多
        offset = 0
        batch = 200
        while True:
            rows = (await db.execute(
                select(ChatMessage.id, ChatMessage.content)
                .where(ChatMessage.role == "user", ChatMessage.intent.is_(None))
                .order_by(ChatMessage.created_at.asc())
                .offset(offset).limit(batch)
            )).all()
            if not rows:
                break
            for mid, content in rows:
                intent_label = INTENT_KNOWLEDGE_QA
                try:
                    rule_result = intent_classifier._classify_by_rule((content or "").strip())
                    if rule_result:
                        intent_label = rule_result.intent
                except Exception:
                    intent_label = INTENT_KNOWLEDGE_QA
                await db.execute(
                    update(ChatMessage).where(ChatMessage.id == mid).values(intent=intent_label)
                )
                updated += 1
            await db.commit()
            print(f"  已回填 {updated}/{total}", flush=True)
            if len(rows) < batch:
                break
            offset += batch

    print(f"done: 回填 {updated} 条 intents")


asyncio.run(main())