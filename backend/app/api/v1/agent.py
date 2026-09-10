"""
Agent API 接口 - Phase 1 MVP

功能：
- Agent 模板 CRUD
- Agent 执行（流式 SSE）
- Agent 会话查询
- 步骤查询
- 数据源管理（postgres/http_api/mysql/orm）
- docx 报告模板管理
- 生成报告下载
"""
import os
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.logging import logger
from app.core.security import PermissionChecker, get_current_user
from app.models.agent import (
    AgentDataSource,
    AgentDataSourceMember,
    AgentDocxTemplate,
    AgentFavorite,
    AgentMember,
    AgentRating,
    AgentReportArtifact,
    AgentSession,
    AgentStep,
    AgentTaskType,
    AgentTemplate,
)
from app.models.user import User
from app.schemas import (
    AgentDataSourceCreate,
    AgentDataSourceMemberCreate,
    AgentDataSourceMemberResponse,
    AgentDataSourceResponse,
    AgentDataSourceTestConfigRequest,
    AgentDataSourceTestRequest,
    AgentDataSourceTestResponse,
    AgentDataSourceUpdate,
    AgentDocxTemplateResponse,
    AgentExecuteRequest,
    AgentMemberCreate,
    AgentMemberResponse,
    AgentRatingRequest,
    AgentRatingResponse,
    AgentSessionCompareRequest,
    AgentSessionDetailResponse,
    AgentSessionResponse,
    AgentStepResponse,
    AgentTaskTypeCreate,
    AgentTaskTypeResponse,
    AgentTaskTypeUpdate,
    AgentTemplateCreate,
    AgentTemplateResponse,
    AgentTemplateUpdate,
    AgentUserRatingResponse,
    ApiResponse,
    AutoPlanRequest,
    AutoPlanResponse,
)

router = APIRouter()


def _user_agent_permission(
    template: AgentTemplate, current_user: dict, db: AsyncSession
) -> str | None:
    """返回当前用户对 Agent 模板的最高权限角色；无权限返回 None

    角色优先级：owner/admin(全局) > member.role > None
    - owner 或全局 admin/super_admin → "owner"（拥有全部权限）
    - AgentMember.role: read / modify / execute
    """
    if not template:
        return None
    role = current_user.get("role")
    user_id = uuid.UUID(current_user["user_id"])
    # 全局管理员 / 模板创建者：全权限
    if role in ("super_admin", "admin") or template.owner_id == user_id:
        return "owner"
    return None


