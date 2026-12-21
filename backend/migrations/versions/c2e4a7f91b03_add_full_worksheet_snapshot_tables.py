"""add_full_worksheet_snapshot_tables

Revision ID: c2e4a7f91b03
Revises: a8d3c1f2e4b9
Create Date: 2026-12-19 18:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import app.database.base


revision: str = "c2e4a7f91b03"
down_revision: Union[str, None] = "a8d3c1f2e4b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sheet_sync_sources",
        sa.Column("current_published_snapshot_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "sheet_sync_sources",
        sa.Column("snapshot_revision", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_index(
        op.f("ix_sheet_sync_sources_current_published_snapshot_id"),
        "sheet_sync_sources",
        ["current_published_snapshot_id"],
        unique=False,
    )

    op.create_table(
        "sheet_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sync_source_id", sa.Integer(), nullable=False),
        sa.Column("sync_run_id", sa.Integer(), nullable=True),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="published", nullable=False),
        sa.Column("spreadsheet_title", sa.String(length=255), nullable=True),
        sa.Column("worksheet_name", sa.String(length=150), nullable=False),
        sa.Column("used_range", sa.String(length=64), nullable=True),
        sa.Column("row_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("column_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("populated_cell_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("section_a_payload", app.database.base.FlexibleJSON(), nullable=False),
        sa.Column("section_b_meta", app.database.base.FlexibleJSON(), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["sync_run_id"], ["sheet_sync_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["sync_source_id"], ["sheet_sync_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_source_id", "revision_number", name="uq_sheet_snapshot_source_revision"),
    )
    op.create_index(op.f("ix_sheet_snapshots_captured_at"), "sheet_snapshots", ["captured_at"], unique=False)
    op.create_index(op.f("ix_sheet_snapshots_content_hash"), "sheet_snapshots", ["content_hash"], unique=False)
    op.create_index(op.f("ix_sheet_snapshots_revision_number"), "sheet_snapshots", ["revision_number"], unique=False)
    op.create_index(op.f("ix_sheet_snapshots_status"), "sheet_snapshots", ["status"], unique=False)
    op.create_index(op.f("ix_sheet_snapshots_sync_run_id"), "sheet_snapshots", ["sync_run_id"], unique=False)
    op.create_index(op.f("ix_sheet_snapshots_sync_source_id"), "sheet_snapshots", ["sync_source_id"], unique=False)
    op.create_index(
        "ix_sheet_snapshot_source_status", "sheet_snapshots", ["sync_source_id", "status"], unique=False
    )

    op.create_table(
        "sheet_snapshot_cells",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("sync_source_id", sa.Integer(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("col_index", sa.Integer(), nullable=False),
        sa.Column("col_letter", sa.String(length=8), nullable=False),
        sa.Column("coordinate", sa.String(length=24), nullable=False),
        sa.Column("section", sa.String(length=24), server_default="other", nullable=False),
        sa.Column("evaluated_value", sa.Text(), nullable=True),
        sa.Column("display_value", sa.Text(), nullable=True),
        sa.Column("numeric_value", sa.Numeric(precision=16, scale=4), nullable=True),
        sa.Column("formula", sa.Text(), nullable=True),
        sa.Column("value_type", sa.String(length=24), server_default="text", nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["sheet_snapshots.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sync_source_id"], ["sheet_sync_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("snapshot_id", "row_number", "col_index", name="uq_snapshot_cell_coord"),
    )
    op.create_index(op.f("ix_sheet_snapshot_cells_coordinate"), "sheet_snapshot_cells", ["coordinate"], unique=False)
    op.create_index(op.f("ix_sheet_snapshot_cells_row_number"), "sheet_snapshot_cells", ["row_number"], unique=False)
    op.create_index(op.f("ix_sheet_snapshot_cells_section"), "sheet_snapshot_cells", ["section"], unique=False)
    op.create_index(
        op.f("ix_sheet_snapshot_cells_snapshot_id"), "sheet_snapshot_cells", ["snapshot_id"], unique=False
    )
    op.create_index(
        op.f("ix_sheet_snapshot_cells_sync_source_id"), "sheet_snapshot_cells", ["sync_source_id"], unique=False
    )
    op.create_index(
        "ix_snapshot_cell_snapshot_section", "sheet_snapshot_cells", ["snapshot_id", "section"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_snapshot_cell_snapshot_section", table_name="sheet_snapshot_cells")
    op.drop_index(op.f("ix_sheet_snapshot_cells_sync_source_id"), table_name="sheet_snapshot_cells")
    op.drop_index(op.f("ix_sheet_snapshot_cells_snapshot_id"), table_name="sheet_snapshot_cells")
    op.drop_index(op.f("ix_sheet_snapshot_cells_section"), table_name="sheet_snapshot_cells")
    op.drop_index(op.f("ix_sheet_snapshot_cells_row_number"), table_name="sheet_snapshot_cells")
    op.drop_index(op.f("ix_sheet_snapshot_cells_coordinate"), table_name="sheet_snapshot_cells")
    op.drop_table("sheet_snapshot_cells")

    op.drop_index("ix_sheet_snapshot_source_status", table_name="sheet_snapshots")
    op.drop_index(op.f("ix_sheet_snapshots_sync_source_id"), table_name="sheet_snapshots")
    op.drop_index(op.f("ix_sheet_snapshots_sync_run_id"), table_name="sheet_snapshots")
    op.drop_index(op.f("ix_sheet_snapshots_status"), table_name="sheet_snapshots")
    op.drop_index(op.f("ix_sheet_snapshots_revision_number"), table_name="sheet_snapshots")
    op.drop_index(op.f("ix_sheet_snapshots_content_hash"), table_name="sheet_snapshots")
    op.drop_index(op.f("ix_sheet_snapshots_captured_at"), table_name="sheet_snapshots")
    op.drop_table("sheet_snapshots")

    op.drop_index(op.f("ix_sheet_sync_sources_current_published_snapshot_id"), table_name="sheet_sync_sources")
    op.drop_column("sheet_sync_sources", "snapshot_revision")
    op.drop_column("sheet_sync_sources", "current_published_snapshot_id")
