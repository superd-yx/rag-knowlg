"""
技能市场 API 接口

功能：
- 技能模板 CRUD（admin 管理系统模板 + 自定义模板）
- 技能实例 CRUD（用户创建/编辑/删除/发布）
- 技能执行（直接 API 调用 + 对话内 /skill_name 命令由 chat.py 处理）
- 执行历史查询
"""
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.logging import logger
from app.core.security import PermissionChecker, get_current_user
from app.models.skill import Skill, SkillExecution, SkillFavorite, SkillMember, SkillRating, SkillTemplate, SkillVersion
from app.models.user import User
from app.schemas import (
    ApiResponse,
    SkillCreate,
    SkillExecuteRequest,
    SkillExecutionResponse,
    SkillFromTemplateCreate,
    SkillGenerateRequest,
    SkillGenerateResponse,
    SkillMemberCreate,
    SkillMemberResponse,
    SkillRatingRequest,
    SkillRatingResponse,
    SkillResponse,
    SkillTemplateCreate,
    SkillTemplateResponse,
    SkillUpdate,
    SkillUserRatingResponse,
    SkillVersionResponse,
    SkillVersionRollbackRequest,
)

router = APIRouter()


def _user_skill_permission(skill: Skill, current_user: dict) -> str | None:
    """返回当前用户对技能的最高权限角色；无权限返回 None

    - 全局 admin/super_admin 或技能 owner → "owner"
    - SkillMember.role: read / modify / execute（由调用方查表）
    """
    if not skill:
        return None
    role = current_user.get("role")
    user_id = uuid.UUID(current_user["user_id"])
    if role in ("super_admin", "admin") or skill.owner_id == user_id:
        return "owner"
    return None


