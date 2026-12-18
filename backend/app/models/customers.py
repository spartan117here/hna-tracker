from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin


class Customer(TimestampMixin, Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_customer_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    customer_name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    mobile_number: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    customer_category: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    gold_weight: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("0.000"), nullable=False)
    diamond_cts: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("0.000"), nullable=False)
    silver_weight: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("0.000"), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False, index=True
    )
    sheet_sync_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    invitations: Mapped[list["Invitation"]] = relationship(back_populates="customer", cascade="all, delete-orphan")


class Invitation(TimestampMixin, Base):
    __tablename__ = "invitations"
    __table_args__ = (UniqueConstraint("event_id", "customer_id", name="uq_invitations_event_customer"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    inviting_employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    original_inviter_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    inviting_branch_id: Mapped[int | None] = mapped_column(
        ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    invitation_status: Mapped[str] = mapped_column(String(50), default="No response", nullable=False, index=True)
    match_status: Mapped[str] = mapped_column(String(32), default="matched", nullable=False, index=True)
    is_personal_invitation: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source_import_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False, index=True
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    event = relationship("Event")
    customer: Mapped["Customer"] = relationship(back_populates="invitations")
    inviting_employee = relationship("Employee")
    inviting_branch = relationship("Branch")
    attendance_records: Mapped[list["EventAttendance"]] = relationship(
        back_populates="invitation", cascade="all, delete-orphan", order_by="EventAttendance.event_date"
    )
    followups: Mapped[list["Followup"]] = relationship(
        back_populates="invitation", cascade="all, delete-orphan", order_by="Followup.followup_date.desc()"
    )


class EventAttendance(TimestampMixin, Base):
    __tablename__ = "event_attendance"
    __table_args__ = (UniqueConstraint("invitation_id", "event_date", name="uq_attendance_invitation_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invitation_id: Mapped[int] = mapped_column(ForeignKey("invitations.id", ondelete="CASCADE"), nullable=False, index=True)
    event_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    attendance_status: Mapped[str] = mapped_column(String(32), default="Not applicable", nullable=False, index=True)
    time_slot: Mapped[str | None] = mapped_column(String(32), nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    invitation: Mapped["Invitation"] = relationship(back_populates="attendance_records")
