from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, FlexibleJSON, utc_now

JSONType = FlexibleJSON


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    import_type: Mapped[str] = mapped_column(String(40), default="master_tracker", nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    sheet_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="previewed", nullable=False, index=True)
    column_mapping: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    validation_anomalies: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list, nullable=False)
    summary_stats: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    preview_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    uploaded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    event = relationship("Event")
    uploaded_by = relationship("User")
    row_errors: Mapped[list["ImportRowError"]] = relationship(
        back_populates="import_batch", cascade="all, delete-orphan"
    )
    change_logs: Mapped[list["ImportChangeLog"]] = relationship(
        back_populates="import_batch", cascade="all, delete-orphan"
    )


class ImportRowError(Base):
    __tablename__ = "import_row_errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    field_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    raw_row_data: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    resolution_status: Mapped[str] = mapped_column(String(32), default="open", nullable=False, index=True)
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    import_batch: Mapped["ImportBatch"] = relationship(back_populates="row_errors")


class ImportChangeLog(Base):
    __tablename__ = "import_change_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    import_batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    diff_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    import_batch: Mapped["ImportBatch"] = relationship(back_populates="change_logs")
