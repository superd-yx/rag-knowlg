"""
知识加工流水线模型（P1-06 / 信息架构重构·链路模板）

PipelineRun 记录一次 run_pipeline_task 的完整状态：
id / run_id / source_id / source_type / pipeline_template / status /
current_step / error / total_steps / result_summary / created_at / finished_at

pipeline_template: 链路模板 key（document / qa_generate / qa_import），创建批次时
按 source_type 回填；旧数据（字段为空）在读取侧按 source_type 推导（见
app.workers.pipeline_tasks.resolve_pipeline_template）。

status: pending -> running -> awaiting_review -> publishing -> success
异常分支: running -> failed（非终态，可通过续跑恢复回 running）
"""
import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PipelineRun(Base):
    """知识加工流水线运行记录"""
    __tablename__ = "pipeline_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # 外部可读的运行标识（业务侧引用，如 task 返回的 run_id）
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    # 流水线处理的源对象（知识条目 ID）
    source_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(50), default="document")
    # 链路模板 key（document / qa_generate / qa_import）；可空：旧批次在读取侧按 source_type 推导
    pipeline_template: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    # pending / running / awaiting_review / publishing / success / failed
    # failed 非终态：POST /governance/pipelines/{run_id}/resume 从失败步骤续跑
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    # 当前执行步骤：parse / clean / extract / generate_qa / validate / build_graph
    current_step: Mapped[str | None] = mapped_column(String(50), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_steps: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    # 加工结果摘要：qa_count / pending_review_count / quality_score / entity_count /
    # relation_count / conflict_count / step_durations
    result_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
