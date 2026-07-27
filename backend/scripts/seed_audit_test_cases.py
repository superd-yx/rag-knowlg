"""审计日志制造业合规增强 - 测试用例种子脚本

将审计模块的测试用例（操作回放 / 合规报表 / 保留策略 / 归档安全）入库到 TestCase 表。
所有用例 module=audit，type 分布 functional/integration/security，auto=False（描述性手工用例）。

运行方式:
    python backend/scripts/seed_audit_test_cases.py            # 默认跳过已存在用例
    python backend/scripts/seed_audit_test_cases.py --overwrite # 覆盖更新已存在用例
"""
import argparse
import os
import sys

# 将 backend 目录加入 sys.path，使 app.* 可导入
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from sqlalchemy import select  # noqa: E402

# 显式导入 User 模型，确保 users 表在 metadata 中注册，
# 否则 TestCase.created_by 的 ForeignKey("users.id") 会触发 NoReferencedTableError
from app.models.user import User  # noqa: E402, F401
from app.models.ops import TestCase  # noqa: E402
from app.workers.db import sync_session_scope  # noqa: E402


# 与 backend/app/api/v1/ops.py 中的常量保持一致
_VALID_CASE_TYPES = {"functional", "integration", "performance", "security", "smoke"}
_VALID_CASE_MODULES = {"chat", "knowledge", "approval", "rag", "audit", "ops", "auth", "general"}
_VALID_CASE_PRIORITY = {"P0", "P1", "P2", "P3"}
_VALID_CASE_STATUS = {"active", "disabled"}

MODULE = "audit"
DEFAULT_PRIORITY = "P1"
SECURITY_PRIORITY = "P0"
DEFAULT_STATUS = "active"
DEFAULT_AUTO = False


# 审计测试用例集合（≥8 条，覆盖 functional / integration / security 三类）
AUDIT_TEST_CASES = [
    # ---------- functional 类（4 条） ----------
    {
        "name": "审计-操作回放-PUT产生diff快照",
        "description": "验证 PUT 请求审计时记录 before_value/after_value",
        "type": "functional",
        "priority": DEFAULT_PRIORITY,
        "preconditions": "已存在至少 1 条 knowledge item，审计中间件已启用",
        "steps": [
            "调用 PUT /api/v1/knowledge/items/{id} 修改 title",
            "查询 audit_logs",
            "校验 before_value/after_value 字段非空",
        ],
        "expected_result": "before_value 含旧 title，after_value 含新 title",
        "tags": ["audit", "replay", "diff"],
    },
    {
        "name": "审计-操作回放-POST不记录diff",
        "description": "验证 POST 创建资源时 diff 字段为 null",
        "type": "functional",
        "priority": DEFAULT_PRIORITY,
        "preconditions": "审计中间件已启用",
        "steps": [
            "调用 POST 创建资源",
            "查询 audit_logs",
            "校验 before_value/after_value 为 null",
        ],
        "expected_result": "diff 字段均为 null",
        "tags": ["audit", "replay"],
    },
    {
        "name": "审计-合规报表-业务实体维度",
        "description": "验证月报 summary 含 by_business_entity 字段",
        "type": "functional",
        "priority": DEFAULT_PRIORITY,
        "preconditions": "audit_logs 含不同业务实体维度数据，已触发月报生成",
        "steps": [
            "触发 monthly 报表生成",
            "查询 audit_reports",
            "校验 summary.by_business_entity 存在且按 count 降序",
        ],
        "expected_result": "by_business_entity 列表存在，最多 10 条，按 count 降序",
        "tags": ["audit", "report", "mfg"],
    },
    {
        "name": "审计-合规报表-手动生成",
        "description": "验证 POST /audit/reports/generate 手动触发报表生成",
        "type": "functional",
        "priority": DEFAULT_PRIORITY,
        "preconditions": "用户具有报表生成权限",
        "steps": [
            "POST /audit/reports/generate period_type=monthly",
            "查询报表列表",
            "下载报表文件校验内容",
        ],
        "expected_result": "报表生成成功，文件可下载，summary 字段含完整维度",
        "tags": ["audit", "report"],
    },
    # ---------- integration 类（2 条） ----------
    {
        "name": "审计-保留策略-用户级hold",
        "description": "验证用户级诉讼保留 hold 跳过清理",
        "type": "integration",
        "priority": DEFAULT_PRIORITY,
        "preconditions": "已配置 AuditRetentionHold，retention_cleanup 任务可用",
        "steps": [
            "创建 AuditRetentionHold hold_type=user",
            "插入过期 audit_logs",
            "触发 retention_cleanup 任务",
            "校验被 hold 用户的日志未被删除",
        ],
        "expected_result": "被 hold 用户的 audit_logs 保留，其他用户日志正常归档",
        "tags": ["audit", "retention", "hold"],
    },
    {
        "name": "审计-保留策略-资源级hold",
        "description": "验证资源级诉讼保留 hold 跳过清理",
        "type": "integration",
        "priority": DEFAULT_PRIORITY,
        "preconditions": "已配置 AuditRetentionHold，retention_cleanup 任务可用",
        "steps": [
            "创建 AuditRetentionHold hold_type=resource",
            "插入过期 audit_logs",
            "触发 retention_cleanup 任务",
            "校验被 hold 资源的日志未被删除",
        ],
        "expected_result": "被 hold 资源的 audit_logs 保留",
        "tags": ["audit", "retention", "hold"],
    },
    # ---------- security 类（3 条） ----------
    {
        "name": "审计-归档文件-SHA256签名",
        "description": "验证归档文件生成 .sha256 签名清单",
        "type": "security",
        "priority": SECURITY_PRIORITY,
        "preconditions": "归档功能已启用，归档目录可写",
        "steps": [
            "触发归档",
            "检查归档目录",
            "校验 {archive_file}.sha256 文件存在",
            "读取签名文件内容",
            "重新计算归档文件 SHA-256 比对",
        ],
        "expected_result": "签名文件存在，内容格式 'sha256:hash  filename'，哈希值匹配",
        "tags": ["audit", "archive", "security", "sha256"],
    },
    {
        "name": "审计-WORM模式-禁止覆盖",
        "description": "验证 WORM 模式下归档文件不可覆盖",
        "type": "security",
        "priority": SECURITY_PRIORITY,
        "preconditions": "AUDIT_ARCHIVE_WORM_ENABLED 配置项可用",
        "steps": [
            "设置 AUDIT_ARCHIVE_WORM_ENABLED=true",
            "预先创建同名归档文件",
            "触发归档",
            "检查文件未被覆盖，日志记录 warning",
        ],
        "expected_result": "文件内容保持不变，日志含 warning 记录",
        "tags": ["audit", "worm", "security"],
    },
    {
        "name": "审计-保留策略-永久保留资源类型",
        "description": "验证 permanent_resource_types 配置的资源类型永不删除",
        "type": "security",
        "priority": SECURITY_PRIORITY,
        "preconditions": "permanent_resource_types 配置项可用，retention_cleanup 任务可用",
        "steps": [
            "配置 permanent_resource_types=['drawing']",
            "插入 drawing 类型过期 audit_logs",
            "触发 retention_cleanup",
            "校验 drawing 类型日志保留",
        ],
        "expected_result": "drawing 类型 audit_logs 保留，其他类型正常归档",
        "tags": ["audit", "retention", "permanent"],
    },
]


