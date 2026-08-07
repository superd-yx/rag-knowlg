"""
运维管控平台（Ops Console）数据模型

包含：
- DeployHistory: 部署历史记录
- TestRun: 测试运行记录
- TestCase: 测试用例元数据（结构化管理测试用例本身，区别于 TestRun 运行记录）
- OpsConfig: 运维配置（key-value JSON）

注：审计日志复用现有 AuditLog（app.models.analytics），无需在此重复定义。
"""
import uuid
from datetime import datetime
from sqlalchemy import (
    String,
    Text,
    Integer,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    Index,
    func,
    Uuid,
    JSON,
    Boolean,
)
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base


class DeployHistory(Base):
    """部署历史记录"""

    __tablename__ = "ops_deploy_history"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    environment: Mapped[str] = mapped_column(String(20), nullable=False)  # dev|staging|prod
    image_tag: Mapped[str] = mapped_column(String(100), nullable=False)
    triggered_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|success|failed
    log: Mapped[str] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)


class TestRun(Base):
    """测试运行记录

    status 取值：pending|running|success|failed|skipped
    - skipped：test_cases 模式下无可执行脚本（所有用例 auto=false 或 script_path 为空）
    """

    __tablename__ = "ops_test_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    scope: Mapped[str] = mapped_column(String(20), nullable=False)  # backend|frontend|all|test_cases
    triggered_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|success|failed|skipped
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    report_json: Mapped[dict] = mapped_column(JSON, default=dict)  # 完整 JUnit 解析结果
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)


class TestCase(Base):
    """测试用例元数据

    用于结构化管理测试用例本身（区别于 TestRun 运行结果记录）：
    - type: 用例类型（functional/integration/performance/security/smoke）
    - module: 所属业务模块（chat/knowledge/approval/rag/audit/ops/auth/...）
    - priority: 优先级 P0/P1/P2/P3
    - script_path: 实际测试脚本路径（如 backend/tests/integration/test_xxx.py::test_func）
    - steps: 测试步骤（JSON 数组）
    - expected_result: 期望结果描述
    - tags: 自定义标签（JSON 数组，用于灵活分类与筛选）
    - status: active（启用）/ disabled（禁用）
    - auto: 是否为自动化用例（true=有 script_path 可执行；false=仅描述性用例）
    """
    __tablename__ = "ops_test_cases"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False, default="functional")  # functional|integration|performance|security|smoke
    module: Mapped[str] = mapped_column(String(50), nullable=False, default="general")  # chat|knowledge|approval|rag|audit|ops|auth|general
    priority: Mapped[str] = mapped_column(String(5), nullable=False, default="P1")  # P0|P1|P2|P3
    preconditions: Mapped[str] = mapped_column(Text, nullable=True)
    steps: Mapped[list] = mapped_column(JSON, default=list)  # ["步骤1", "步骤2", ...]
    expected_result: Mapped[str] = mapped_column(Text, nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)  # ["冒烟", "回归", ...]
    script_path: Mapped[str] = mapped_column(String(500), nullable=True)  # 实际测试脚本路径
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="active")  # active|disabled
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("name", "module", name="uq_test_cases_name_module"),
    )


class OpsConfig(Base):
    """运维配置（key-value JSON）"""

    __tablename__ = "ops_config"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    category: Mapped[str] = mapped_column(String(50), nullable=False)  # monitoring|pipeline|tests
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("category", "key", name="uq_ops_config_category_key"),
    )


class Incident(Base):
    """事件管理：故障记录、处理流程、复盘

    severity: critical(严重) | major(重要) | minor(一般) | warning(警告)
    status: open(待处理) | investigating(调查中) | resolved(已解决) | closed(已关闭)
    """

    __tablename__ = "ops_incidents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=True)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="minor")  # critical|major|minor|warning
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")  # open|investigating|resolved|closed
    source: Mapped[str] = mapped_column(String(50), nullable=True)  # 事件来源：alert|manual|pipeline
    affected_services: Mapped[list] = mapped_column(JSON, default=list)  # 受影响服务列表
    timeline: Mapped[list] = mapped_column(JSON, default=list)  # 处理时间线 [{time, action, operator}]
    root_cause: Mapped[str] = mapped_column(Text, nullable=True)  # 根因分析
    resolution: Mapped[str] = mapped_column(Text, nullable=True)  # 解决方案
    postmortem: Mapped[str] = mapped_column(Text, nullable=True)  # 复盘总结
    reported_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    assigned_to: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    resolved_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class MonitorPanel(Base):
    """自定义监控面板配置"""

    __tablename__ = "ops_monitor_panels"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    layout: Mapped[dict] = mapped_column(JSON, default=dict)  # 面板布局配置
    widgets: Mapped[list] = mapped_column(JSON, default=list)  # 面板组件列表
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class BackupRecord(Base):
    """数据库备份记录（手动/定时）

    scope: 备份范围，"full" 表示全库，或 ["table1", "table2"] 指定表列表
    status: pending|running|success|failed
    backup_type: sql(plain SQL，psql 恢复) | custom(pg_dump -F c 压缩快照，pg_restore 恢复)
    storage: 本次备份包含的存储，如 ["postgres"] 或 ["postgres", "minio"]
    """

    __tablename__ = "ops_backup_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_type: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")  # manual|scheduled
    scope: Mapped[list] = mapped_column(JSON, default=list)  # "full" 或表名列表
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending|running|success|failed
    progress: Mapped[int] = mapped_column(Integer, default=0)  # 0-100
    message: Mapped[str] = mapped_column(Text, nullable=True)  # 失败原因/备注
    backup_type: Mapped[str] = mapped_column(String(20), nullable=False, default="sql")  # sql|custom
    storage: Mapped[list] = mapped_column(JSON, default=list)  # ["postgres"] | ["postgres","minio"]
    file_name: Mapped[str] = mapped_column(String(200), nullable=True)  # 备份文件名
    file_size: Mapped[int] = mapped_column(Integer, default=0)  # 字节
    minio_file_name: Mapped[str] = mapped_column(String(200), nullable=True)  # MinIO 备份文件名
    minio_file_size: Mapped[int] = mapped_column(Integer, default=0)
    triggered_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)  # 完成耗时
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        Index("ix_backup_records_status", "status"),
        Index("ix_backup_records_created_at", "created_at"),
    )
