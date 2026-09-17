"""
全局搜索：跨模块搜索技能、Agent、知识条目、用户
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.knowledge import _user_tenant_filter
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.agent import AgentTemplate
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.skill import Skill
from app.models.user import User
from app.schemas import ApiResponse

router = APIRouter()


@router.get("/global", response_model=ApiResponse)
async def global_search(
    q: str = Query(..., min_length=1, max_length=200, description="搜索关键词"),
    scope: str | None = Query(None, description="限定搜索范围：skills|agents|knowledge|users，逗号分隔"),
    limit: int = Query(5, ge=1, le=20, description="每类结果数量上限"),
    current_user: dict = Depends(get_current_user),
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
                # 仅返回可检索条目：已审批入库且内容非空（与 knowledge.py 搜索口径一致）
                KnowledgeItem.status == "approved",
                KnowledgeItem.content.isnot(None),
                KnowledgeItem.content != "",
            )
        )
        # S-5: 租户过滤——super_admin 全量（显式切换租户时按其过滤），其他用户仅本租户，无租户时返回空集
        user_tenant = _user_tenant_filter(current_user)
        if user_tenant is not None:
            kb_query = kb_query.where(KnowledgeBase.tenant_id == user_tenant)
        elif current_user.get("role") != "super_admin":
            kb_query = kb_query.where(False)
        kb_query = kb_query.order_by(KnowledgeItem.updated_at.desc()).limit(limit)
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
        # 安全修复：普通用户搜索结果不暴露 email/role，仅 admin/super_admin 可见
        privileged = current_user.get("role") in ("super_admin", "admin")
        result["users"] = [
            {
                "id": str(u.id),
                "username": u.username,
                "display_name": u.display_name,
                "type": "user",
                **({"email": u.email, "role": u.role} if privileged else {}),
            }
            for u in users
        ]

    total = sum(len(v) for v in result.values())
    return ApiResponse(data={"results": result, "total": total, "query": q})