async def _agent_member_role(template_id, current_user: dict, db: AsyncSession) -> str | None:
    """查询当前用户在 Agent 成员表中的角色（无记录返回 None）"""
    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        return "owner"
    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(AgentMember).where(
            AgentMember.agent_template_id == template_id,
            AgentMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    return member.role if member else None


async def _require_agent_modify(template, current_user: dict, db: AsyncSession) -> None:
    """校验用户对 Agent 有修改权限（owner/admin 或 member.role=modify），否则 403"""
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if _user_agent_permission(template, current_user, db) == "owner":
        return
    member_role = await _agent_member_role(template.id, current_user, db)
    if member_role == "modify":
        return
    raise HTTPException(status_code=403, detail="您没有修改该 Agent 的权限")


async def _require_agent_execute(template, current_user: dict, db: AsyncSession) -> None:
    """校验用户对 Agent 有执行权限（owner/admin 或 member.role in execute/modify），否则 403"""
    if not template:
        raise HTTPException(status_code=404, detail="Agent 模板不存在")
    if _user_agent_permission(template, current_user, db) == "owner":
        return
    member_role = await _agent_member_role(template.id, current_user, db)
    if member_role in ("execute", "modify"):
        return
    raise HTTPException(status_code=403, detail="您没有权限使用该 Agent")


def _get_tenant_filter(tenant_id: uuid.UUID | None):
    """租户过滤：系统模板 + 同租户自定义"""
    if tenant_id is None:
        return None
    return or_(AgentTemplate.tenant_id == tenant_id, AgentTemplate.tenant_id.is_(None))


# 运行中状态的会话状态集合（用于卡片「运行中/空闲」判定）
_RUNNING_STATUSES = {"pending", "running", "planning", "executing"}


async def _enrich_templates(templates: list, current_user: dict, db: AsyncSession) -> list[AgentTemplateResponse]:
    """批量填充 Agent 卡片聚合字段（收藏/运行统计/最近步骤/数据源/任务类型），避免 N+1。"""
    if not templates:
        return []
    user_id = uuid.UUID(current_user["user_id"])
    tids = [t.id for t in templates]

    # 收藏状态
    fav_ids: dict = {}
    if tids:
        fav_r = await db.execute(
            select(AgentFavorite.agent_template_id).where(
                AgentFavorite.user_id == user_id,
                AgentFavorite.agent_template_id.in_(tids),
            )
        )
        fav_ids = {r[0]: True for r in fav_r.all()}

    # 会话运行统计
    run_map: dict = {}   # template_id -> {"run": n, "success": n, "last": <AgentSession>, "status": latest}
    if tids:
        sess_r = await db.execute(
            select(AgentSession)
            .where(AgentSession.agent_template_id.in_(tids))
            .order_by(AgentSession.created_at.desc())
        )
        for s in sess_r.scalars().all():
            info = run_map.get(s.agent_template_id)
            if info is None:
                run_map[s.agent_template_id] = {
                    "run": 1,
                    "success": 1 if s.status == "completed" else 0,
                    "last": s,
                }
            else:
                info["run"] += 1
                if s.status == "completed":
                    info["success"] += 1

    # 最近一次会话的步骤（供执行流程预览）
    step_sess_ids = [info["last"].id for info in run_map.values()]
    steps_map: dict = {}  # session_id -> [step_name,status]
    if step_sess_ids:
        step_r = await db.execute(
            select(AgentStep.agent_session_id, AgentStep.step_name, AgentStep.status)
            .where(AgentStep.agent_session_id.in_(step_sess_ids))
            .order_by(AgentStep.step_index)
        )
        for sid, sname, sstatus in step_r.all():
            steps_map.setdefault(sid, []).append({"step_name": sname, "status": sstatus})

    # 数据源名称
    ds_id_set = {dsid for t in templates for dsid in (t.data_source_ids or [])}
    ds_names: dict = {}
    if ds_id_set:
        ds_r = await db.execute(
            select(AgentDataSource.id, AgentDataSource.display_name).where(
                AgentDataSource.id.in_(list(ds_id_set))
            )
        )
        ds_names = {r[0]: r[1] for r in ds_r.all()}

    # 任务类型标签
    tt_values = {t.task_type for t in templates if t.task_type}
    tt_labels: dict = {}
    if tt_values:
        tt_r = await db.execute(
            select(AgentTaskType.value, AgentTaskType.label).where(
                AgentTaskType.value.in_(list(tt_values)), AgentTaskType.status == "active"
            )
        )
        tt_labels = {r[0]: r[1] for r in tt_r.all()}

    out: list[AgentTemplateResponse] = []
    for t in templates:
        model = AgentTemplateResponse.model_validate(t)
        model.is_paused = bool(t.is_paused)
        model.is_favorited = bool(fav_ids.get(t.id, False))
        model.task_type_label = tt_labels.get(t.task_type) or t.task_type
        model.data_source_names = [ds_names.get(dsid, "") for dsid in (t.data_source_ids or []) if dsid in ds_names]
        info = run_map.get(t.id)
        if info:
            model.run_count = info["run"]
            model.success_count = info["success"]
            model.success_rate = round(info["success"] / info["run"] * 100, 2) if info["run"] else 0.0
            last = info["last"]
            model.last_run_at = last.created_at
            model.latest_status = "running" if last.status in _RUNNING_STATUSES else "idle"
            model.recent_steps = steps_map.get(last.id, [])
        out.append(model)
    return out


async def _knowledge_item_visible_to_user(item, current_user: dict, db: AsyncSession) -> bool:
    """检查知识条目对当前用户是否可见（租户隔离）

    - super_admin：全局可见
    - 其他用户：仅可见本租户条目
    """
    if current_user.get("role") == "super_admin":
        return True
    from app.models.knowledge import KnowledgeBase
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None:
        result = await db.execute(
            select(KnowledgeBase.tenant_id).where(KnowledgeBase.id == item.kb_id)
        )
        row = result.first()
        return row is not None and row[0] is None
    result = await db.execute(
        select(KnowledgeBase.tenant_id).where(
            KnowledgeBase.id == item.kb_id,
            KnowledgeBase.tenant_id == uuid.UUID(user_tenant),
        )
    )
    return result.first() is not None


async def _collect_agent_context(
    knowledge_item_ids: list[str],
    attachment_ids: list[str],
    current_user: dict,
    db: AsyncSession,
) -> tuple[list[str] | None, list[str] | None]:
    """从数据库收集知识条目文本和附件文本，作为 Agent 执行的额外上下文"""
    knowledge_texts: list[str] = []
    attachment_texts: list[str] = []

    # 收集附件文本
    if attachment_ids:
        from app.models.chat import ChatAttachment
        try:
            att_result = await db.execute(
                select(ChatAttachment).where(
                    ChatAttachment.id.in_([uuid.UUID(aid) for aid in attachment_ids]),
                    ChatAttachment.user_id == uuid.UUID(current_user["user_id"]),
                )
            )
            for att in att_result.scalars().all():
                attachment_texts.append(att.parsed_text)
        except (ValueError, Exception) as e:
            logger.warning(f"Agent 路径 attachment_ids 解析失败: {e}")

    # 收集知识条目文本
    if knowledge_item_ids:
        from app.models.knowledge import KnowledgeItem
        try:
            ki_result = await db.execute(
                select(KnowledgeItem).where(
                    KnowledgeItem.id.in_([uuid.UUID(kid) for kid in knowledge_item_ids]),
                )
            )
            for item in ki_result.scalars().all():
                if await _knowledge_item_visible_to_user(item, current_user, db):
                    knowledge_texts.append(item.content or '')
        except (ValueError, Exception) as e:
            logger.warning(f"Agent 路径 knowledge_item_ids 解析失败: {e}")

    return (knowledge_texts or None), (attachment_texts or None)


# ==================== Agent 自动编排 ====================

# 任务类型 -> 中文描述映射（用于自动生成 system_prompt）
_TASK_TYPE_DESCRIPTIONS = {
    "multi_doc_summary": "多文档摘要与整合",
    "compare_analysis": "对比分析与差异识别",
    "fault_diagnosis": "设备故障诊断与排查",
    "report_generate": "结构化报告生成",
    "data_report": "数据拉取与 docx 报告生成",
    "single_skill": "技能调用执行",
    "free_qa": "知识库问答",
}


async def _infer_task_type(requirement: str) -> str:
    """根据需求文本推断任务类型（复用 Planner 的规则分类）"""
    try:
        from app.rag.agent_engine import Planner
        return await Planner.classify_task_type(requirement)
    except Exception as e:
        logger.warning(f"auto-plan 任务类型推断失败，回退 free_qa: {e}")
        return "free_qa"


async def _call_llm_for_plan(prompt: str) -> list:
    """调用本地 LLM (Qwen2.5-1.5B via Ollama OpenAI 兼容协议) 拆解需求为步骤列表

    复用项目既有 ChatOpenAI 调用方式（参考 app/rag/qa_generator.py）。
    返回规范化后的步骤列表；调用失败或解析失败时返回空列表（由调用方兜底）。
    """
    from app.rag.llm_output import parse_json_llm_output
    from app.rag.llm_router import TASK_AGENT_PLAN, get_llm_for

    try:
        from langchain_core.messages import HumanMessage
    except ImportError:
        logger.warning("auto-plan: langchain 不可用，使用兜底计划")
        return []

    # 温度 0.3：更确定性的输出，便于稳定解析 JSON
    llm = get_llm_for(TASK_AGENT_PLAN)
    if llm is None:
        logger.warning("auto-plan: LLM 客户端不可用，使用兜底计划")
        return []

    try:
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        steps = parse_json_llm_output(response.content)
        if not isinstance(steps, list):
            return []
        # 规范化每个步骤字段，避免 LLM 返回结构不一致
        normalized: list = []
        for s in steps:
            if not isinstance(s, dict):
                continue
            tool_type = str(s.get("tool_type") or "function")
            if tool_type not in ("rag_search", "prompt_skill", "function", "data_source", "docx_render"):
                tool_type = "function"
            normalized.append({
                "step_name": str(s.get("step_name") or "")[:200],
                "tool_type": tool_type,
                "skill_id": s.get("skill_id"),
                "description": str(s.get("description") or ""),
                "depends_on": s.get("depends_on") or [],
            })
        return normalized
    except Exception as e:
        logger.warning(f"auto-plan: LLM 调用或 JSON 解析失败: {e}")
        return []


def _generate_system_prompt(requirement: str, task_type: str) -> str:
    """基于用户需求和任务类型自动生成 Agent 系统提示词"""
    task_desc = _TASK_TYPE_DESCRIPTIONS.get(task_type, "智能问答")
    return (
        f"你是一个 Agent，专注于{task_desc}。"
        f"用户需求：{requirement[:200]}。"
        "请基于可用工具和知识库，按步骤完成用户需求，并在每一步给出明确说明。"
    )


@router.post("/auto-plan", response_model=AutoPlanResponse)
async def auto_plan(
    data: AutoPlanRequest,
    current_user: dict = Depends(get_current_user),
):
    """Agent 自动编排：根据用户需求自动拆解为执行步骤

    调用本地 LLM (Qwen2.5-1.5B) 将需求描述拆解为 JSON 格式的步骤列表。
    若 LLM 不可用或解析失败，返回简单的单步骤兜底计划。
    同时基于需求自动生成 Agent 系统提示词与推荐任务类型。
    """
    # 构造可用技能列表文本
    if data.available_skills:
        skills_lines = []
        for s in data.available_skills:
            if not isinstance(s, dict):
                continue
            sid = s.get("id", "")
            sname = s.get("name", "")
            sdisp = s.get("display_name") or sname
            sdesc = s.get("description", "")
            skills_lines.append(f"- ID: {sid}, 名称: {sname}, 显示名称: {sdisp}, 描述: {sdesc}")
        skills_text = "\n".join(skills_lines) if skills_lines else "（无可用技能）"
    else:
        skills_text = "（无可用技能）"

    # 推断任务类型
    task_type = await _infer_task_type(data.requirement)

    # 构造编排 prompt（注意：使用英文引号避免 f-string 中文双引号问题）
    plan_prompt = (
        "你是一个 Agent 编排专家。请根据用户需求，将其拆解为具体的执行步骤。\n\n"
        f"可用技能列表：\n{skills_text}\n\n"
        f"用户需求：\n{data.requirement}\n\n"
        "若用户需求中指定了要调用的技能（通常用名称/显示名称表述，如技能A、技能B或技能的具体名字），"
        "必须从上面的可用技能列表中匹配，并把该技能的 ID 填入对应步骤的 skill_id 字段。\n"
        "请返回 JSON 数组，每个元素包含：\n"
        "- step_name: 步骤名称\n"
        "- tool_type: 工具类型 (rag_search/prompt_skill/function)\n"
        "- skill_id: 如果是技能调用，从可用技能列表匹配并填入技能ID，否则为null\n"
        "- description: 步骤说明\n"
        "- depends_on: 依赖的前置步骤序号列表（从0开始）\n\n"
        "只返回JSON数组，不要其他文字。"
    )

    # 调用 LLM 拆解步骤
    steps = await _call_llm_for_plan(plan_prompt)

    # 兜底：LLM 不可用或解析失败时返回单步骤计划
    if not steps:
        steps = [{
            "step_name": "执行用户需求",
            "tool_type": "rag_search",
            "skill_id": None,
            "description": f"基于知识库回答用户需求：{data.requirement[:100]}",
            "depends_on": [],
        }]

    # 生成系统提示词
    system_prompt = _generate_system_prompt(data.requirement, task_type)

    return AutoPlanResponse(
        steps=steps,
        system_prompt=system_prompt,
        task_type=task_type,
    )


# ==================== Agent 任务类型注册表（自定义类型） ====================

@router.get("/task-types", response_model=list[AgentTaskTypeResponse])
async def list_task_types(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取全部任务类型（系统预置 + 自定义，status=active；前端下拉拉取）"""
    result = await db.execute(
        select(AgentTaskType)
        .where(AgentTaskType.status == "active")
        .order_by(AgentTaskType.is_system.desc(), AgentTaskType.created_at.asc())
    )
    return result.scalars().all()


@router.post("/task-types", response_model=AgentTaskTypeResponse)
async def create_task_type(
    data: AgentTaskTypeCreate,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """新增自定义任务类型（admin）"""
    value = data.value.strip()
    if not value:
        raise HTTPException(status_code=400, detail="value 不能为空")
    existing = await db.execute(select(AgentTaskType).where(AgentTaskType.value == value))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"任务类型 '{value}' 已存在")
    task_type = AgentTaskType(
        value=value,
        label=data.label.strip() or value,
        description=data.description,
        is_system=False,
        created_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(task_type)
    await db.commit()
    await db.refresh(task_type)
    return task_type


@router.put("/task-types/{task_type_id}", response_model=AgentTaskTypeResponse)
async def update_task_type(
    task_type_id: uuid.UUID,
    data: AgentTaskTypeUpdate,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新自定义任务类型（admin；系统类型不可编辑）"""
    task_type = await db.get(AgentTaskType, task_type_id)
    if not task_type:
        raise HTTPException(status_code=404, detail="任务类型不存在")
    if task_type.is_system:
        raise HTTPException(status_code=403, detail="系统任务类型不可编辑")
    if data.label is not None:
        task_type.label = data.label.strip() or task_type.label
    if data.description is not None:
        task_type.description = data.description
    if data.status is not None:
        task_type.status = data.status
    await db.commit()
    await db.refresh(task_type)
    return task_type


@router.delete("/task-types/{task_type_id}", response_model=ApiResponse)
async def delete_task_type(
    task_type_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除自定义任务类型（admin；系统类型不可删）"""
    task_type = await db.get(AgentTaskType, task_type_id)
    if not task_type:
        raise HTTPException(status_code=404, detail="任务类型不存在")
    if task_type.is_system:
        raise HTTPException(status_code=403, detail="系统任务类型不可删除")
    await db.delete(task_type)
    await db.commit()
    return ApiResponse(message="任务类型已删除")


# ==================== Agent 成员权限管理 ====================

@router.get("/templates/{template_id}/members", response_model=list[AgentMemberResponse])
async def list_agent_members(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取 Agent 成员列表（需有查看权限）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    # 无任何权限的用户不暴露成员信息
    if _user_agent_permission(template, current_user, db) != "owner":
        member_role = await _agent_member_role(template_id, current_user, db)
        if not member_role:
            raise HTTPException(status_code=403, detail="您没有权限查看该 Agent 的成员")
    result = await db.execute(
        select(AgentMember)
        .where(AgentMember.agent_template_id == template_id)
        .order_by(AgentMember.created_at.asc())
    )
    members = result.scalars().all()
    if not members:
        return []
    # 关联 User 表，填充用户名/姓名/工号供前端展示
    user_ids = [m.user_id for m in members]
    users_result = await db.execute(select(User).where(User.id.in_(user_ids)))
    user_map = {u.id: u for u in users_result.scalars().all()}
    return [
        AgentMemberResponse(
            id=m.id,
            agent_template_id=m.agent_template_id,
            user_id=m.user_id,
            role=m.role,
            created_at=m.created_at,
            username=user_map[m.user_id].username if m.user_id in user_map else None,
            display_name=user_map[m.user_id].display_name if m.user_id in user_map else None,
            employee_no=user_map[m.user_id].employee_no if m.user_id in user_map else None,
        )
        for m in members
    ]


@router.post("/templates/{template_id}/members", response_model=AgentMemberResponse)
async def add_agent_member(
    template_id: uuid.UUID,
    data: AgentMemberCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """添加 Agent 成员（owner/admin 可操作）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    await _require_agent_modify(template, current_user, db)

    try:
        user_uuid = uuid.UUID(data.user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="user_id 格式无效")
    if template.owner_id == user_uuid:
        raise HTTPException(status_code=400, detail="创建者已拥有全部权限，无需添加")

    existing = await db.execute(
        select(AgentMember).where(
            AgentMember.agent_template_id == template_id,
            AgentMember.user_id == user_uuid,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="该用户已是成员")

    member = AgentMember(
        agent_template_id=template_id,
        user_id=user_uuid,
        role=data.role,
    )
    db.add(member)
    await db.commit()
    await db.refresh(member)
    return member


@router.put("/templates/{template_id}/members/{user_id}", response_model=AgentMemberResponse)
async def update_agent_member_role(
    template_id: uuid.UUID,
    user_id: uuid.UUID,
    data: AgentMemberCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """修改 Agent 成员角色（owner/admin 可操作）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    await _require_agent_modify(template, current_user, db)
    result = await db.execute(
        select(AgentMember).where(
            AgentMember.agent_template_id == template_id,
            AgentMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    member.role = data.role
    await db.commit()
    await db.refresh(member)
    return member


@router.delete("/templates/{template_id}/members/{user_id}", response_model=ApiResponse)
async def remove_agent_member(
    template_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """移除 Agent 成员（owner/admin 可操作）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    await _require_agent_modify(template, current_user, db)
    result = await db.execute(
        select(AgentMember).where(
            AgentMember.agent_template_id == template_id,
            AgentMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    await db.delete(member)
    await db.commit()
    return ApiResponse(message="成员已移除")


# ==================== Agent 模板 ====================

@router.get("/templates", response_model=list[AgentTemplateResponse])
async def list_templates(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取 Agent 模板列表（系统模板 + 同租户自定义模板）"""
    query = select(AgentTemplate).where(AgentTemplate.status == "published")
    tenant_id = current_user.get("tenant_id")
    tenant_filter = _get_tenant_filter(tenant_id)
    if tenant_filter is not None:
        query = query.where(tenant_filter)
    query = query.order_by(AgentTemplate.is_system.desc(), AgentTemplate.created_at.asc())
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/templates/market", response_model=ApiResponse)
async def list_market_templates(
    task_type: str | None = Query(None, description="任务类型筛选"),
    keyword: str | None = Query(None, description="搜索关键词"),
    order_by: str | None = Query("usage", description="排序字段: usage/rating/created/name"),
    order_dir: str | None = Query("desc", description="排序方向: asc/desc"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取市场中已发布的 Agent 模板（Agent 市场页签）

    筛选条件：status='published' 且 visibility in ['marketplace','shared']
    租户隔离：仅系统模板 + 同租户自定义模板可见（避免跨租户泄漏），与 /templates 保持一致。
    """
    query = select(AgentTemplate).where(
        AgentTemplate.status == "published",
        AgentTemplate.visibility.in_(["marketplace", "shared"]),
    )
    tenant_filter = _get_tenant_filter(current_user.get("tenant_id"))
    if tenant_filter is not None:
        query = query.where(tenant_filter)
    if task_type:
        query = query.where(AgentTemplate.task_type == task_type)
    if keyword:
        query = query.where(
            or_(
                AgentTemplate.display_name.ilike(f"%{keyword}%"),
                AgentTemplate.name.ilike(f"%{keyword}%"),
                AgentTemplate.description.ilike(f"%{keyword}%"),
            )
        )

    # 排序
    order_map = {
        "usage": AgentTemplate.usage_count,
        "rating": AgentTemplate.rating_avg,
        "created": AgentTemplate.created_at,
        "name": AgentTemplate.display_name,
    }
    order_col = order_map.get(order_by, AgentTemplate.usage_count)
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
    enriched = await _enrich_templates(items, current_user, db)
    items_out = [m.model_dump(mode="json") for m in enriched]
    return ApiResponse(data={"items": items_out, "total": total, "page": page, "page_size": page_size})


@router.get("/templates/my", response_model=list[AgentTemplateResponse])
async def list_my_templates(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前用户创建的所有模板（我的 Agent 页签，所有状态）"""
    query = select(AgentTemplate).where(
        AgentTemplate.owner_id == uuid.UUID(current_user["user_id"])
    ).order_by(AgentTemplate.created_at.desc())
    result = await db.execute(query)
    templates = result.scalars().all()
    return await _enrich_templates(templates, current_user, db)


@router.get("/templates/all", response_model=list[AgentTemplateResponse])
async def list_all_templates(
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """获取所有模板（仅 admin，Agent 模板页签）"""
    query = select(AgentTemplate).order_by(AgentTemplate.created_at.desc())
    result = await db.execute(query)
    templates = result.scalars().all()
    return await _enrich_templates(templates, current_user, db)


@router.post("/templates/{template_id}/publish", response_model=AgentTemplateResponse)
async def publish_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """发布模板（上架到市场：status='published' + visibility='marketplace'）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    template.status = "published"
    template.visibility = "marketplace"
    await db.commit()
    await db.refresh(template)
    return template


@router.post("/templates/{template_id}/unpublish", response_model=AgentTemplateResponse)
async def unpublish_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """下架模板（status='archived' + visibility='private'；系统模板不可下架）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if template.is_system:
        raise HTTPException(status_code=403, detail="系统模板不可下架")
    template.status = "archived"
    template.visibility = "private"
    await db.commit()
    await db.refresh(template)
    return template


# ==================== 收藏 ====================

@router.post("/templates/{template_id}/favorite", response_model=ApiResponse)
async def toggle_template_favorite(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """收藏/取消收藏 Agent 模板（切换）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    user_id = uuid.UUID(current_user["user_id"])
    fav_r = await db.execute(
        select(AgentFavorite).where(
            AgentFavorite.agent_template_id == template_id,
            AgentFavorite.user_id == user_id,
        )
    )
    fav = fav_r.scalar_one_or_none()
    if fav:
        await db.delete(fav)
        await db.commit()
        return ApiResponse(message="已取消收藏", data={"favorited": False})
    db.add(AgentFavorite(agent_template_id=template_id, user_id=user_id))
    await db.commit()
    return ApiResponse(message="已收藏", data={"favorited": True})


@router.get("/templates/favorites", response_model=list[AgentTemplateResponse])
async def list_favorite_templates(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前用户收藏的 Agent 模板（我的收藏 Tab）"""
    user_id = uuid.UUID(current_user["user_id"])
    fav_r = await db.execute(
        select(AgentTemplate)
        .join(AgentFavorite, AgentFavorite.agent_template_id == AgentTemplate.id)
        .where(AgentFavorite.user_id == user_id)
        .order_by(AgentFavorite.created_at.desc())
    )
    templates = fav_r.scalars().all()
    return await _enrich_templates(list(templates), current_user, db)


# ==================== 暂停/恢复（运行控制） ====================

@router.post("/templates/{template_id}/pause", response_model=AgentTemplateResponse)
async def pause_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """暂停 Agent：定时调度将跳过该 Agent（不影响市场可见性）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    await _require_agent_modify(template, current_user, db)
    template.is_paused = True
    await db.commit()
    await db.refresh(template)
    return template


@router.post("/templates/{template_id}/resume", response_model=AgentTemplateResponse)
async def resume_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """恢复 Agent 运行"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    await _require_agent_modify(template, current_user, db)
    template.is_paused = False
    await db.commit()
    await db.refresh(template)
    return template


# ==================== Agent 评分 ====================

@router.post("/templates/{template_id}/rate", response_model=AgentRatingResponse)
async def rate_template(
    template_id: uuid.UUID,
    data: AgentRatingRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用户对 Agent 模板评分（1-5星）+ 评论

    Upsert 逻辑：同一用户对同一 Agent 模板仅一条评分记录。
    - 若已评过分：更新 score 和 comment
    - 否则：创建新评分记录

    评分后重新计算 AgentTemplate.rating_avg 和 rating_count 并返回。
    """
    template = await db.get(AgentTemplate, template_id)
    if not template or template.status not in ("published", "draft", "archived"):
        raise HTTPException(status_code=404, detail="Agent 模板不存在")

    user_id = uuid.UUID(current_user["user_id"])

    # upsert：查询用户是否已对该 Agent 评分
    existing_q = select(AgentRating).where(
        AgentRating.agent_template_id == template_id,
        AgentRating.user_id == user_id,
    )
    result = await db.execute(existing_q)
    rating = result.scalar_one_or_none()

    if rating:
        rating.score = data.score
        rating.comment = data.comment
    else:
        rating = AgentRating(
            agent_template_id=template_id,
            user_id=user_id,
            score=data.score,
            comment=data.comment,
        )
        db.add(rating)

    await db.flush()

    # 重新计算平均分和评分数
    stats_q = select(
        func.avg(AgentRating.score).label("avg"),
        func.count(AgentRating.id).label("cnt"),
    ).where(AgentRating.agent_template_id == template_id)
    stats_result = await db.execute(stats_q)
    stats = stats_result.one()

    template.rating_avg = round(float(stats.avg or 0), 2)
    template.rating_count = int(stats.cnt or 0)

    await db.commit()
    await db.refresh(template)

    return AgentRatingResponse(
        rating_avg=template.rating_avg,
        rating_count=template.rating_count,
    )


@router.get("/templates/{template_id}/rating", response_model=AgentUserRatingResponse)
async def get_template_rating(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回当前用户对该 Agent 模板的评分（如果有）+ 该模板的总体评分"""
    template = await db.get(AgentTemplate, template_id)
    if not template or template.status not in ("published", "draft", "archived"):
        raise HTTPException(status_code=404, detail="Agent 模板不存在")

    user_id = uuid.UUID(current_user["user_id"])

    q = select(AgentRating).where(
        AgentRating.agent_template_id == template_id,
        AgentRating.user_id == user_id,
    )
    result = await db.execute(q)
    rating = result.scalar_one_or_none()

    return AgentUserRatingResponse(
        score=rating.score if rating else None,
        comment=rating.comment if rating else None,
        rating_avg=template.rating_avg,
        rating_count=template.rating_count,
    )


@router.get("/templates/{template_id}", response_model=AgentTemplateResponse)
async def get_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取 Agent 模板详情"""
    template = await db.get(AgentTemplate, template_id)
    if not template or template.status != "published":
        raise HTTPException(status_code=404, detail="模板不存在")
    tenant_id = current_user.get("tenant_id")
    if template.tenant_id is not None and template.tenant_id != tenant_id and tenant_id is not None:
        raise HTTPException(status_code=404, detail="模板不存在")
    return template


@router.post("/templates", response_model=AgentTemplateResponse)
async def create_template(
    data: AgentTemplateCreate,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """创建自定义 Agent 模板（仅 admin）"""
    existing = await db.execute(select(AgentTemplate).where(AgentTemplate.name == data.name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"模板 name '{data.name}' 已存在")

    template = AgentTemplate(
        name=data.name,
        display_name=data.display_name,
        description=data.description,
        icon=data.icon,
        allowed_skill_ids=data.allowed_skill_ids,
        allowed_tool_types=data.allowed_tool_types,
        data_source_ids=data.data_source_ids,
        docx_template_ids=data.docx_template_ids,
        enable_rag=data.enable_rag,
        enable_memory=data.enable_memory,
        task_type=data.task_type,
        plan_template=data.plan_template,
        max_steps=data.max_steps,
        max_duration_ms=data.max_duration_ms,
        schedule=data.schedule,
        llm_config=data.llm_config,
        system_prompt=data.system_prompt,
        is_system=False,
        owner_id=uuid.UUID(current_user["user_id"]),
        tenant_id=current_user.get("tenant_id"),
        visibility=data.visibility,
    )
    db.add(template)
    await db.commit()
    await db.refresh(template)
    return template


@router.put("/templates/{template_id}", response_model=AgentTemplateResponse)
async def update_template(
    template_id: uuid.UUID,
    data: AgentTemplateUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新自定义 Agent 模板（系统模板不可编辑；需 owner/admin 或成员 modify 权限）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if template.is_system:
        raise HTTPException(status_code=403, detail="系统模板不可编辑")
    # 成员级修改权限：owner/admin 或 AgentMember.role=modify
    await _require_agent_modify(template, current_user, db)

    update_fields = [
        "display_name", "description", "icon", "allowed_skill_ids",
        "allowed_tool_types", "data_source_ids", "docx_template_ids",
        "enable_rag", "enable_memory",
        "task_type", "plan_template", "max_steps", "max_duration_ms",
        "llm_config", "system_prompt", "visibility", "status", "schedule",
    ]
    for field in update_fields:
        value = getattr(data, field)
        if value is not None:
            setattr(template, field, value)
    await db.commit()
    await db.refresh(template)
    return template


@router.delete("/templates/{template_id}", response_model=ApiResponse)
async def delete_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """删除自定义 Agent 模板（系统模板不可删）"""
    template = await db.get(AgentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if template.is_system:
        raise HTTPException(status_code=403, detail="系统模板不可删除")
    await db.delete(template)
    await db.commit()
    return ApiResponse(message="模板已删除")


# ==================== Agent 执行 ====================

@router.post("/execute/stream")
async def execute_agent_stream(
    data: AgentExecuteRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """流式执行 Agent（SSE）

    前端通过 EventSource 接收：
    - progress 事件：{ step_index, step_name, status, total_steps, message }
    - token 事件：文本内容
    - done 事件：执行完成
    """
    if data.agent_template_id:
        template = await db.get(AgentTemplate, uuid.UUID(data.agent_template_id))
        if not template or template.status != "published":
            raise HTTPException(status_code=404, detail="Agent 模板不存在")
    else:
        # 默认使用 knowledge_agent
        q = select(AgentTemplate).where(
            AgentTemplate.name == "knowledge_agent",
            AgentTemplate.status == "published",
        )
        result = await db.execute(q)
        template = result.scalar_one_or_none()
        if not template:
            raise HTTPException(status_code=404, detail="默认 Agent 模板不存在")

    # 成员级执行权限：owner/admin 或 AgentMember.role in (execute, modify)
    await _require_agent_execute(template, current_user, db)

    # 数据源访问权限：无权限的数据源阻断执行
    await _require_data_source_access(template, current_user, db)

    import json as _json

    from app.rag.agent_engine import AgentProgressEvent, agent_orchestrator

    knowledge_texts, attachment_texts = await _collect_agent_context(
        data.knowledge_item_ids, data.attachment_ids, current_user, db
    )

    async def _stream():
        try:
            async for chunk in agent_orchestrator.execute(
                template=template,
                user_input=data.input_text,
                chat_session_id=data.chat_session_id,
                user_context=current_user,
                knowledge_texts=knowledge_texts,
                attachment_texts=attachment_texts,
            ):
                if isinstance(chunk, AgentProgressEvent):
                    yield f"event: progress\ndata: {_json.dumps({'step_index': chunk.step_index, 'step_name': chunk.step_name, 'status': chunk.status, 'total_steps': chunk.total_steps, 'message': chunk.message}, ensure_ascii=False)}\n\n"
                else:
                    yield f"data: {_json.dumps({'token': str(chunk)}, ensure_ascii=False)}\n\n"
            yield "event: done\ndata: {}\n\n"
        except Exception as e:
            logger.error(f"Agent 流式执行失败: {e}")
            yield f"event: error\ndata: {_json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/execute", response_model=ApiResponse)
async def execute_agent(
    data: AgentExecuteRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """非流式执行 Agent（返回完整结果）"""
    if data.agent_template_id:
        template = await db.get(AgentTemplate, uuid.UUID(data.agent_template_id))
        if not template or template.status != "published":
            raise HTTPException(status_code=404, detail="Agent 模板不存在")
    else:
        q = select(AgentTemplate).where(
            AgentTemplate.name == "knowledge_agent",
            AgentTemplate.status == "published",
        )
        result = await db.execute(q)
        template = result.scalar_one_or_none()
        if not template:
            raise HTTPException(status_code=404, detail="默认 Agent 模板不存在")

    # 成员级执行权限：owner/admin 或 AgentMember.role in (execute, modify)
    await _require_agent_execute(template, current_user, db)

    # 数据源访问权限：无权限的数据源阻断执行
    await _require_data_source_access(template, current_user, db)

    from app.rag.agent_engine import AgentProgressEvent, agent_orchestrator

    knowledge_texts, attachment_texts = await _collect_agent_context(
        data.knowledge_item_ids, data.attachment_ids, current_user, db
    )

    final_output = ""
    try:
        async for chunk in agent_orchestrator.execute(
            template=template,
            user_input=data.input_text,
            chat_session_id=data.chat_session_id,
            user_context=current_user,
            knowledge_texts=knowledge_texts,
            attachment_texts=attachment_texts,
        ):
            if not isinstance(chunk, AgentProgressEvent):
                final_output += str(chunk)
    except Exception as e:
        logger.error(f"Agent 执行失败: {e}")
        raise HTTPException(status_code=500, detail=f"Agent 执行失败: {e}")

    return ApiResponse(message="Agent 执行完成", data={"output": final_output})


# ==================== Agent 会话 ====================

@router.get("/sessions", response_model=list[AgentSessionResponse])
async def list_sessions(
    limit: int = Query(30, ge=1, le=200),
    offset: int = Query(0, ge=0),
    template_id: uuid.UUID | None = Query(None, description="按 Agent 模板 ID 筛选"),
    status: str | None = Query(None, description="按状态筛选: completed|failed|running|pending|planning|executing|cancelled"),
    keyword: str | None = Query(None, description="会话ID/名称/Agent名称关键词"),
    days: int | None = Query(None, description="最近 N 天（按创建时间）"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前用户的 Agent 会话列表（支持关键词、状态、时间范围过滤）"""
    conditions = [AgentSession.user_id == uuid.UUID(current_user["user_id"])]
    if template_id:
        conditions.append(AgentSession.agent_template_id == template_id)
    if status:
        conditions.append(AgentSession.status == status)
    if keyword:
        k = f"%{keyword}%"
        conditions.append(AgentSession.name.ilike(k))
    if days is not None and days > 0:
        cutoff = datetime.utcnow() - timedelta(days=days)
        conditions.append(AgentSession.created_at >= cutoff)
    query = select(AgentSession).where(*conditions).order_by(
        AgentSession.created_at.desc()
    ).limit(limit).offset(offset)
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/sessions/stats", response_model=ApiResponse)
async def get_session_stats(
    days: int | None = Query(None, description="最近 N 天统计，缺省为全部"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """会话记录 Tab 顶部统计：总会话数/今日会话/成功率/平均耗时"""
    user_id = uuid.UUID(current_user["user_id"])
    cond = [AgentSession.user_id == user_id]
    if days is not None and days > 0:
        cutoff = datetime.utcnow() - timedelta(days=days)
        cond.append(AgentSession.created_at >= cutoff)

    total_q = select(func.count()).select_from(AgentSession).where(*cond)
    total = (await db.execute(total_q)).scalar() or 0

    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    today_q = select(func.count()).select_from(AgentSession).where(
        AgentSession.user_id == user_id, AgentSession.created_at >= today_start
    )
    today_count = (await db.execute(today_q)).scalar() or 0

    success_q = select(func.count()).select_from(AgentSession).where(*cond, AgentSession.status == "completed")
    success_count = (await db.execute(success_q)).scalar() or 0
    success_rate = round(success_count / total * 100, 2) if total > 0 else 0.0

    avg_q = select(func.avg(AgentSession.total_duration_ms)).select_from(AgentSession).where(*cond)
    avg_ms = (await db.execute(avg_q)).scalar() or 0

    return ApiResponse(data={
        "total": total,
        "today_count": today_count,
        "success_count": success_count,
        "success_rate": success_rate,
        "avg_duration_ms": int(avg_ms or 0),
    })


@router.get("/sessions/{session_id}", response_model=AgentSessionDetailResponse)
async def get_session(
    session_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取 Agent 会话详情（含步骤列表）"""
    session = await db.get(AgentSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    if session.user_id != uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权查看他人会话")

    # 加载步骤
    steps_q = select(AgentStep).where(
        AgentStep.agent_session_id == session_id
    ).order_by(AgentStep.step_index)
    steps_result = await db.execute(steps_q)
    steps = steps_result.scalars().all()

    # 构造响应
    response = AgentSessionDetailResponse.model_validate(session)
    response.steps = [AgentStepResponse.model_validate(s) for s in steps]
    return response


@router.get("/sessions/{session_id}/steps", response_model=list[AgentStepResponse])
async def list_session_steps(
    session_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取 Agent 会话的步骤列表"""
    session = await db.get(AgentSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    if session.user_id != uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权查看他人会话")

    query = select(AgentStep).where(
        AgentStep.agent_session_id == session_id
    ).order_by(AgentStep.step_index)
    result = await db.execute(query)
    return result.scalars().all()


@router.post("/sessions/{session_id}/cancel", response_model=ApiResponse)
async def cancel_session(
    session_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """取消 Agent 执行"""
    session = await db.get(AgentSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    if session.user_id != uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权操作他人会话")

    session.status = "failed"
    session.error_message = "用户手动取消"
    await db.commit()
    return ApiResponse(message="已取消")


@router.post("/sessions/{session_id}/retry", response_model=ApiResponse)
async def retry_session(
    session_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重试失败的 Agent 会话"""
    session = await db.get(AgentSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    if session.user_id != uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权操作他人会话")
    if session.status != "failed":
        raise HTTPException(status_code=400, detail="仅失败的会话可以重试")

    # 获取原 Agent 模板
    template = await db.get(AgentTemplate, session.agent_template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Agent 模板不存在")

    # 创建新会话
    new_session = AgentSession(
        agent_template_id=session.agent_template_id,
        user_id=session.user_id,
        input_text=session.input_text,
        knowledge_item_ids=session.knowledge_item_ids,
        skill_ids=session.skill_ids,
        name=template.display_name,
        task_type=template.task_type,
        status="running",
        trigger="API",  # API 触发重试
    )
    db.add(new_session)
    await db.commit()
    await db.refresh(new_session)

    # 异步执行
    import asyncio

    from app.rag.agent_engine import execute_agent_session
    asyncio.create_task(execute_agent_session(new_session.id, db))

    return ApiResponse(message="已重新执行", data={"session_id": str(new_session.id)})


# ==================== 统计 ====================

@router.get("/stats", response_model=ApiResponse)
async def get_agent_stats(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回 Agent 统计数据

    - market_count: 市场中已发布模板数
    - my_count: 当前用户创建的模板数
    - template_count: 模板总数
    - exec_count: Agent 会话总数
    - success_count: 成功完成的会话数
    - success_rate: 成功率（百分比，0-100）
    """
    user_id = uuid.UUID(current_user["user_id"])

    # 执行统计按当前生效租户隔离：切租户→选中；非全局角色→其实时归属租户；全局角色未切→全部
    scope_tid = None
    _sw = current_user.get("switched_tenant_id")
    if _sw:
        scope_tid = uuid.UUID(_sw)
    elif current_user.get("role") not in ("super_admin", "admin"):
        from app.models.user import User
        u = await db.get(User, user_id)
        scope_tid = u.tenant_id if u else None

    market_count = (await db.execute(
        select(func.count()).select_from(AgentTemplate).where(
            AgentTemplate.status == "published",
            AgentTemplate.visibility.in_(["marketplace", "shared"]),
        )
    )).scalar() or 0
    my_count = (await db.execute(
        select(func.count()).select_from(AgentTemplate).where(
            AgentTemplate.owner_id == user_id
        )
    )).scalar() or 0
    template_count = (await db.execute(
        select(func.count()).select_from(AgentTemplate)
    )).scalar() or 0
    _exec_q = select(func.count()).select_from(AgentSession)
    _success_q = select(func.count()).select_from(AgentSession).where(AgentSession.status == "completed")
    if scope_tid is not None:
        _exec_q = _exec_q.where(AgentSession.tenant_id == scope_tid)
        _success_q = _success_q.where(AgentSession.tenant_id == scope_tid)
    exec_count = (await db.execute(_exec_q)).scalar() or 0
    success_count = (await db.execute(_success_q)).scalar() or 0

    success_rate = round(success_count / exec_count * 100, 2) if exec_count > 0 else 0.0

    return ApiResponse(data={
        "market_count": market_count,
        "my_count": my_count,
        "template_count": template_count,
        "exec_count": exec_count,
        "success_count": success_count,
        "success_rate": success_rate,
    })


# ==================== 定时调度管理 ====================

@router.get("/schedules", response_model=ApiResponse)
async def list_schedules(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取所有 Agent 的定时调度配置（统一管理面板）

    返回当前用户可见的所有 Agent 模板及其调度配置。
    包含：
    - 模板基本信息（id, name, display_name, icon, task_type, status）
    - 调度配置（schedule JSON）
    - 最近执行时间
    """
    uuid.UUID(current_user["user_id"])
    tenant_id = current_user.get("tenant_id")
    role = current_user.get("role")

    # 租户过滤：super_admin 看全部，普通用户看自己租户的
    conditions = [AgentTemplate.status == "published"]
    if role not in ("super_admin", "admin"):
        if tenant_id:
            conditions.append(
                or_(
                    AgentTemplate.tenant_id == uuid.UUID(tenant_id),
                    AgentTemplate.tenant_id.is_(None),
                )
            )
        else:
            conditions.append(AgentTemplate.tenant_id.is_(None))

    query = select(AgentTemplate).where(*conditions).order_by(AgentTemplate.updated_at.desc())
    result = await db.execute(query)
    templates = result.scalars().all()

    schedules = []
    for t in templates:
        schedule = t.schedule or {}
        # 获取该模板最近一次执行的会话时间
        last_exec_q = await db.execute(
            select(func.max(AgentSession.created_at)).where(
                AgentSession.agent_template_id == t.id,
                AgentSession.status.in_(["completed", "failed"]),
            )
        )
        last_exec = last_exec_q.scalar()

        schedules.append({
            "template_id": str(t.id),
            "name": t.name,
            "display_name": t.display_name,
            "icon": t.icon,
            "task_type": t.task_type,
            "schedule": schedule,
            "schedule_enabled": schedule.get("enabled", False) if schedule else False,
            "last_execution": last_exec.isoformat() if last_exec else None,
            "owner_id": str(t.owner_id) if t.owner_id else None,
            "is_system": t.is_system,
        })

    return ApiResponse(data={"schedules": schedules, "total": len(schedules)})


# ==================== P2-30: Agent 编排模板市场 ====================

@router.get("/templates/orchestration", response_model=ApiResponse)
async def list_orchestration_templates(
    task_type: str | None = Query(None, description="按任务类型筛选"),
    keyword: str | None = Query(None, description="搜索关键词"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Agent 编排模板市场：浏览和复制其他用户的编排模板

    返回 is_template=True 的已发布模板，可按任务类型和关键词筛选。
    前端展示编排步骤预览，支持一键复制创建。
    """
    tenant_id = current_user.get("tenant_id")
    conditions = [
        AgentTemplate.status == "published",
        AgentTemplate.is_template == True,
    ]
    if tenant_id is not None:
        conditions.append(
            or_(
                AgentTemplate.tenant_id == uuid.UUID(tenant_id),
                AgentTemplate.tenant_id.is_(None),
            )
        )
    if task_type:
        conditions.append(AgentTemplate.task_type == task_type)
    if keyword:
        conditions.append(
            or_(
                AgentTemplate.display_name.ilike(f"%{keyword}%"),
                AgentTemplate.description.ilike(f"%{keyword}%"),
            )
        )

    count_q = select(func.count()).select_from(AgentTemplate).where(*conditions)
    total = (await db.execute(count_q)).scalar() or 0

    query = (
        select(AgentTemplate)
        .where(*conditions)
        .order_by(AgentTemplate.usage_count.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    templates = result.scalars().all()

    items = [AgentTemplateResponse.model_validate(t).model_dump(mode="json") for t in templates]
    return ApiResponse(data={"items": items, "total": total, "page": page, "page_size": page_size})


@router.post("/templates/{template_id}/copy", response_model=AgentTemplateResponse)
async def copy_orchestration_template(
    template_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """复制编排模板：基于现有模板创建新的 Agent 模板"""
    source = await db.get(AgentTemplate, template_id)
    if not source or source.status != "published":
        raise HTTPException(status_code=404, detail="模板不存在")
    if not source.is_template:
        raise HTTPException(status_code=400, detail="该模板未标记为编排模板")

    new_template = AgentTemplate(
        name=f"{source.name}_copy_{uuid.uuid4().hex[:6]}",
        display_name=f"{source.display_name} (副本)",
        description=source.description,
        icon=source.icon,
        allowed_skill_ids=source.allowed_skill_ids,
        allowed_tool_types=source.allowed_tool_types,
        data_source_ids=source.data_source_ids,
        docx_template_ids=source.docx_template_ids,
        enable_rag=source.enable_rag,
        enable_memory=source.enable_memory,
        task_type=source.task_type,
        plan_template=source.plan_template,
        max_steps=source.max_steps,
        max_duration_ms=source.max_duration_ms,
        llm_config=source.llm_config,
        system_prompt=source.system_prompt,
        is_system=False,
        owner_id=uuid.UUID(current_user["user_id"]),
        tenant_id=current_user.get("tenant_id"),
        visibility="private",
        status="draft",
        is_template=False,
    )
    db.add(new_template)
    await db.commit()
    await db.refresh(new_template)
    return new_template


# ==================== P2-31: Agent 执行历史对比 ====================

@router.post("/sessions/compare", response_model=ApiResponse)
async def compare_sessions(
    data: "AgentSessionCompareRequest",
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """对比两次 Agent 执行的步骤、耗时和输出差异"""

    session1 = await db.get(AgentSession, data.session_id_1)
    session2 = await db.get(AgentSession, data.session_id_2)
    if not session1 or not session2:
        raise HTTPException(status_code=404, detail="会话不存在")
    user_id = uuid.UUID(current_user["user_id"])
    if (session1.user_id != user_id or session2.user_id != user_id) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权查看他人会话")

    # 获取步骤
    steps1_q = await db.execute(
        select(AgentStep).where(AgentStep.agent_session_id == data.session_id_1).order_by(AgentStep.step_index)
    )
    steps2_q = await db.execute(
        select(AgentStep).where(AgentStep.agent_session_id == data.session_id_2).order_by(AgentStep.step_index)
    )
    steps1 = {s.step_index: s for s in steps1_q.scalars().all()}
    steps2 = {s.step_index: s for s in steps2_q.scalars().all()}

    all_indices = sorted(set(list(steps1.keys()) + list(steps2.keys())))

    steps_diff = []
    for idx in all_indices:
        s1 = steps1.get(idx)
        s2 = steps2.get(idx)
        steps_diff.append({
            "step_index": idx,
            "step_name": (s1.step_name or s2.step_name) if (s1 or s2) else None,
            "tool_type": (s1.tool_type or s2.tool_type) if (s1 or s2) else None,
            "status_1": s1.status if s1 else None,
            "status_2": s2.status if s2 else None,
            "duration_ms_1": s1.duration_ms if s1 else None,
            "duration_ms_2": s2.duration_ms if s2 else None,
            "tokens_1": s1.tokens_used if s1 else 0,
            "tokens_2": s2.tokens_used if s2 else 0,
            "output_1": s1.output_text[:500] if s1 and s1.output_text else None,
            "output_2": s2.output_text[:500] if s2 and s2.output_text else None,
        })

    summary = {
        "total_duration_1": session1.total_duration_ms,
        "total_duration_2": session2.total_duration_ms,
        "total_tokens_1": session1.total_tokens,
        "total_tokens_2": session2.total_tokens,
        "tool_call_count_1": session1.tool_call_count,
        "tool_call_count_2": session2.tool_call_count,
        "status_1": session1.status,
        "status_2": session2.status,
    }

    return ApiResponse(data={
        "session_1": {
            "id": str(session1.id),
            "name": session1.name,
            "status": session1.status,
            "total_duration_ms": session1.total_duration_ms,
            "total_tokens": session1.total_tokens,
            "tool_call_count": session1.tool_call_count,
            "created_at": session1.created_at.isoformat() if session1.created_at else None,
        },
        "session_2": {
            "id": str(session2.id),
            "name": session2.name,
            "status": session2.status,
            "total_duration_ms": session2.total_duration_ms,
            "total_tokens": session2.total_tokens,
            "tool_call_count": session2.tool_call_count,
            "created_at": session2.created_at.isoformat() if session2.created_at else None,
        },
        "steps_diff": steps_diff,
        "summary": summary,
    })


# ==================== Agent 数据源管理 ====================

def _get_ds_tenant_filter(tenant_id: uuid.UUID | None):
    """数据源/模板租户过滤：系统级 + 同租户"""
    if tenant_id is None:
        return None
    return or_(AgentDataSource.tenant_id == tenant_id, AgentDataSource.tenant_id.is_(None))


async def _require_ds_owner_or_admin(ds, current_user: dict) -> None:
    """数据源修改/删除权限：owner 或全局管理员"""
    if not ds:
        raise HTTPException(status_code=404, detail="数据源不存在")
    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        return
    if ds.owner_id and ds.owner_id == uuid.UUID(current_user["user_id"]):
        return
    raise HTTPException(status_code=403, detail="您没有权限操作该数据源")


async def _require_data_source_access(template, current_user: dict, db: AsyncSession) -> None:
    """Agent 执行前的数据源访问权限校验。

    成员制访问策略：
    - 全局管理员（super_admin/admin）或数据源 owner 始终可访问。
    - 数据源一旦配置成员白名单（AgentDataSourceMember），仅白名单成员可访问；
      未配置成员者视为"租户内开放"（与数据源列表可见性一致），仅同租户可访问。
    不满足即 403 阻断执行，避免越权读取数据。
    """
    ds_ids = template.data_source_ids or []
    if not ds_ids:
        return
    role = current_user.get("role")
    user_id = uuid.UUID(current_user["user_id"])
    user_tenant = current_user.get("tenant_id")
    user_tenant_uuid = uuid.UUID(user_tenant) if user_tenant else None
    if role in ("super_admin", "admin"):
        return

    inaccessible: list[str] = []
    for ds_id in ds_ids:
        ds = await db.get(AgentDataSource, ds_id)
        if not ds or ds.status != "active":
            inaccessible.append(str(ds_id))
            continue
        # owner 可访问
        if ds.owner_id == user_id:
            continue
        # 成员白名单存在时，仅成员可访问
        member_res = await db.execute(
            select(AgentDataSourceMember).where(
                AgentDataSourceMember.data_source_id == ds_id,
                AgentDataSourceMember.user_id == user_id,
            )
        )
        if member_res.scalar_one_or_none():
            continue
        has_members = (await db.execute(
            select(func.count()).select_from(AgentDataSourceMember)
            .where(AgentDataSourceMember.data_source_id == ds_id)
        )).scalar_one() > 0
        # 无成员白名单 → 回退同租户可见性；有白名单但非成员 → 无权限
        if not has_members:
            if ds.tenant_id is None or ds.tenant_id == user_tenant_uuid:
                continue
        inaccessible.append(ds.display_name or ds.name or str(ds_id))
    if inaccessible:
        raise HTTPException(
            status_code=403,
            detail="Agent 绑定的数据源无访问权限："
            + "、".join(n for n in inaccessible[:5])
            + ("…" if len(inaccessible) > 5 else ""),
        )


@router.get("/data-sources/{ds_id}/members", response_model=list[AgentDataSourceMemberResponse])
async def list_data_source_members(
    ds_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取数据源成员列表（需能查看该数据源）"""
    ds = await db.get(AgentDataSource, ds_id)
    if not ds:
        raise HTTPException(status_code=404, detail="数据源不存在")
    if not ds.owner_id == uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="您没有权限查看该数据源成员")
    result = await db.execute(
        select(AgentDataSourceMember).where(AgentDataSourceMember.data_source_id == ds_id)
        .order_by(AgentDataSourceMember.created_at.asc())
    )
    members = result.scalars().all()
    if not members:
        return []
    user_ids = [m.user_id for m in members]
    users_result = await db.execute(select(User).where(User.id.in_(user_ids)))
    user_map = {u.id: u for u in users_result.scalars().all()}
    return [
        AgentDataSourceMemberResponse(
            id=m.id,
            data_source_id=m.data_source_id,
            user_id=m.user_id,
            role=m.role,
            created_at=m.created_at,
            username=user_map[m.user_id].username if m.user_id in user_map else None,
            display_name=user_map[m.user_id].display_name if m.user_id in user_map else None,
            employee_no=user_map[m.user_id].employee_no if m.user_id in user_map else None,
        )
        for m in members
    ]


@router.post("/data-sources/{ds_id}/members", response_model=AgentDataSourceMemberResponse)
async def add_data_source_member(
    ds_id: uuid.UUID,
    data: AgentDataSourceMemberCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """添加数据源成员（owner/admin 可操作）"""
    ds = await db.get(AgentDataSource, ds_id)
    if not ds:
        raise HTTPException(status_code=404, detail="数据源不存在")
    await _require_ds_owner_or_admin(ds, current_user)
    try:
        user_uuid = uuid.UUID(data.user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="user_id 格式无效")
    if ds.owner_id == user_uuid:
        raise HTTPException(status_code=400, detail="创建者已拥有全部权限，无需添加")
    existing = await db.execute(
        select(AgentDataSourceMember).where(
            AgentDataSourceMember.data_source_id == ds_id,
            AgentDataSourceMember.user_id == user_uuid,
        )
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="该用户已是数据源成员")
    member = AgentDataSourceMember(data_source_id=ds_id, user_id=user_uuid, role=data.role)
    db.add(member)
    await db.commit()
    await db.refresh(member)
    return member


@router.put("/data-sources/{ds_id}/members/{user_id}", response_model=AgentDataSourceMemberResponse)
async def update_data_source_member_role(
    ds_id: uuid.UUID,
    user_id: uuid.UUID,
    data: AgentDataSourceMemberCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新数据源成员角色（owner/admin 可操作）"""
    ds = await db.get(AgentDataSource, ds_id)
    if not ds:
        raise HTTPException(status_code=404, detail="数据源不存在")
    await _require_ds_owner_or_admin(ds, current_user)
    member = (await db.execute(
        select(AgentDataSourceMember).where(
            AgentDataSourceMember.data_source_id == ds_id,
            AgentDataSourceMember.user_id == user_id,
        )
    )).scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="该用户不是数据源成员")
    member.role = data.role
    await db.commit()
    await db.refresh(member)
    return member


@router.delete("/data-sources/{ds_id}/members/{user_id}", response_model=ApiResponse)
async def remove_data_source_member(
    ds_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """移除数据源成员（owner/admin 可操作）"""
    ds = await db.get(AgentDataSource, ds_id)
    if not ds:
        raise HTTPException(status_code=404, detail="数据源不存在")
    await _require_ds_owner_or_admin(ds, current_user)
    member = (await db.execute(
        select(AgentDataSourceMember).where(
            AgentDataSourceMember.data_source_id == ds_id,
            AgentDataSourceMember.user_id == user_id,
        )
    )).scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=404, detail="该用户不是数据源成员")
    await db.delete(member)
    await db.commit()
    return ApiResponse(message="已移除数据源成员")


@router.get("/data-sources", response_model=list[AgentDataSourceResponse])
async def list_data_sources(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取数据源列表（系统级 + 同租户，status=active）"""
    query = select(AgentDataSource).where(AgentDataSource.status == "active")
    tenant_id = current_user.get("tenant_id")
    tenant_filter = _get_ds_tenant_filter(tenant_id)
    if tenant_filter is not None:
        query = query.where(tenant_filter)
    query = query.order_by(AgentDataSource.created_at.asc())
    result = await db.execute(query)
    return result.scalars().all()


@router.post("/data-sources", response_model=AgentDataSourceResponse)
async def create_data_source(
    data: AgentDataSourceCreate,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """创建数据源（admin）"""
    existing = await db.execute(select(AgentDataSource).where(AgentDataSource.name == data.name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"数据源 name '{data.name}' 已存在")
    ds = AgentDataSource(
        name=data.name,
        display_name=data.display_name,
        description=data.description,
        source_type=data.source_type,
        config=data.config,
        status=data.status,
        owner_id=uuid.UUID(current_user["user_id"]),
        tenant_id=current_user.get("tenant_id"),
    )
    db.add(ds)
    await db.commit()
    await db.refresh(ds)
    return ds


@router.put("/data-sources/{ds_id}", response_model=AgentDataSourceResponse)
async def update_data_source(
    ds_id: uuid.UUID,
    data: AgentDataSourceUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新数据源（owner/admin）"""
    ds = await db.get(AgentDataSource, ds_id)
    await _require_ds_owner_or_admin(ds, current_user)
    if data.display_name is not None:
        ds.display_name = data.display_name
    if data.description is not None:
        ds.description = data.description
    if data.config is not None:
        ds.config = data.config
    if data.status is not None:
        ds.status = data.status
    await db.commit()
    await db.refresh(ds)
    return ds


@router.delete("/data-sources/{ds_id}", response_model=ApiResponse)
async def delete_data_source(
    ds_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除数据源（owner/admin；被 Agent 模板引用时拒绝）"""
    ds = await db.get(AgentDataSource, ds_id)
    await _require_ds_owner_or_admin(ds, current_user)
    # 检查是否被 Agent 模板引用
    templates = (await db.execute(
        select(AgentTemplate).where(
            AgentTemplate.data_source_ids != None,  # noqa: E711
        )
    )).scalars().all()
    for t in templates:
        if str(ds_id) in [str(x) for x in (t.data_source_ids or [])]:
            raise HTTPException(status_code=400, detail=f"数据源正被 Agent「{t.display_name}」引用，无法删除")
    await db.delete(ds)
    await db.commit()
    return ApiResponse(message="数据源已删除")


@router.post("/data-sources/{ds_id}/test", response_model=AgentDataSourceTestResponse)
async def test_data_source(
    ds_id: uuid.UUID,
    data: AgentDataSourceTestRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """试运行数据源：校验 SQL/API 连通性，返回前 N 行"""
    ds = await db.get(AgentDataSource, ds_id)
    if not ds or ds.status != "active":
        raise HTTPException(status_code=404, detail="数据源不存在或已禁用")
    from app.rag.data_source_engine import data_source_engine
    inject = data.inject or {}
    runtime_ctx = {
        "user": inject.get("user") or {},
        "session": inject.get("session") or {},
    }
    result = await data_source_engine.execute(ds, runtime_ctx)
    if "error" in result:
        return AgentDataSourceTestResponse(
            success=False, error=result["error"], elapsed_ms=result.get("elapsed_ms", 0)
        )
    return AgentDataSourceTestResponse(
        success=True,
        columns=result.get("columns", []),
        rows=result.get("rows", []),
        row_count=result.get("row_count", 0),
        elapsed_ms=result.get("elapsed_ms", 0),
    )


@router.post("/data-sources/test-config", response_model=AgentDataSourceTestResponse)
async def test_data_source_config(
    data: AgentDataSourceTestConfigRequest,
    current_user: dict = Depends(get_current_user),
):
    """按配置试运行（不落库）：新增/编辑数据源时，在保存前用当前填写的 config 验证连通性"""
    from app.models.agent import AgentDataSource
    from app.rag.data_source_engine import data_source_engine
    # 仅读取 source_type/config 用于执行，不持久化
    ds = AgentDataSource(
        name="_test_config_",
        display_name="_test_config_",
        source_type=data.source_type,
        config=data.config,
    )
    inject = data.inject or {}
    runtime_ctx = {
        "user": inject.get("user") or {},
        "session": inject.get("session") or {},
    }
    result = await data_source_engine.execute(ds, runtime_ctx)
    if "error" in result:
        return AgentDataSourceTestResponse(
            success=False, error=result["error"], elapsed_ms=result.get("elapsed_ms", 0)
        )
    return AgentDataSourceTestResponse(
        success=True,
        columns=result.get("columns", []),
        rows=result.get("rows", []),
        row_count=result.get("row_count", 0),
        elapsed_ms=result.get("elapsed_ms", 0),
    )

def _get_docx_tpl_tenant_filter(tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return None
    return or_(AgentDocxTemplate.tenant_id == tenant_id, AgentDocxTemplate.tenant_id.is_(None))


async def _require_docx_tpl_owner_or_admin(tpl, current_user: dict) -> None:
    if not tpl:
        raise HTTPException(status_code=404, detail="docx 模板不存在")
    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        return
    if tpl.owner_id and tpl.owner_id == uuid.UUID(current_user["user_id"]):
        return
    raise HTTPException(status_code=403, detail="您没有权限操作该模板")


@router.get("/docx-templates", response_model=list[AgentDocxTemplateResponse])
async def list_docx_templates(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取 docx 报告模板列表（系统级 + 同租户，status=active）"""
    query = select(AgentDocxTemplate).where(AgentDocxTemplate.status == "active")
    tenant_id = current_user.get("tenant_id")
    tenant_filter = _get_docx_tpl_tenant_filter(tenant_id)
    if tenant_filter is not None:
        query = query.where(tenant_filter)
    query = query.order_by(AgentDocxTemplate.created_at.asc())
    result = await db.execute(query)
    return result.scalars().all()


@router.post("/docx-templates", response_model=AgentDocxTemplateResponse)
async def upload_docx_template(
    name: str = Form(..., max_length=100, description="模板唯一标识名"),
    display_name: str = Form(..., max_length=200),
    description: str = Form("", description="模板说明"),
    file: UploadFile = File(...),
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """上传 docx 报告模板（admin；校验为合法 docx 文件）"""
    import io
    filename = (file.filename or "").lower()
    if not filename.endswith(".docx"):
        raise HTTPException(status_code=400, detail="仅支持 .docx 格式模板")
    existing = await db.execute(select(AgentDocxTemplate).where(AgentDocxTemplate.name == name))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"模板 name '{name}' 已存在")

    content = await file.read()
    if len(content) > settings.MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=400, detail="模板文件过大")
    # 校验为合法 docx
    try:
        from docx import Document
        Document(io.BytesIO(content))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"非法 docx 文件: {e}")

    os.makedirs(settings.DOCX_TEMPLATE_DIR, exist_ok=True)
    tpl_uuid = uuid.uuid4()
    file_path = os.path.join(settings.DOCX_TEMPLATE_DIR, f"{tpl_uuid}.docx")
    with open(file_path, "wb") as f:
        f.write(content)

    tpl = AgentDocxTemplate(
        id=tpl_uuid,
        name=name,
        display_name=display_name,
        description=description or None,
        file_path=file_path,
        version="1.0",
        owner_id=uuid.UUID(current_user["user_id"]),
        tenant_id=current_user.get("tenant_id"),
        status="active",
    )
    db.add(tpl)
    await db.commit()
    await db.refresh(tpl)
    return tpl


@router.delete("/docx-templates/{tpl_id}", response_model=ApiResponse)
async def delete_docx_template(
    tpl_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除 docx 模板（owner/admin；被 Agent 模板引用时拒绝）"""
    tpl = await db.get(AgentDocxTemplate, tpl_id)
    await _require_docx_tpl_owner_or_admin(tpl, current_user)
    templates = (await db.execute(
        select(AgentTemplate).where(AgentTemplate.docx_template_ids != None)  # noqa: E711
    )).scalars().all()
    for t in templates:
        if str(tpl_id) in [str(x) for x in (t.docx_template_ids or [])]:
            raise HTTPException(status_code=400, detail=f"模板正被 Agent「{t.display_name}」引用，无法删除")
    file_path = tpl.file_path
    await db.delete(tpl)
    await db.commit()
    if file_path and os.path.isfile(file_path):
        try:
            os.remove(file_path)
        except Exception as e:
            logger.warning(f"删除 docx 模板文件失败: {e}")
    return ApiResponse(message="docx 模板已删除")


@router.post("/docx-templates/{tpl_id}/preview", response_model=ApiResponse)
async def preview_docx_template(
    tpl_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """预览 docx 模板：复用 parse_document_content 解析文本（含表格）"""
    tpl = await db.get(AgentDocxTemplate, tpl_id)
    if not tpl:
        raise HTTPException(status_code=404, detail="docx 模板不存在")
    if not os.path.isfile(tpl.file_path):
        raise HTTPException(status_code=404, detail="模板文件不存在")
    try:
        from app.api.v1.knowledge import parse_document_content
        with open(tpl.file_path, "rb") as f:
            content = f.read()
        text = await parse_document_content(content, "docx", tpl.file_path)
        return ApiResponse(data={"name": tpl.name, "display_name": tpl.display_name, "content": text[:20000]})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"模板预览失败: {e}")


# ==================== 生成报告下载 ====================

@router.get("/sessions/{session_id}/report")
async def download_report(
    session_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载 Agent 生成的 docx 报告"""
    session = await db.get(AgentSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    if session.user_id != uuid.UUID(current_user["user_id"]) and current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="无权查看他人会话")
    if not session.report_artifact_id:
        raise HTTPException(status_code=404, detail="该会话未生成报告")
    artifact = await db.get(AgentReportArtifact, session.report_artifact_id)
    if not artifact or not os.path.isfile(artifact.file_path):
        raise HTTPException(status_code=404, detail="报告文件不存在")
    return FileResponse(
        artifact.file_path,
        filename=artifact.filename,
        media_type=artifact.mime_type or "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


# ==================== Task 19 (P2-18): Agentic 行动闭环 ====================
class AgentActionApplyRequest(BaseModel):
    question: str
    proposed_action: str
    action_type: str = "knowledge_writeback"
    session_id: str | None = None
    message_id: str | None = None
    # v12 A-1：关联的问答级审计记录（P0-04 QARecord.id），支撑全链路追溯
    qa_record_id: str | None = None
    context: dict | None = None


@router.post("/action/apply", response_model=ApiResponse)
async def apply_agent_action(
    data: AgentActionApplyRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Agentic 闭环第一步：申请执行（写入 AgentAction pending + 审计）"""
    from app.models.agent import AgentAction
    from app.models.analytics import AuditLog

    user_id = uuid.UUID(current_user["user_id"])
    tenant_id = uuid.UUID(current_user["tenant_id"]) if current_user.get("tenant_id") else None
    action = AgentAction(
        user_id=user_id,
        tenant_id=tenant_id,
        session_id=uuid.UUID(data.session_id) if data.session_id else None,
        message_id=uuid.UUID(data.message_id) if data.message_id else None,
        qa_record_id=uuid.UUID(data.qa_record_id) if data.qa_record_id else None,
        question=data.question,
        proposed_action=data.proposed_action,
        action_type=data.action_type,
        context=data.context or {},
        status="pending",
    )
    db.add(action)
    db.add(
        AuditLog(
            user_id=user_id, tenant_id=tenant_id,
            action="agent.action.apply", resource_type="agent_action", resource_id=action.id,
            detail={"question": data.question[:200], "action_type": data.action_type},
        )
    )
    await db.commit()
    await db.refresh(action)
    return ApiResponse(data={"action_id": str(action.id), "status": action.status})


@router.post("/action/{action_id}/approve", response_model=ApiResponse)
async def approve_agent_action(
    action_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["knowledge:approve"])),
    db: AsyncSession = Depends(get_db),
):
    """Agentic 闭环第二步：审批通过 → 执行动作 → 回写（状态机 pending→approved→executed）"""
    from app.models.agent import AgentAction
    from app.models.analytics import AuditLog

    action = await db.get(AgentAction, action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="行动记录不存在")
    if action.status != "pending":
        raise HTTPException(status_code=400, detail=f"当前状态不可审批: {action.status}")

    action.status = "approved"
    action.approver_id = uuid.UUID(current_user["user_id"])
    action.approved_at = datetime.utcnow()

    # 执行动作（当前版本：知识回写草案落 context，全链路审计；真实写库/向量在后续接入）
    action.status = "executed"
    action.executed_at = datetime.utcnow()
    action.executed_result = {
        "summary": f"已执行行动：{action.proposed_action[:200]}",
        "writeback": "draft",  # draft=草案落库，后续接知识写入管线
        "action_type": action.action_type,
    }
    db.add(
        AuditLog(
            user_id=action.user_id, tenant_id=action.tenant_id,
            action="agent.action.execute", resource_type="agent_action", resource_id=action.id,
            detail={
                "approver_id": str(action.approver_id),
                "status": "executed",
                "action_type": action.action_type,
            },
        )
    )
    await db.commit()
    await db.refresh(action)
    return ApiResponse(data={
        "action_id": str(action.id),
        "status": action.status,
        "executed_result": action.executed_result,
    })


@router.get("/actions", response_model=ApiResponse)
async def list_agent_actions(
    status_filter: str | None = Query(None, alias="status", pattern="^(pending|approved|executed|rejected|failed)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Agentic 行动记录列表（调用者租户范围）"""
    from app.models.agent import AgentAction

    query = select(AgentAction).order_by(AgentAction.created_at.desc())
    if current_user.get("tenant_id"):
        query = query.where(AgentAction.tenant_id == uuid.UUID(current_user["tenant_id"]))
    if status_filter:
        query = query.where(AgentAction.status == status_filter)
    rows = (await db.execute(query.offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return ApiResponse(data={
        "items": [
            {
                "id": str(r.id),
                "question": r.question,
                "proposed_action": r.proposed_action,
                "action_type": r.action_type,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
                "executed_result": r.executed_result,
                "qa_record_id": str(r.qa_record_id) if r.qa_record_id else None,
            }
            for r in rows
        ],
        "total": len(rows),
    })
