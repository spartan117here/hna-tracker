"""add_google_sheets_sync_and_soft_delete

Revision ID: a8d3c1f2e4b9
Revises: e195b1355274
Create Date: 2026-12-17 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import app.database.base


revision: str = "a8d3c1f2e4b9"
down_revision: Union[str, None] = "e195b1355274"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "customers",
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "customers",
        sa.Column("sheet_sync_status", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "customers",
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(op.f("ix_customers_is_active"), "customers", ["is_active"], unique=False)

    op.add_column(
        "invitations",
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "invitations",
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(op.f("ix_invitations_is_active"), "invitations", ["is_active"], unique=False)

    op.create_table(
        "sheet_sync_sources",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=True),
        sa.Column("spreadsheet_id", sa.String(length=128), nullable=False),
        sa.Column("worksheet_name", sa.String(length=150), nullable=False),
        sa.Column("entity_type", sa.String(length=40), nullable=False),
        sa.Column("header_row_index", sa.Integer(), nullable=False),
        sa.Column("data_start_row", sa.Integer(), nullable=False),
        sa.Column("column_mapping", app.database.base.FlexibleJSON(), nullable=False),
        sa.Column("sync_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("initial_sync_approved", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("conflict_policy", sa.String(length=40), server_default="preserve_manual", nullable=False),
        sa.Column("deletion_policy", sa.String(length=40), server_default="soft_deactivate", nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sync_status", sa.String(length=32), server_default="pending_initial_sync", nullable=False),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("webhook_event_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("spreadsheet_id", "worksheet_name", name="uq_sync_source_spreadsheet_worksheet"),
    )
    op.create_index(op.f("ix_sheet_sync_sources_entity_type"), "sheet_sync_sources", ["entity_type"], unique=False)
    op.create_index(op.f("ix_sheet_sync_sources_event_id"), "sheet_sync_sources", ["event_id"], unique=False)
    op.create_index(
        op.f("ix_sheet_sync_sources_last_sync_status"), "sheet_sync_sources", ["last_sync_status"], unique=False
    )
    op.create_index(op.f("ix_sheet_sync_sources_spreadsheet_id"), "sheet_sync_sources", ["spreadsheet_id"], unique=False)

    op.create_table(
        "sheet_sync_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sync_source_id", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=True),
        sa.Column("run_type", sa.String(length=40), nullable=False),
        sa.Column("trigger_source", sa.String(length=40), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("rows_scanned", sa.Integer(), nullable=False),
        sa.Column("rows_inserted", sa.Integer(), nullable=False),
        sa.Column("rows_updated", sa.Integer(), nullable=False),
        sa.Column("rows_unchanged", sa.Integer(), nullable=False),
        sa.Column("rows_soft_deactivated", sa.Integer(), nullable=False),
        sa.Column("rows_skipped_conflict", sa.Integer(), nullable=False),
        sa.Column("rows_failed", sa.Integer(), nullable=False),
        sa.Column("preview_payload", app.database.base.FlexibleJSON(), nullable=True),
        sa.Column("summary_payload", app.database.base.FlexibleJSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("triggered_by_user_id", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["sync_source_id"], ["sheet_sync_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["triggered_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_source_id", "idempotency_key", name="uq_sync_run_source_idempotency"),
    )
    op.create_index(op.f("ix_sheet_sync_runs_event_id"), "sheet_sync_runs", ["event_id"], unique=False)
    op.create_index(op.f("ix_sheet_sync_runs_idempotency_key"), "sheet_sync_runs", ["idempotency_key"], unique=False)
    op.create_index(op.f("ix_sheet_sync_runs_run_type"), "sheet_sync_runs", ["run_type"], unique=False)
    op.create_index(op.f("ix_sheet_sync_runs_started_at"), "sheet_sync_runs", ["started_at"], unique=False)
    op.create_index(op.f("ix_sheet_sync_runs_status"), "sheet_sync_runs", ["status"], unique=False)
    op.create_index(op.f("ix_sheet_sync_runs_sync_source_id"), "sheet_sync_runs", ["sync_source_id"], unique=False)
    op.create_index(op.f("ix_sheet_sync_runs_trigger_source"), "sheet_sync_runs", ["trigger_source"], unique=False)

    op.create_table(
        "sheet_sync_row_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sync_run_id", sa.Integer(), nullable=False),
        sa.Column("sync_source_id", sa.Integer(), nullable=False),
        sa.Column("sheet_row_number", sa.Integer(), nullable=False),
        sa.Column("business_key", sa.String(length=150), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("raw_row_payload", app.database.base.FlexibleJSON(), nullable=False),
        sa.Column("retry_status", sa.String(length=32), nullable=False),
        sa.Column("retried_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["sync_run_id"], ["sheet_sync_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sync_source_id"], ["sheet_sync_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sheet_sync_row_logs_action"), "sheet_sync_row_logs", ["action"], unique=False)
    op.create_index(op.f("ix_sheet_sync_row_logs_business_key"), "sheet_sync_row_logs", ["business_key"], unique=False)
    op.create_index(op.f("ix_sheet_sync_row_logs_error_code"), "sheet_sync_row_logs", ["error_code"], unique=False)
    op.create_index(op.f("ix_sheet_sync_row_logs_retry_status"), "sheet_sync_row_logs", ["retry_status"], unique=False)
    op.create_index(op.f("ix_sheet_sync_row_logs_severity"), "sheet_sync_row_logs", ["severity"], unique=False)
    op.create_index(op.f("ix_sheet_sync_row_logs_sync_run_id"), "sheet_sync_row_logs", ["sync_run_id"], unique=False)
    op.create_index(op.f("ix_sheet_sync_row_logs_sync_source_id"), "sheet_sync_row_logs", ["sync_source_id"], unique=False)

    op.create_table(
        "sheet_row_states",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("sync_source_id", sa.Integer(), nullable=False),
        sa.Column("sheet_row_number", sa.Integer(), nullable=False),
        sa.Column("business_key", sa.String(length=150), nullable=False),
        sa.Column("entity_type", sa.String(length=40), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("row_content_hash", sa.String(length=64), nullable=False),
        sa.Column("sync_status", sa.String(length=32), nullable=False),
        sa.Column("manually_protected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_seen_run_id", sa.Integer(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["sync_source_id"], ["sheet_sync_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sync_source_id", "business_key", name="uq_sheet_row_state_source_key"),
    )
    op.create_index(op.f("ix_sheet_row_states_business_key"), "sheet_row_states", ["business_key"], unique=False)
    op.create_index(op.f("ix_sheet_row_states_entity_id"), "sheet_row_states", ["entity_id"], unique=False)
    op.create_index(op.f("ix_sheet_row_states_entity_type"), "sheet_row_states", ["entity_type"], unique=False)
    op.create_index(op.f("ix_sheet_row_states_sync_source_id"), "sheet_row_states", ["sync_source_id"], unique=False)
    op.create_index(op.f("ix_sheet_row_states_sync_status"), "sheet_row_states", ["sync_status"], unique=False)


def downgrade() -> None:
    op.drop_table("sheet_row_states")
    op.drop_table("sheet_sync_row_logs")
    op.drop_table("sheet_sync_runs")
    op.drop_table("sheet_sync_sources")

    op.drop_index(op.f("ix_invitations_is_active"), table_name="invitations")
    op.drop_column("invitations", "last_synced_at")
    op.drop_column("invitations", "is_active")

    op.drop_index(op.f("ix_customers_is_active"), table_name="customers")
    op.drop_column("customers", "last_synced_at")
    op.drop_column("customers", "sheet_sync_status")
    op.drop_column("customers", "is_active")
