import asyncio, sys
sys.path.insert(0, '/app')
from app.core.database import async_session_factory
from sqlalchemy import text

async def check():
    async with async_session_factory() as db:
        r = await db.execute(text("SELECT table_name FROM information_schema.tables WHERE table_name = 'skill_favorites'"))
        table = r.scalar()
        print('skill_favorites table:', 'EXISTS' if table else 'NOT FOUND')
        
        r = await db.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'skill_favorites' ORDER BY ordinal_position"))
        cols = [row[0] for row in r.fetchall()]
        print('skill_favorites columns:', cols)

asyncio.run(check())