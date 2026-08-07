"""
全局搜索：跨模块搜索技能、Agent、知识条目、用户
"""
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_, func

from app.core.database import get_db
from app.models.user import User
from app.models.knowledge import KnowledgeItem, KnowledgeBase
from app.models.skill import Skill
from app.models.agent import AgentTemplate
from app.schemas import ApiResponse

router = APIRouter()


@router.get("/global", response_model=ApiResponse)
async def global_search(
    q: str = Query(..., min_length=1, max_length=200, description="搜索关键词"),
    scope: Optional[str] = Query(None, description="限定搜索范围：skills|agents|knowledge|users，逗号分隔"),
    limit: int = Query(5, ge=1, le=20, description="每类结果数量上限"),
    db: AsyncSession = Depends(get_db),
):
    """全局搜索：跨模块搜索技能、Agent、知识条目、用户

    返回按类型分组的结果：
    - skills: 技能列表
    - agents: Agent 模板列表
    - knowledge: 知识条目列表
    - users: 用户列表
    """
    scopes = [s.strip() for s in (scope or "").split(",") if s.strip()]
    if not scopes:
        scopes = ["skills", "agents", "knowledge", "users"]

    pattern = f"%{q}%"
    result = {}

    if "skills" in scopes:
        skills_query = (
            select(Skill)
            .where(
                or_(
                    Skill.display_name.ilike(pattern),
                    Skill.skill_name.ilike(pattern),
                    Skill.description.ilike(pattern),
                ),
                Skill.status == "published",
                Skill.visibility == "marketplace",
            )
            .order_by(Skill.updated_at.desc())
            .limit(limit)
        )
        skills = (await db.execute(skills_query)).scalars().all()
        result["skills"] = [
            {
                "id": str(s.id),
                "name": s.display_name,
                "description": s.description,
                "category": s.category,
                "type": "skill",
            }
            for s in skills
        ]

    if "agents" in scopes:
        agents_query = (
            select(AgentTemplate)
            .where(
                or_(
                    AgentTemplate.name.ilike(pattern),
                    AgentTemplate.description.ilike(pattern),
                ),
                AgentTemplate.visibility == "marketplace",
            )
            .order_by(AgentTemplate.updated_at.desc())
            .limit(limit)
        )
        agents = (await db.execute(agents_query)).scalars().all()
        result["agents"] = [
            {
                "id": str(a.id),
                "name": a.name,
                "description": a.description,
                "task_type": getattr(a, "task_type", None),
                "type": "agent",
            }
            for a in agents
        ]

    if "knowledge" in scopes:
        kb_query = (
            select(KnowledgeItem)
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
            .where(
                or_(
                    KnowledgeItem.title.ilike(pattern),
                    KnowledgeItem.content.ilike(pattern),
                ),
            )
            .order_by(KnowledgeItem.updated_at.desc())
            .limit(limit)
        )
        items = (await db.execute(kb_query)).scalars().all()
        result["knowledge"] = [
            {
                "id": str(i.id),
                "title": i.title,
                "file_type": i.file_type,
                "status": i.status,
                "type": "knowledge",
            }
            for i in items
        ]

    if "users" in scopes:
        users_query = (
            select(User)
            .where(
                or_(
                    User.username.ilike(pattern),
                    User.display_name.ilike(pattern),
                    User.email.ilike(pattern),
                ),
            )
            .order_by(User.created_at.desc())
            .limit(limit)
        )
        users = (await db.execute(users_query)).scalars().all()
        result["users"] = [
            {
                "id": str(u.id),
                "username": u.username,
                "display_name": u.display_name,
                "email": u.email,
                "role": u.role,
                "type": "user",
            }
            for u in users
        ]

    total = sum(len(v) for v in result.values())
    return ApiResponse(data={"results": result, "total": total, "query": q})