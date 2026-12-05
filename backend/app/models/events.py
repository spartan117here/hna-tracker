from datetime import date

from sqlalchemy import Boolean, Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin


class Event(TimestampMixin, Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    event_name: Mapped[str] = mapped_column(String(180), nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    event_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_year_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_targets: Mapped[list["EventSourceTarget"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", order_by="EventSourceTarget.display_order"
    )


class EventSourceTarget(TimestampMixin, Base):
    __tablename__ = "event_source_targets"
    __table_args__ = (UniqueConstraint("event_id", "source_name", name="uq_event_source_target"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(100), nullable=False)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"), nullable=True, index=True)
    invite_target: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    event: Mapped["Event"] = relationship(back_populates="source_targets")
    branch = relationship("Branch")
