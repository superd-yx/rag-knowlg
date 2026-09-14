"""
知识加工流水线批次状态机（PipelineRun.status）

状态集合（与 app/models/pipeline.py 注释一致）：
    pending（待排队） → running（加工中） → awaiting_review（待人工确认）
    → publishing（发布中） → success（完成）
异常分支：
    running → failed（失败）
    failed → running（续跑恢复，failed 非终态）

设计说明：
- 与 app/core/item_status_machine.py（KnowledgeItem 状态机）风格一致：
  显式迁移表 + can_transition + 领域异常；但本模块只管 PipelineRun，二者互不影响
- 独立可测：不依赖 DB / ORM，worker 与 API 均可直接调用
- 向后兼容：状态集合为旧集合的超集（旧 pending/running/success/failed 语义不变），
  新增 awaiting_review / publishing 由 review_queue 与流水线共同推进
"""

# 合法状态常量
PENDING = "pending"                    # 待排队
RUNNING = "running"                    # 加工中
AWAITING_REVIEW = "awaiting_review"    # 待人工确认
PUBLISHING = "publishing"              # 发布中
SUCCESS = "success"                    # 完成
FAILED = "failed"                      # 失败（非终态）

RUN_STATES: list[str] = [PENDING, RUNNING, AWAITING_REVIEW, PUBLISHING, SUCCESS, FAILED]

# 终态（不可再迁移）
TERMINAL_STATES: set[str] = {SUCCESS}

# 合法迁移表（from -> 允许到达的 to 集合）
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    PENDING: {RUNNING, FAILED},                        # 开始加工 / 入队即异常
    RUNNING: {AWAITING_REVIEW, PUBLISHING, SUCCESS, FAILED},  # 待确认 / 发布 / 完成 / 异常
    AWAITING_REVIEW: {PUBLISHING, FAILED},             # 确认清空后发布 / 异常
    PUBLISHING: {SUCCESS, FAILED},                     # 发布完成 / 发布异常
    SUCCESS: set(),                                    # 终态
    FAILED: {RUNNING},                                 # 续跑恢复
}


class InvalidRunTransitionError(Exception):
    """非法流水线状态迁移异常"""

    def __init__(self, current: str, target: str):
        self.current = current
        self.target = target
        super().__init__(f"非法流水线状态迁移: {current} -> {target}")


def can_transition(current: str, target: str) -> bool:
    """判断 current -> target 是否为合法迁移

    - 相同状态视为合法（幂等，便于重复收尾调用）
    - 未知状态一律不合法
    """
    if current not in RUN_STATES or target not in RUN_STATES:
        return False
    if current == target:
        return True
    return target in ALLOWED_TRANSITIONS.get(current, set())


def transition(status: str, target: str) -> str:
    """校验并返回目标状态；非法迁移抛 InvalidRunTransitionError"""
    if not can_transition(status, target):
        raise InvalidRunTransitionError(status, target)
    return target
