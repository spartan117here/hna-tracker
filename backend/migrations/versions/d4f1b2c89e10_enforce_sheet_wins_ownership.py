"""enforce_sheet_wins_ownership

Revision ID: d4f1b2c89e10
Revises: c2e4a7f91b03
Create Date: 2026-12-30 12:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4f1b2c89e10"
down_revision: Union[str, None] = "c2e4a7f91b03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Align server default and existing guest_tracker sync sources to Google Sheets single-source-of-truth
    op.alter_column(
        "sheet_sync_sources",
        "conflict_policy",
        existing_type=sa.String(length=40),
        server_default="sheet_wins",
        existing_nullable=False,
    )
    op.execute(
        sa.text("UPDATE sheet_sync_sources SET conflict_policy = 'sheet_wins' WHERE entity_type = 'guest_tracker'")
    )
    op.execute(
        sa.text("UPDATE sheet_row_states SET manually_protected = false WHERE entity_type = 'guest_tracker'")
    )


def downgrade() -> None:
    op.alter_column(
        "sheet_sync_sources",
        "conflict_policy",
        existing_type=sa.String(length=40),
        server_default="preserve_manual",
        existing_nullable=False,
    )
