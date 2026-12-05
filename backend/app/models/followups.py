from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, utc_now


class FollowupType(Base):
    __tablename__ = "followup_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_system_placeholder: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )


class Followup(TimestampMixin, Base):
    __tablename__ = "followups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invitation_id: Mapped[int] = mapped_column(ForeignKey("invitations.id", ondelete="CASCADE"), nullable=False, index=True)
    followup_type_id: Mapped[int] = mapped_column(ForeignKey("followup_types.id", ondelete="RESTRICT"), nullable=False, index=True)
    followup_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    response_status: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_import_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    external_row_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    invitation = relationship("Invitation", back_populates="followups")
    followup_type: Mapped["FollowupType"] = relationship()
    employee = relationship("Employee")
