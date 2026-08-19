"""agent 数据源 + docx 报告：AgentDataSource / AgentDocxTemplate / AgentReportArtifact 表

Phase:
- agent_data_sources: Agent 数据源配置（postgres/http_api/mysql/orm）
- agent_docx_templates: Agent docx 报告模板（用户上传，含 docxtpl 占位符）
- agent_report_artifacts: Agent 生成的 docx 报告产物
- agent_templates 加列: data_source_ids / docx_template_ids
- agent_sessions 加列: report_artifact_id

Revision ID: 0037
Revises: 0036
Create Date: 2026-08-19
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0037"
down_revision: Union[str, None] = "0036"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. agent_templates 加列（JSON 数组默认 []）
    op.add_column("agent_templates", sa.Column("data_source_ids", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.add_column("agent_templates", sa.Column("docx_template_ids", postgresql.JSONB(), nullable=False, server_default="[]"))

    # 2. agent_sessions 加列（报告产物外键，可空）
    op.add_column("agent_sessions", sa.Column("report_artifact_id", postgresql.UUID(as_uuid=True), nullable=True))

    # 3. agent_data_sources 表
    op.create_table(
        "agent_data_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.String(100), nullable=False, index=True),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_type", sa.String(20), nullable=False),  # postgres|http_api|mysql|orm
        sa.Column("config", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_unique_constraint("uq_agent_data_sources_name", "agent_data_sources", ["name"])

    # 4. agent_docx_templates 表
    op.create_table(
        "agent_docx_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.String(100), nullable=False, index=True),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("file_path", sa.String(500), nullable=False),
        sa.Column("version", sa.String(20), nullable=False, server_default="1.0"),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_unique_constraint("uq_agent_docx_templates_name", "agent_docx_templates", ["name"])

    # 5. agent_report_artifacts 表
    op.create_table(
        "agent_report_artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("agent_session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=True, index=True),
        sa.Column("file_path", sa.String(500), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("template_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_docx_templates.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("agent_report_artifacts")
    op.drop_table("agent_docx_templates")
    op.drop_table("agent_data_sources")
    op.drop_column("agent_sessions", "report_artifact_id")
    op.drop_column("agent_templates", "docx_template_ids")
    op.drop_column("agent_templates", "data_source_ids")
