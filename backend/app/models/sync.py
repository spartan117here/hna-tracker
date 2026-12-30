from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, FlexibleJSON, TimestampMixin, utc_now

JSONType = FlexibleJSON


class SheetSyncSource(TimestampMixin, Base):
    """Configured Google Spreadsheet worksheet connected for real-time & scheduled sync."""

    __tablename__ = "sheet_sync_sources"
    __table_args__ = (
        UniqueConstraint("spreadsheet_id", "worksheet_name", name="uq_sync_source_spreadsheet_worksheet"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="SET NULL"), nullable=True, index=True)
    spreadsheet_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    worksheet_name: Mapped[str] = mapped_column(String(150), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(40), default="guest_tracker", nullable=False, index=True)
    header_row_index: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    data_start_row: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    column_mapping: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    initial_sync_approved: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    conflict_policy: Mapped[str] = mapped_column(
        String(40), default="sheet_wins", server_default="sheet_wins", nullable=False
    )
    deletion_policy: Mapped[str] = mapped_column(
        String(40), default="soft_deactivate", server_default="soft_deactivate", nullable=False
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_webhook_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_status: Mapped[str] = mapped_column(
        String(32), default="pending_initial_sync", server_default="pending_initial_sync", nullable=False, index=True
    )
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    webhook_event_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    current_published_snapshot_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    snapshot_revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    event = relationship("Event")
    runs: Mapped[list["SheetSyncRun"]] = relationship(
        back_populates="sync_source", cascade="all, delete-orphan", order_by="SheetSyncRun.started_at.desc()"
    )
    row_states: Mapped[list["SheetRowState"]] = relationship(
        back_populates="sync_source", cascade="all, delete-orphan"
    )
    snapshots: Mapped[list["SheetSnapshot"]] = relationship(
        back_populates="sync_source",
        cascade="all, delete-orphan",
        order_by="SheetSnapshot.revision_number.desc()",
    )


class SheetSyncRun(Base):
    """Execution audit log for every initial sync preview/approval, webhook batch, reconciliation, or retry."""

    __tablename__ = "sheet_sync_runs"
    __table_args__ = (
        UniqueConstraint("sync_source_id", "idempotency_key", name="uq_sync_run_source_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_source_id: Mapped[int] = mapped_column(
        ForeignKey("sheet_sync_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="SET NULL"), nullable=True, index=True)
    run_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    trigger_source: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False, index=True)
    rows_scanned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_inserted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_unchanged: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_soft_deactivated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_skipped_conflict: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rows_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    preview_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    summary_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    triggered_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False, index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    sync_source: Mapped["SheetSyncSource"] = relationship(back_populates="runs")
    row_logs: Mapped[list["SheetSyncRowLog"]] = relationship(
        back_populates="sync_run", cascade="all, delete-orphan"
    )


class SheetSyncRowLog(Base):
    """Per-row sync result, validation error, conflict notice, and retry queue item."""

    __tablename__ = "sheet_sync_row_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_run_id: Mapped[int] = mapped_column(
        ForeignKey("sheet_sync_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sync_source_id: Mapped[int] = mapped_column(
        ForeignKey("sheet_sync_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sheet_row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    business_key: Mapped[str | None] = mapped_column(String(150), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), default="info", nullable=False, index=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_row_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    retry_status: Mapped[str] = mapped_column(String(32), default="none", nullable=False, index=True)
    retried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    sync_run: Mapped["SheetSyncRun"] = relationship(back_populates="row_logs")


class SheetRowState(Base):
    """Tracks synced business keys, content hashes, missing-row soft deactivation, and manual DB edit locks."""

    __tablename__ = "sheet_row_states"
    __table_args__ = (
        UniqueConstraint("sync_source_id", "business_key", name="uq_sheet_row_state_source_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_source_id: Mapped[int] = mapped_column(
        ForeignKey("sheet_sync_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sheet_row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    business_key: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    row_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    sync_status: Mapped[str] = mapped_column(String(32), default="active", nullable=False, index=True)
    manually_protected: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    last_seen_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    sync_source: Mapped["SheetSyncSource"] = relationship(back_populates="row_states")


class SheetSnapshot(Base):
    """Atomic published full-worksheet snapshot (Section A summary, formulas, and Section B structure)."""

    __tablename__ = "sheet_snapshots"
    __table_args__ = (
        UniqueConstraint("sync_source_id", "revision_number", name="uq_sheet_snapshot_source_revision"),
        Index("ix_sheet_snapshot_source_status", "sync_source_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sync_source_id: Mapped[int] = mapped_column(
        ForeignKey("sheet_sync_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sync_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("sheet_sync_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(24), default="published", server_default="published", nullable=False, index=True
    )
    spreadsheet_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    worksheet_name: Mapped[str] = mapped_column(String(150), nullable=False)
    used_range: Mapped[str | None] = mapped_column(String(64), nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    populated_cell_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    section_a_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    section_b_meta: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False, index=True
    )

    sync_source: Mapped["SheetSyncSource"] = relationship(back_populates="snapshots")
    cells: Mapped[list["SheetSnapshotCell"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )


class SheetSnapshotCell(Base):
    """Normalized coordinate-addressed cell values (evaluated value, display text, and formula) for a snapshot."""

    __tablename__ = "sheet_snapshot_cells"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "row_number", "col_index", name="uq_snapshot_cell_coord"),
        Index("ix_snapshot_cell_snapshot_section", "snapshot_id", "section"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[int] = mapped_column(
        ForeignKey("sheet_snapshots.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sync_source_id: Mapped[int] = mapped_column(
        ForeignKey("sheet_sync_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    col_index: Mapped[int] = mapped_column(Integer, nullable=False)
    col_letter: Mapped[str] = mapped_column(String(8), nullable=False)
    coordinate: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    section: Mapped[str] = mapped_column(
        String(24), default="other", server_default="other", nullable=False, index=True
    )
    evaluated_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    numeric_value: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    formula: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_type: Mapped[str] = mapped_column(
        String(24), default="text", server_default="text", nullable=False
    )

    snapshot: Mapped["SheetSnapshot"] = relationship(back_populates="cells")
