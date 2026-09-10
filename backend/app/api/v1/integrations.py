"""
M10 生态对接 API：AD/通讯录同步、OA 审批回调、DLP/加密网关上报（预留）

信创兼容性说明（见 docs/xinchuang/）：
- 仅使用 Python 标准库 + 现有依赖（fastapi/pydantic/sqlalchemy），无新增外部依赖，
  纯 Python 跨架构（鲲鹏/海光）可直接运行；
- 真实对接 AD/OA/加密网关需要现场凭证与协议适配，本模块提供
  "接口 + 校验 + 落库/落审计"的最小可用实现，对接方式见各端点注释。
"""
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.schemas import ApiResponse

router = APIRouter()


def _verify_token(header_val: str | None, expected: str) -> bool:
    """外部同步令牌校验（常量时间比较，防时序攻击；expected 为空视为未配置）"""
    if not expected or not header_val:
        return False
    return hmac.compare_digest(header_val, expected)


# ==================== 1. AD/通讯录成员同步 ====================

class DirectoryEntry(BaseModel):
    """企业通讯录成员条目（与 User 模型匹配：email→用户，department→knowledge_group）"""
    external_id: str | None = None
    name: str | None = None
    email: str = Field(..., description="用户邮箱（按此匹配 users.email）")
    department: str | None = Field(None, description="部门名（映射 knowledge_groups）")


class DirectorySyncRequest(BaseModel):
    entries: list[DirectoryEntry]


@router.post("/directory-sync", response_model=ApiResponse)
async def directory_sync(
    data: DirectorySyncRequest,
    x_sync_token: str | None = Header(None, alias="X-Sync-Token"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """AD/通讯录成员同步（admin 权限 + X-Sync-Token 校验）

    入参：{entries: [{external_id, name, email, department}]}
    行为：email→User、department→KnowledgeGroup 映射，同步后失效用户 KB 访问缓存
    （M6 invalidate_user_kb_access）并落审计（action=directory_sync）。

    对接方式（生产）：由 AD/LDAP 连接器或钉钉/企微通讯录回调携带 X-Sync-Token
    调用本端点；网关侧建议再加 IP 白名单与传输加密。
    """
    if not settings.DIRECTORY_SYNC_ENABLED:
        raise HTTPException(status_code=403, detail="通讯录同步功能未启用（DIRECTORY_SYNC_ENABLED=false）")
    if not _verify_token(x_sync_token, settings.SYNC_TOKEN):
        raise HTTPException(status_code=401, detail="同步令牌无效")
    if current_user.get("role") not in ("super_admin", "admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")

    from app.services.integrations import sync_directory_members
    result = await sync_directory_members(
        db, [entry.model_dump() for entry in data.entries]
    )
    return ApiResponse(message="通讯录同步完成", data=result)


# ==================== 2. OA 审批回调 ====================

class OAApprovalCallback(BaseModel):
    """OA/钉钉审批流回调请求体"""
    approval_request_id: str = Field(..., description="内部审批请求 id（ApprovalRequest.id）")
    result: str = Field(..., pattern="^(approved|rejected)$", description="审批结果")
    approver: str | None = Field(None, description="外部审批人（姓名/工号/邮箱）")
    comment: str | None = Field(None, description="审批意见")


@router.post("/oa-approval-callback", response_model=ApiResponse)
async def oa_approval_callback(
    data: OAApprovalCallback,
    x_oa_token: str | None = Header(None, alias="X-OA-Token"),
    db: AsyncSession = Depends(get_db),
):
    """OA 审批回调（X-OA-Token 校验，复用 approval.py 的审批状态更新与令牌/授权生成逻辑）

    行为：按 approval_request_id 找到 ApprovalRequest 并校验状态（pending/
    partially_approved 可处理）；approved → 更新状态 + 令牌/授权生成；
    rejected → 驳回；均写 ApprovalRecord 与审计（action=oa_approval）。

    对接方式（生产）：OA/钉钉审批流完成回调时携带 X-OA-Token 调用本端点，
    网关侧建议再加签名/时间戳防重放。
    """
    if not _verify_token(x_oa_token, settings.OA_CALLBACK_TOKEN):
        raise HTTPException(status_code=401, detail="OA 回调令牌无效")

    from app.services.integrations import apply_oa_approval
    try:
        result = await apply_oa_approval(
            db,
            approval_request_id=data.approval_request_id,
            result=data.result,
            approver=data.approver,
            comment=data.comment,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return ApiResponse(message="OA 审批回调处理完成", data=result)


# ==================== 3. DLP/加密网关对接（预留） ====================

class DLPReport(BaseModel):
    """DLP/加密网关事件上报（预留最小实现）

    字段对齐 DLP 标准事件模型：{user, action, object, severity}，detail 扩展。
    """
    user: str | None = None
    action: str | None = None
    object: str | None = None
    severity: str | None = Field(None, pattern="^(info|warning|critical)$", description="严重级别")
    detail: dict | None = None


@router.post("/dlp-report", response_model=ApiResponse)
async def dlp_report(
    data: DLPReport,
    db: AsyncSession = Depends(get_db),
):
    """DLP/加密网关事件上报（预留：接收 JSON 落审计，action=dlp_report）

    对接方式（生产）：加密网关/终端管控（防泄漏、打印/外发管控）把脱敏后的 DLP
    事件推送到本端点，由网关侧完成鉴权与传输加密；当前最小实现仅落审计，
    后续可扩展为告警/阻断联动。
    """
    from app.services.integrations import record_dlp_report
    result = await record_dlp_report(
        db,
        user=data.user,
        action=data.action,
        object_=data.object,
        severity=data.severity,
        detail=data.detail,
    )
    return ApiResponse(message="DLP 事件已记录", data=result)
