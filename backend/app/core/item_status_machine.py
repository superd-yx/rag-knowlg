"""
知识条目状态机（transitions 声明式状态迁移校验）

背景：
- KnowledgeItem.status 原为自由字符串，8 种状态散落 API/worker 多处直接赋值
- 引入 transitions 声明式状态机：显式定义合法迁移表，非法迁移抛 InvalidTransitionError

设计说明：
- 独立 Machine（绑定内部 _StateModel），不混入 SQLAlchemy ORM（避免 declarative
  Base 与 transitions Model mixin 的 MRO/__init__ 冲突）
- 审批与解析异步并行：上传自动建审批后，item 状态在 pending/parsed/indexed 间
  演进的同时审批通过/驳回也会落状态，因此迁移表按代码实际状态流构造
- SPECIAL_ENTRY_TARGETS={"pending"}：覆盖上传/重新解析可从任意状态进入 pending
  （knowledge.py upload_document 覆盖场景无条件置 pending）
"""
from typing import Dict, Set

from transitions import Machine

# 8 种合法状态
ITEM_STATES = [
    "draft",          # 草稿（手动创建默认）
    "pending",        # 待异步解析
    "pending_review", # 审批中
    "parsed",         # 解析完成
    "indexed",        # 向量化完成
    "approved",       # 审批通过
    "rejected",       # 审批驳回
    "failed",         # 解析/向量化失败
]

# 合法迁移表（from -> set(to)），基于代码实际赋值点 + 状态流构造
ALLOWED_TRANSITIONS: Dict[str, Set[str]] = {
    "draft": {"pending", "pending_review", "failed"},            # 上传 / 提交审批 / 异常
    "pending": {"parsed", "failed", "approved", "rejected"},     # 解析 / 审批
    "parsed": {"indexed", "failed", "approved", "rejected"},     # 向量化 / 审批
    "indexed": {"approved", "rejected", "failed"},               # 审批 / 向量化失败
    "pending_review": {"approved", "rejected", "failed"},        # 审批通过/驳回
    "approved": {"failed"},                                      # 二次向量化失败（仅异常标记）
    "rejected": {"draft", "pending_review", "failed"},           # 编辑重提 / 重新提交
    "failed": {"parsed", "indexed", "pending"},                  # 重试解析 / 重试向量化 / 覆盖上传
}

# 特殊宽入口：覆盖上传重新解析（upload_document 无条件置 pending）
SPECIAL_ENTRY_TARGETS: Set[str] = {"pending"}


class InvalidTransitionError(Exception):
    """非法状态迁移异常"""

    def __init__(self, current: str, target: str):
        self.current = current
        self.target = target
        super().__init__(f"非法状态迁移: {current} -> {target}")


class _StateModel:
    """transitions 绑定模型（纯内存，无 ORM）"""

    state: str = "draft"


# 构造 transitions 迁移声明：为每个源状态生成 to_{target} trigger
_TRANSITION_LIST = []
for _src, _targets in ALLOWED_TRANSITIONS.items():
    for _tgt in _targets:
        if _tgt not in SPECIAL_ENTRY_TARGETS:
            _TRANSITION_LIST.append({"trigger": f"to_{_tgt}", "source": _src, "dest": _tgt})
# 宽入口 pending：任意状态 -> pending
for _src in ITEM_STATES:
    _TRANSITION_LIST.append({"trigger": "to_pending", "source": _src, "dest": "pending"})

_model = _StateModel()
_machine = Machine(
    model=_model,
    states=ITEM_STATES,
    transitions=_TRANSITION_LIST,
    initial="draft",
    ignore_invalid_triggers=False,  # 非法 trigger 抛异常，由 can_transition 捕获判定
)


def can_transition(current: str, target: str) -> bool:
    """判断状态迁移是否合法（经 transitions 机器实际校验）"""
    if target not in ITEM_STATES or current not in ITEM_STATES:
        return False
    if target in SPECIAL_ENTRY_TARGETS:
        return True
    trigger = getattr(_model, f"to_{target}", None)
    if trigger is None:
        return False
    _model.state = current
    try:
        trigger()
        return True
    except Exception:
        return False
    finally:
        # 重置回 current，避免对后续校验产生状态副作用
        _model.state = current


def transition_status(current: str, target: str) -> str:
    """校验并返回目标状态；非法迁移抛 InvalidTransitionError"""
    if not can_transition(current, target):
        raise InvalidTransitionError(current, target)
    return target