def _validate_case(case: dict) -> None:
    """校验单条用例字段取值是否符合 ops.py 常量约束"""
    if case["type"] not in _VALID_CASE_TYPES:
        raise ValueError(f"type 非法: {case['type']}")
    if case["module"] not in _VALID_CASE_MODULES:
        raise ValueError(f"module 非法: {case['module']}")
    if case["priority"] not in _VALID_CASE_PRIORITY:
        raise ValueError(f"priority 非法: {case['priority']}")
    if case["status"] not in _VALID_CASE_STATUS:
        raise ValueError(f"status 非法: {case['status']}")


def seed(overwrite: bool = False) -> None:
    """将 AUDIT_TEST_CASES 入库到 TestCase 表

    - 默认按 name+module 去重，已存在则跳过
    - overwrite=True 时更新已存在用例的字段
    - 输出 新增 / 更新 / 跳过 统计
    """
    new_count = 0
    update_count = 0
    skip_count = 0

    with sync_session_scope() as db:
        for raw in AUDIT_TEST_CASES:
            case = dict(raw)
            case.setdefault("module", MODULE)
            case.setdefault("status", DEFAULT_STATUS)
            case.setdefault("auto", DEFAULT_AUTO)
            case.setdefault("priority", DEFAULT_PRIORITY)
            case.setdefault("preconditions", None)
            case.setdefault("script_path", None)
            _validate_case(case)

            existing = db.execute(
                select(TestCase).where(
                    TestCase.name == case["name"],
                    TestCase.module == case["module"],
                )
            ).scalar_one_or_none()

            if existing is None:
                db.add(TestCase(**case))
                new_count += 1
                print(f"  [新增] {case['name']}")
            elif overwrite:
                existing.description = case["description"]
                existing.type = case["type"]
                existing.priority = case["priority"]
                existing.preconditions = case["preconditions"]
                existing.steps = case["steps"]
                existing.expected_result = case["expected_result"]
                existing.tags = case["tags"]
                existing.status = case["status"]
                existing.auto = case["auto"]
                update_count += 1
                print(f"  [更新] {case['name']}")
            else:
                skip_count += 1
                print(f"  [跳过] {case['name']}")

    print(
        f"\n种子用例入库完成：新增 {new_count} / 更新 {update_count} / 跳过 {skip_count} "
        f"(共 {len(AUDIT_TEST_CASES)} 条)"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="将审计模块测试用例入库到 TestCase 表 (module=audit)"
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="当 name+module 已存在时覆盖更新（默认跳过）",
    )
    args = parser.parse_args()

    print(f"开始入库审计测试用例 (module={MODULE}, overwrite={args.overwrite})...")
    seed(overwrite=args.overwrite)


if __name__ == "__main__":
    main()