async def _skill_member_role(skill_id, current_user: dict, db: AsyncSession) -> str | None:
    """查询当前用户在技能成员表中的角色（无记录返回 None）"""
    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        return "owner"
    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(SkillMember).where(
            SkillMember.skill_id == skill_id,
            SkillMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    return member.role if member else None


async def _require_skill_modify(skill: Skill, current_user: dict, db: AsyncSession) -> None:
    """校验用户对技能有修改权限（owner/admin 或 member.role=modify），否则 403"""
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    if _user_skill_permission(skill, current_user) == "owner":
        return
    member_role = await _skill_member_role(skill.id, current_user, db)
    if member_role == "modify":
        return
    raise HTTPException(status_code=403, detail="您没有修改该技能的权限")


async def _require_skill_execute(skill: Skill, current_user: dict, db: AsyncSession) -> None:
    """校验用户对技能有执行权限（owner/admin 或 member.role in execute/modify），否则 403"""
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    if _user_skill_permission(skill, current_user) == "owner":
        return
    member_role = await _skill_member_role(skill.id, current_user, db)
    if member_role in ("execute", "modify"):
        return
    raise HTTPException(status_code=403, detail="您没有权限使用该技能")


# ==================== 技能成员权限管理 ====================

@router.get("/{skill_id}/members", response_model=list[SkillMemberResponse])
async def list_skill_members(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取技能成员列表（需有查看权限）"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    if _user_skill_permission(skill, current_user) != "owner":
        member_role = await _skill_member_role(skill_id, current_user, db)
        if not member_role:
            raise HTTPException(status_code=403, detail="您没有权限查看该技能的成员")
    result = await db.execute(
        select(SkillMember).where(SkillMember.skill_id == skill_id).order_by(SkillMember.created_at.asc())
    )
    members = result.scalars().all()
    if not members:
        return []
    # 关联 User 表，填充用户名/姓名/工号供前端展示
    user_ids = [m.user_id for m in members]
    users_result = await db.execute(select(User).where(User.id.in_(user_ids)))
    user_map = {u.id: u for u in users_result.scalars().all()}
    return [
        SkillMemberResponse(
            id=m.id,
            skill_id=m.skill_id,
            user_id=m.user_id,
            role=m.role,
            created_at=m.created_at,
            username=user_map[m.user_id].username if m.user_id in user_map else None,
            display_name=user_map[m.user_id].display_name if m.user_id in user_map else None,
            employee_no=user_map[m.user_id].employee_no if m.user_id in user_map else None,
        )
        for m in members
    ]


@router.post("/{skill_id}/members", response_model=SkillMemberResponse)
async def add_skill_member(
    skill_id: uuid.UUID,
    data: SkillMemberCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """添加技能成员（owner/admin 可操作）"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    await _require_skill_modify(skill, current_user, db)

    try:
        user_uuid = uuid.UUID(data.user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="user_id 格式无效")
    if skill.owner_id == user_uuid:
        raise HTTPException(status_code=400, detail="创建者已拥有全部权限，无需添加")

    existing = await db.execute(
        select(SkillMember).where(
            SkillMember.skill_id == skill_id,
            SkillMember.user_id == user_uuid,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="该用户已是成员")

    member = SkillMember(skill_id=skill_id, user_id=user_uuid, role=data.role)
    db.add(member)
    await db.commit()
    await db.refresh(member)
    return member


@router.put("/{skill_id}/members/{user_id}", response_model=SkillMemberResponse)
async def update_skill_member_role(
    skill_id: uuid.UUID,
    user_id: uuid.UUID,
    data: SkillMemberCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """修改技能成员角色（owner/admin 可操作）"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    await _require_skill_modify(skill, current_user, db)
    result = await db.execute(
        select(SkillMember).where(
            SkillMember.skill_id == skill_id,
            SkillMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    member.role = data.role
    await db.commit()
    await db.refresh(member)
    return member


@router.delete("/{skill_id}/members/{user_id}", response_model=ApiResponse)
async def remove_skill_member(
    skill_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """移除技能成员（owner/admin 可操作）"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    await _require_skill_modify(skill, current_user, db)
    result = await db.execute(
        select(SkillMember).where(
            SkillMember.skill_id == skill_id,
            SkillMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    await db.delete(member)
    await db.commit()
    return ApiResponse(message="成员已移除")

# skill_name 命名规则：中英文 + 数字 + 下划线，1-50 字符，不能以数字开头
_SKILL_NAME_PATTERN = re.compile(r'^[a-zA-Z\u4e00-\u9fa5][a-zA-Z0-9\u4e00-\u9fa5_]{0,49}$')

# 技能分类映射
SKILL_CATEGORIES = [
    {"value": "document_processing", "label": "文档处理", "icon": "FileTextOutlined"},
    {"value": "knowledge_qa", "label": "知识问答", "icon": "SearchOutlined"},
    {"value": "data_analysis", "label": "数据分析", "icon": "BarChartOutlined"},
    {"value": "workflow_guide", "label": "流程引导", "icon": "ExperimentOutlined"},
    {"value": "translation", "label": "翻译", "icon": "TranslationOutlined"},
    {"value": "other", "label": "其他", "icon": "ToolOutlined"},
]


def _validate_skill_name(skill_name: str):
    """校验 skill_name 命名规则"""
    if not _SKILL_NAME_PATTERN.match(skill_name):
        raise HTTPException(
            status_code=422,
            detail="技能名称需以中英文字母开头，仅含中英文/数字/下划线，1-50 字符",
        )


def _get_tenant_filter(tenant_id: uuid.UUID | None):
    """构造租户过滤条件：super_admin (tenant_id=None) 查全局，普通租户查自己 + 系统模板(tenant_id IS NULL)"""
    if tenant_id is None:
        return None
    return or_(Skill.tenant_id == tenant_id, Skill.tenant_id.is_(None))


def _get_template_tenant_filter(tenant_id: uuid.UUID | None):
    """模板租户过滤：系统模板(tenant_id IS NULL) + 同租户自定义模板"""
    if tenant_id is None:
        return None
    return or_(SkillTemplate.tenant_id == tenant_id, SkillTemplate.tenant_id.is_(None))


# ==================== 技能模板 ====================

@router.get("/templates", response_model=list[SkillTemplateResponse])
async def list_templates(
    category: str | None = Query(None, description="分类筛选"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取技能模板列表（系统模板 + 同租户自定义模板）"""
    query = select(SkillTemplate).where(SkillTemplate.status == "published")
    tenant_id = current_user.get("tenant_id")
    tenant_filter = _get_template_tenant_filter(tenant_id)
    if tenant_filter is not None:
        query = query.where(tenant_filter)
    if category:
        query = query.where(SkillTemplate.category == category)
    query = query.order_by(SkillTemplate.is_system.desc(), SkillTemplate.created_at.asc())
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/templates/{template_id}", response_model=SkillTemplateResponse)
async def get_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取模板详情"""
    template = await db.get(SkillTemplate, template_id)
    if not template or template.status != "published":
        raise HTTPException(status_code=404, detail="模板不存在")
    # 租户隔离检查
    tenant_id = current_user.get("tenant_id")
    if template.tenant_id is not None and template.tenant_id != tenant_id and tenant_id is not None:
        raise HTTPException(status_code=404, detail="模板不存在")
    return template


@router.post("/templates", response_model=SkillTemplateResponse)
async def create_template(
    data: SkillTemplateCreate,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """创建自定义模板（仅 admin）"""
    # 检查 name 唯一性
    existing = await db.execute(select(SkillTemplate).where(SkillTemplate.name == data.name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"模板 name '{data.name}' 已存在")

    template = SkillTemplate(
        name=data.name,
        display_name=data.display_name,
        description=data.description,
        icon=data.icon,
        category=data.category,
        parameter_schema=data.parameter_schema,
        prompt_template=data.prompt_template,
        prompt_config=data.prompt_config,
        kb_binding_strategy=data.kb_binding_strategy,
        enable_rag=data.enable_rag,
        enable_attachment=data.enable_attachment,
        llm_config=data.llm_config,
        output_format=data.output_format,
        is_system=False,
        author_id=uuid.UUID(current_user["user_id"]),
        tenant_id=current_user.get("tenant_id"),
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)
    return template


@router.put("/templates/{template_id}", response_model=SkillTemplateResponse)
async def update_template(
    template_id: uuid.UUID,
    data: SkillTemplateCreate,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新自定义模板（系统模板不可编辑）"""
    template = await db.get(SkillTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if template.is_system:
        raise HTTPException(status_code=403, detail="系统模板不可编辑")

    template.display_name = data.display_name
    template.description = data.description
    template.icon = data.icon
    template.category = data.category
    template.parameter_schema = data.parameter_schema
    template.prompt_template = data.prompt_template
    template.prompt_config = data.prompt_config
    template.kb_binding_strategy = data.kb_binding_strategy
    template.enable_rag = data.enable_rag
    template.enable_attachment = data.enable_attachment
    template.llm_config = data.llm_config
    template.output_format = data.output_format
    await db.commit()
    await db.refresh(template)
    return template


@router.delete("/templates/{template_id}", response_model=ApiResponse)
async def delete_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除自定义模板（系统模板不可删）"""
    template = await db.get(SkillTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if template.is_system:
        raise HTTPException(status_code=403, detail="系统模板不可删除")
    await db.delete(template)
    await db.commit()
    return ApiResponse(message="模板已删除")


# ==================== 技能实例 ====================

@router.get("/market", response_model=ApiResponse)
async def list_market_skills(
    category: str | None = Query(None, description="分类筛选"),
    keyword: str | None = Query(None, description="搜索关键词"),
    order_by: str | None = Query("usage", description="排序字段: usage/rating/created/name"),
    order_dir: str | None = Query("desc", description="排序方向: asc/desc"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """技能市场列表（visibility=marketplace + 同租户）"""
    query = select(Skill).where(
        Skill.visibility == "marketplace",
        Skill.status == "published",
    )
    tenant_id = current_user.get("tenant_id")
    tenant_filter = _get_tenant_filter(tenant_id)
    if tenant_filter is not None:
        query = query.where(tenant_filter)
    if category:
        query = query.where(Skill.category == category)
    if keyword:
        query = query.where(
            or_(Skill.display_name.ilike(f"%{keyword}%"), Skill.description.ilike(f"%{keyword}%"))
        )

    # 排序
    order_map = {
        "usage": Skill.usage_count,
        "rating": Skill.rating_avg,
        "created": Skill.created_at,
        "name": Skill.display_name,
    }
    order_col = order_map.get(order_by, Skill.usage_count)
    if order_dir == "asc":
        query = query.order_by(order_col.asc())
    else:
        query = query.order_by(order_col.desc())

    # 分页
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar() or 0
    query = query.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(query)
    items = result.scalars().all()
    items_out = [SkillResponse.model_validate(s).model_dump(mode="json") for s in items]
    return ApiResponse(data={"items": items_out, "total": total, "page": page, "page_size": page_size})


@router.get("/my", response_model=list[SkillResponse])
async def list_my_skills(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """我的技能列表"""
    query = select(Skill).where(Skill.owner_id == uuid.UUID(current_user["user_id"]))
    query = query.order_by(Skill.created_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@router.post("/{skill_id}/install", response_model=SkillResponse)
async def install_skill(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """安装技能：把目标技能克隆为当前用户自己的技能（用于我的收藏页「安装」）"""
    user_id = uuid.UUID(current_user["user_id"])
    tenant_id = current_user.get("tenant_id")

    src = await db.execute(select(Skill).where(Skill.id == skill_id))
    src = src.scalar_one_or_none()
    if not src:
        raise HTTPException(status_code=404, detail="技能不存在")

    # 已是自己的技能，直接返回
    if src.owner_id == user_id:
        return src

    # 克隆技能名：同租户唯一，冲突则追加 "_install" / "_install_2"...
    base_name = src.skill_name
    new_name = base_name
    suffix = 2
    while True:
        existing_q = select(Skill).where(Skill.skill_name == new_name)
        if tenant_id is not None:
            existing_q = existing_q.where(Skill.tenant_id == tenant_id)
        else:
            existing_q = existing_q.where(Skill.tenant_id.is_(None))
        existing = await db.execute(existing_q)
        if not existing.scalar_one_or_none():
            break
        if suffix == 2:
            new_name = f"{base_name}_install"
        else:
            new_name = f"{base_name}_install_{suffix}"
        suffix += 1

    clone = Skill(
        skill_name=new_name,
        display_name=f"{src.display_name}（已安装）",
        description=src.description,
        icon=src.icon,
        category=src.category,
        template_id=src.template_id,
        prompt_template=src.prompt_template,
        prompt_config=src.prompt_config,
        parameter_schema=src.parameter_schema,
        kb_ids=src.kb_ids or [],
        enable_rag=src.enable_rag,
        enable_attachment=src.enable_attachment,
        llm_config=src.llm_config,
        output_format=src.output_format,
        owner_id=user_id,
        tenant_id=tenant_id,
        visibility="private",
        status="draft",
    )
    db.add(clone)
    await db.commit()
    await db.refresh(clone)
    return clone


# ==================== 收藏 ====================

@router.post("/{skill_id}/favorite", response_model=ApiResponse)
async def toggle_favorite(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """切换收藏状态：已收藏则取消，未收藏则添加"""
    user_id = uuid.UUID(current_user["user_id"])
    # 检查技能是否存在
    skill = await db.execute(select(Skill).where(Skill.id == skill_id))
    if not skill.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="技能不存在")

    existing = await db.execute(
        select(SkillFavorite).where(
            SkillFavorite.skill_id == skill_id,
            SkillFavorite.user_id == user_id,
        )
    )
    fav = existing.scalar_one_or_none()
    if fav:
        await db.delete(fav)
        await db.flush()
        return ApiResponse(message="已取消收藏", data={"favorited": False})
    else:
        fav = SkillFavorite(skill_id=skill_id, user_id=user_id)
        db.add(fav)
        await db.flush()
        return ApiResponse(message="已收藏", data={"favorited": True})


@router.get("/favorites", response_model=ApiResponse)
async def list_favorites(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取我的收藏列表"""
    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(Skill)
        .join(SkillFavorite, SkillFavorite.skill_id == Skill.id)
        .where(SkillFavorite.user_id == user_id)
        .order_by(SkillFavorite.created_at.desc())
    )
    skills = result.scalars().all()
    items = [SkillResponse.model_validate(s).model_dump(mode="json") for s in skills]
    return ApiResponse(data={"items": items, "total": len(items)})


# ==================== 批量操作 ====================

class BatchSkillRequest(BaseModel):
    skill_ids: list[uuid.UUID]
    action: str  # publish | unpublish | delete


@router.post("/batch", response_model=ApiResponse)
async def batch_skill_operation(
    body: BatchSkillRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量操作技能：上架/下架/删除"""
    if not body.skill_ids:
        raise HTTPException(status_code=400, detail="技能 ID 列表不能为空")
    if body.action not in ("publish", "unpublish", "delete"):
        raise HTTPException(status_code=400, detail="action 必须为 publish / unpublish / delete")

    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(Skill).where(Skill.id.in_(body.skill_ids), Skill.owner_id == user_id)
    )
    skills = result.scalars().all()
    if not skills:
        raise HTTPException(status_code=404, detail="未找到可操作的技能")

    if body.action == "delete":
        for s in skills:
            await db.delete(s)
        await db.flush()
        return ApiResponse(message=f"已删除 {len(skills)} 个技能", data={"count": len(skills)})
    else:
        new_status = "published" if body.action == "publish" else "unpublished"
        for s in skills:
            s.status = new_status
        await db.flush()
        action_label = "上架" if body.action == "publish" else "下架"
        return ApiResponse(message=f"已{action_label} {len(skills)} 个技能", data={"count": len(skills)})


# ==================== 分类 ====================
# 注意：静态路径必须声明在动态路径 /{skill_id} 之前，否则会被拦截返回 422

@router.get("/categories", response_model=list)
async def list_categories(
    current_user: dict = Depends(get_current_user),
):
    """获取技能分类列表"""
    return SKILL_CATEGORIES


# ==================== 技能智能生成 ====================
# 注意：静态路径 /generate 声明在动态路径 /{skill_id} 之前，避免被拦截

@router.post("/generate", response_model=SkillGenerateResponse)
async def generate_skill(
    data: SkillGenerateRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """根据业务需求自动生成技能草稿（一次性生成，不落库）

    返回规范化草稿供前端预览，确认后由 POST /skill 创建 draft。
    """
    from app.rag.skill_generator import generate_skill_from_requirement

    # 查询当前租户可用知识库（供生成感知；无租户的非超管返回空）
    available_kbs = []
    try:
        from app.models.knowledge import KnowledgeBase
        kb_query = select(KnowledgeBase)
        tenant_id = current_user.get("tenant_id")
        if tenant_id is not None:
            kb_query = kb_query.where(KnowledgeBase.tenant_id == tenant_id)
        elif current_user.get("role") != "super_admin":
            kb_query = kb_query.where(False)
        kb_result = await db.execute(kb_query.limit(50))
        available_kbs = [{"id": str(kb.id), "name": kb.name} for kb in kb_result.scalars().all()]
    except Exception as e:
        logger.warning(f"技能生成查询知识库失败: {e}")

    return await generate_skill_from_requirement(data.requirement, available_kbs)


# ==================== 执行历史 ====================

@router.get("/executions", response_model=list[SkillExecutionResponse])
async def list_my_executions(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    skill_id: uuid.UUID | None = Query(None, description="按技能 ID 筛选"),
    status: str | None = Query(None, description="按状态筛选：success|failed|running"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """我的技能执行历史"""
    conditions = [SkillExecution.user_id == uuid.UUID(current_user["user_id"])]
    if skill_id:
        conditions.append(SkillExecution.skill_id == skill_id)
    if status:
        conditions.append(SkillExecution.status == status)
    query = select(SkillExecution).where(*conditions).order_by(
        SkillExecution.created_at.desc()
    ).limit(limit).offset(offset)
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/{skill_id}", response_model=SkillResponse)
async def get_skill(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取技能详情（owner 或 marketplace 可见）"""
    skill = await db.get(Skill, skill_id)
    if not skill or skill.status not in ("published", "draft"):
        raise HTTPException(status_code=404, detail="技能不存在")
    # 权限：owner 或 marketplace/shared 可见
    user_id = uuid.UUID(current_user["user_id"])
    role = current_user.get("role")
    if skill.owner_id != user_id and role not in ("super_admin", "admin"):
        if skill.visibility not in ("marketplace", "shared"):
            raise HTTPException(status_code=404, detail="技能不存在")
        # 租户隔离
        tenant_id = current_user.get("tenant_id")
        if skill.tenant_id is not None and skill.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="技能不存在")
    return skill


@router.post("", response_model=SkillResponse)
async def create_skill(
    data: SkillCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建自定义技能"""
    _validate_skill_name(data.skill_name)

    # 检查 skill_name 同租户唯一性
    tenant_id = current_user.get("tenant_id")
    existing_q = select(Skill).where(Skill.skill_name == data.skill_name)
    if tenant_id is not None:
        existing_q = existing_q.where(Skill.tenant_id == tenant_id)
    else:
        existing_q = existing_q.where(Skill.tenant_id.is_(None))
    existing = await db.execute(existing_q)
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"技能名 '/{data.skill_name}' 已存在")

    skill = Skill(
        skill_name=data.skill_name,
        display_name=data.display_name,
        description=data.description,
        icon=data.icon,
        category=data.category,
        prompt_template=data.prompt_template,
        prompt_config=data.prompt_config,
        parameter_schema=data.parameter_schema,
        kb_ids=data.kb_ids,
        data_source_ids=data.data_source_ids,
        enable_rag=data.enable_rag,
        enable_attachment=data.enable_attachment,
        llm_config=data.llm_config,
        output_format=data.output_format,
        owner_id=uuid.UUID(current_user["user_id"]),
        tenant_id=tenant_id,
        visibility=data.visibility,
        status="draft",
    )
    db.add(skill)
    await db.commit()
    await db.refresh(skill)
    return skill


@router.post("/from-template/{template_id}", response_model=SkillResponse)
async def create_skill_from_template(
    template_id: uuid.UUID,
    data: SkillFromTemplateCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """从模板创建技能"""
    _validate_skill_name(data.skill_name)

    template = await db.get(SkillTemplate, template_id)
    if not template or template.status != "published":
        raise HTTPException(status_code=404, detail="模板不存在")
    # 租户隔离检查
    tenant_id = current_user.get("tenant_id")
    if template.tenant_id is not None and template.tenant_id != tenant_id and tenant_id is not None:
        raise HTTPException(status_code=404, detail="模板不存在")

    # KB 绑定策略校验
    if template.kb_binding_strategy == "required" and not data.kb_ids:
        raise HTTPException(status_code=422, detail="该模板要求绑定至少一个知识库")

    # 检查 skill_name 同租户唯一性
    existing_q = select(Skill).where(Skill.skill_name == data.skill_name)
    if tenant_id is not None:
        existing_q = existing_q.where(Skill.tenant_id == tenant_id)
    else:
        existing_q = existing_q.where(Skill.tenant_id.is_(None))
    existing = await db.execute(existing_q)
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"技能名 '/{data.skill_name}' 已存在")

    skill = Skill(
        skill_name=data.skill_name,
        display_name=template.display_name,
        description=template.description,
        icon=template.icon,
        category=template.category,
        template_id=template.id,
        prompt_template=data.prompt_template or template.prompt_template,
        prompt_config=data.prompt_config or template.prompt_config,
        parameter_schema=template.parameter_schema,
        kb_ids=data.kb_ids,
        enable_rag=template.enable_rag,
        enable_attachment=template.enable_attachment,
        llm_config=data.llm_config or template.llm_config,
        output_format=template.output_format,
        owner_id=uuid.UUID(current_user["user_id"]),
        tenant_id=tenant_id,
        visibility=data.visibility,
        status="draft",
    )
    db.add(skill)

    # 模板使用计数 +1
    template.usage_count = (template.usage_count or 0) + 1

    await db.commit()
    await db.refresh(skill)
    return skill


@router.put("/{skill_id}", response_model=SkillResponse)
async def update_skill(
    skill_id: uuid.UUID,
    data: SkillUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新技能（仅 owner）"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    user_id = uuid.UUID(current_user["user_id"])
    role = current_user.get("role")
    if skill.owner_id != user_id and role not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权修改他人技能")

    # 创建版本快照（更新前保存当前状态）
    new_version = (skill.version or 0) + 1
    snapshot = SkillVersion(
        skill_id=skill.id,
        version=new_version,
        display_name=skill.display_name,
        description=skill.description,
        prompt_template=skill.prompt_template,
        prompt_config=skill.prompt_config,
        parameter_schema=skill.parameter_schema,
        llm_config=skill.llm_config,
        output_format=skill.output_format,
        changed_by=user_id,
        change_reason=getattr(data, "change_reason", None),
    )
    db.add(snapshot)

    # 按字段更新（仅非 None 值）
    update_fields = ["display_name", "description", "icon", "prompt_template",
                     "prompt_config", "parameter_schema", "kb_ids", "data_source_ids",
                     "enable_rag", "enable_attachment", "llm_config", "output_format", "visibility", "status"]
    for field in update_fields:
        value = getattr(data, field)
        if value is not None:
            setattr(skill, field, value)
    skill.version = new_version
    await db.commit()
    await db.refresh(skill)
    return skill


@router.delete("/{skill_id}", response_model=ApiResponse)
async def delete_skill(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除技能（仅 owner）"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    user_id = uuid.UUID(current_user["user_id"])
    role = current_user.get("role")
    if skill.owner_id != user_id and role not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权删除他人技能")
    await db.delete(skill)
    await db.commit()
    return ApiResponse(message="技能已删除")


@router.post("/{skill_id}/publish", response_model=SkillResponse)
async def publish_skill(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """发布技能到市场"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    user_id = uuid.UUID(current_user["user_id"])
    if skill.owner_id != user_id:
        raise HTTPException(status_code=403, detail="无权发布他人技能")
    skill.visibility = "marketplace"
    skill.status = "published"
    await db.commit()
    await db.refresh(skill)
    return skill


@router.post("/{skill_id}/unpublish", response_model=SkillResponse)
async def unpublish_skill(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """从市场下架技能"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    user_id = uuid.UUID(current_user["user_id"])
    if skill.owner_id != user_id:
        raise HTTPException(status_code=403, detail="无权下架他人技能")
    skill.visibility = "private"
    await db.commit()
    await db.refresh(skill)
    return skill


# ==================== 技能执行 ====================

# ==================== Task 18 (P2-15): 外部技能（Dify 等编排引擎） ====================
# 注意：必须注册在 /{skill_id} 动态路由之前，否则 /external/execute 会被 /{skill_id}/execute 吞掉（422）
class ExternalSkillExecuteRequest(BaseModel):
    skill_name: str = "dify-external"
    provider: str = "dify"
    base_url: str = ""
    api_key: str = ""
    endpoint_type: str = "chat-messages"  # chat-messages | workflow-run
    input_text: str = ""
    input_params: dict | None = None
    mock: bool = False


@router.post("/external/execute", response_model=ApiResponse)
async def execute_external_skill(
    data: ExternalSkillExecuteRequest,
    current_user: dict = Depends(PermissionChecker(["chat:use"])),
    db: AsyncSession = Depends(get_db),
):
    """触发外部技能（Dify App / Workflow），出站调用全量审计

    - 鉴权：统一网关 JWT（本系统侧）
    - 审计：AuditLog action=skill.external_call，记录提供方/端点/输入摘要
    - mock=True 或 base_url 含 "mock" 时走 mock 模式（无真实 Dify 也可演示/测试）
    """
    from app.models.analytics import AuditLog
    from app.rag.external_adapter import ExternalSkillError, external_skill_adapter

    config = {
        "provider": data.provider,
        "base_url": data.base_url,
        "api_key": data.api_key,
        "endpoint_type": data.endpoint_type,
        "user": current_user.get("user_id", "system"),
        "mock": data.mock,
    }
    try:
        result = await external_skill_adapter.execute(config, data.input_text, data.input_params)
    except ExternalSkillError as e:
        db.add(
            AuditLog(
                user_id=uuid.UUID(current_user["user_id"]),
                tenant_id=uuid.UUID(current_user["tenant_id"]) if current_user.get("tenant_id") else None,
                action="skill.external_call",
                resource_type="external_skill",
                detail={"provider": data.provider, "endpoint": data.endpoint_type, "ok": False, "error": str(e)},
            )
        )
        await db.commit()
        raise HTTPException(status_code=502, detail=f"外部技能调用失败: {e}") from e

    db.add(
        AuditLog(
            user_id=uuid.UUID(current_user["user_id"]),
            tenant_id=uuid.UUID(current_user["tenant_id"]) if current_user.get("tenant_id") else None,
            action="skill.external_call",
            resource_type="external_skill",
            detail={
                "provider": data.provider,
                "endpoint": data.endpoint_type,
                "skill_name": data.skill_name,
                "ok": True,
                "duration_ms": result.get("duration_ms"),
                "mock": result.get("mock", False),
            },
        )
    )
    await db.commit()
    return ApiResponse(data=result)


@router.post("/{skill_id}/execute", response_model=ApiResponse)
async def execute_skill(
    skill_id: uuid.UUID,
    data: SkillExecuteRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """直接执行技能（非对话路径，返回完整结果）

    对话内的 /skill_name 命令由 chat.py 处理，走流式返回。
    此接口用于 API 直接调用，返回完整结果。
    """
    skill = await db.get(Skill, skill_id)
    if not skill or skill.status != "published":
        raise HTTPException(status_code=404, detail="技能不存在")
    # 权限校验：owner/admin 或成员 execute/modify 优先；
    # 其次维持原可见性规则（marketplace/shared 对普通用户可见可执行）
    user_id = uuid.UUID(current_user["user_id"])
    role = current_user.get("role")
    if skill.owner_id != user_id and role not in ("super_admin", "admin"):
        member_role = await _skill_member_role(skill_id, current_user, db)
        if member_role not in ("execute", "modify"):
            if skill.visibility not in ("marketplace", "shared"):
                raise HTTPException(status_code=403, detail="您没有权限使用该技能")

    from app.rag.skill_engine import skill_engine
    try:
        result = await skill_engine.execute(
            skill=skill,
            input_text=data.input_text,
            input_params=data.input_params,
            user_context=current_user,
            session_id=None,
            message_id=None,
            stream=False,
        )
        return ApiResponse(message="技能执行完成", data=result)
    except Exception as e:
        logger.error(f"技能执行失败: {skill.skill_name}, error: {e}")
        raise HTTPException(status_code=500, detail=f"技能执行失败: {e}")


@router.get("/{skill_id}/executions", response_model=list[SkillExecutionResponse])
async def list_skill_executions(
    skill_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """特定技能的执行历史（仅 owner）"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    user_id = uuid.UUID(current_user["user_id"])
    if skill.owner_id != user_id and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权查看他人技能执行历史")

    query = select(SkillExecution).where(
        SkillExecution.skill_id == skill_id
    ).order_by(SkillExecution.created_at.desc()).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


# ==================== 技能评分 ====================

@router.post("/{skill_id}/rate", response_model=SkillRatingResponse)
async def rate_skill(
    skill_id: uuid.UUID,
    data: SkillRatingRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用户对技能评分（1-5星）+ 评论

    Upsert 逻辑：同一用户对同一技能仅一条评分记录。
    - 若已评过分：更新 score 和 comment
    - 否则：创建新评分记录

    评分后重新计算 Skill.rating_avg 和 Skill.rating_count 并返回。
    """
    skill = await db.get(Skill, skill_id)
    if not skill or skill.status not in ("published", "draft"):
        raise HTTPException(status_code=404, detail="技能不存在")

    user_id = uuid.UUID(current_user["user_id"])

    # 查询用户是否已对该技能评分（upsert）
    existing_q = select(SkillRating).where(
        SkillRating.skill_id == skill_id,
        SkillRating.user_id == user_id,
    )
    result = await db.execute(existing_q)
    rating = result.scalar_one_or_none()

    if rating:
        # 已存在评分：更新
        rating.score = data.score
        rating.comment = data.comment
    else:
        # 新建评分
        rating = SkillRating(
            skill_id=skill_id,
            user_id=user_id,
            score=data.score,
            comment=data.comment,
        )
        db.add(rating)

    # flush 以确保新记录写入会话，便于后续聚合查询
    await db.flush()

    # 重新计算该技能的平均分和评分数
    stats_q = select(
        func.avg(SkillRating.score).label("avg"),
        func.count(SkillRating.id).label("cnt"),
    ).where(SkillRating.skill_id == skill_id)
    stats_result = await db.execute(stats_q)
    stats = stats_result.one()

    skill.rating_avg = round(float(stats.avg or 0), 2)
    skill.rating_count = int(stats.cnt or 0)

    await db.commit()
    await db.refresh(skill)

    return SkillRatingResponse(
        rating_avg=skill.rating_avg,
        rating_count=skill.rating_count,
    )


@router.get("/{skill_id}/rating", response_model=SkillUserRatingResponse)
async def get_skill_rating(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回当前用户对该技能的评分（如果有）+ 该技能的总体评分"""
    skill = await db.get(Skill, skill_id)
    if not skill or skill.status not in ("published", "draft"):
        raise HTTPException(status_code=404, detail="技能不存在")

    user_id = uuid.UUID(current_user["user_id"])

    q = select(SkillRating).where(
        SkillRating.skill_id == skill_id,
        SkillRating.user_id == user_id,
    )
    result = await db.execute(q)
    rating = result.scalar_one_or_none()

    return SkillUserRatingResponse(
        score=rating.score if rating else None,
        comment=rating.comment if rating else None,
        rating_avg=skill.rating_avg,
        rating_count=skill.rating_count,
    )


# ==================== 技能版本历史 ====================

@router.get("/{skill_id}/versions", response_model=ApiResponse)
async def list_skill_versions(
    skill_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取技能版本历史列表"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    user_id = uuid.UUID(current_user["user_id"])
    role = current_user.get("role")
    if skill.owner_id != user_id and role not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权查看他人技能版本历史")

    result = await db.execute(
        select(SkillVersion)
        .where(SkillVersion.skill_id == skill_id)
        .order_by(SkillVersion.version.desc())
    )
    versions = result.scalars().all()

    # 关联 User 表获取用户名
    user_ids = [v.changed_by for v in versions if v.changed_by]
    user_map = {}
    if user_ids:
        users_result = await db.execute(select(User).where(User.id.in_(user_ids)))
        user_map = {u.id: u for u in users_result.scalars().all()}

    items = []
    for v in versions:
        item = SkillVersionResponse.model_validate(v).model_dump(mode="json")
        if v.changed_by and v.changed_by in user_map:
            item["changed_by_name"] = user_map[v.changed_by].display_name or user_map[v.changed_by].username
        items.append(item)

    return ApiResponse(data={"items": items, "total": len(items), "current_version": skill.version})


@router.post("/{skill_id}/versions/rollback", response_model=SkillResponse)
async def rollback_skill_version(
    skill_id: uuid.UUID,
    data: SkillVersionRollbackRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """回滚技能到指定版本"""
    skill = await db.get(Skill, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="技能不存在")
    user_id = uuid.UUID(current_user["user_id"])
    role = current_user.get("role")
    if skill.owner_id != user_id and role not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权回滚他人技能")

    target = await db.get(SkillVersion, data.target_version_id)
    if not target or str(target.skill_id) != str(skill_id):
        raise HTTPException(status_code=404, detail="目标版本不存在")

    # 回滚前创建当前版本快照
    new_version = (skill.version or 0) + 1
    current_snapshot = SkillVersion(
        skill_id=skill.id,
        version=new_version,
        display_name=skill.display_name,
        description=skill.description,
        prompt_template=skill.prompt_template,
        prompt_config=skill.prompt_config,
        parameter_schema=skill.parameter_schema,
        llm_config=skill.llm_config,
        output_format=skill.output_format,
        changed_by=user_id,
        change_reason=f"回滚前快照（回滚到版本 {target.version}）",
    )
    db.add(current_snapshot)

    # 回滚到目标版本
    skill.display_name = target.display_name
    skill.description = target.description
    skill.prompt_template = target.prompt_template
    skill.prompt_config = target.prompt_config
    skill.parameter_schema = target.parameter_schema
    skill.llm_config = target.llm_config
    skill.output_format = target.output_format
    skill.version = new_version

    await db.commit()
    await db.refresh(skill)
    return skill
