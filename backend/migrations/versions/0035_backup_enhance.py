"""备份管理增强：ops_backup_records 增加备份类型/存储范围/MinIO 备份字段

Revision ID: 0035_backup_enhance
Revises: 0034_backup_record
Create Date: 2026-08-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "0035"
down_revision = "0034"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "ops_backup_records",
        sa.Column("backup_type", sa.String(20), nullable=False, server_default="sql"),
    )
    op.add_column(
        "ops_backup_records",
        sa.Column("storage", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "ops_backup_records",
        sa.Column("minio_file_name", sa.String(200), nullable=True),
    )
    op.add_column(
        "ops_backup_records",
        sa.Column("minio_file_size", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("ops_backup_records", "minio_file_size")
    op.drop_column("ops_backup_records", "minio_file_name")
    op.drop_column("ops_backup_records", "storage")
    op.drop_column("ops_backup_records", "backup_type")
