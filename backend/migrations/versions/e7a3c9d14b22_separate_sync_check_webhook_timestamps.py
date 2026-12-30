"""separate_sync_check_webhook_timestamps

Revision ID: e7a3c9d14b22
Revises: d4f1b2c89e10
Create Date: 2026-12-30 13:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e7a3c9d14b22"
down_revision: Union[str, None] = "d4f1b2c89e10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sheet_sync_sources",
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "sheet_sync_sources",
        sa.Column("last_webhook_at", sa.DateTime(timezone=True), nullable=True),
    )

    # Preserve latest check timestamp in last_checked_at and align last_synced_at
    # with the latest actually published snapshot timestamp so no-op checks do not
    # disguise when spreadsheet data actually changed.
    op.execute(
        sa.text(
            "UPDATE sheet_sync_sources "
            "SET last_checked_at = COALESCE(last_reconciled_at, last_synced_at)"
        )
    )
    op.execute(
        sa.text(
            "UPDATE sheet_sync_sources "
            "SET last_synced_at = COALESCE("
            "  (SELECT s.captured_at FROM sheet_snapshots s "
            "   WHERE s.id = sheet_sync_sources.current_published_snapshot_id), "
            "  last_synced_at"
            ")"
        )
    )


def downgrade() -> None:
    op.drop_column("sheet_sync_sources", "last_webhook_at")
    op.drop_column("sheet_sync_sources", "last_checked_at")
