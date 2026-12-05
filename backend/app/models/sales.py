from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, FlexibleJSON, TimestampMixin, utc_now

JSONType = FlexibleJSON


class Purchase(TimestampMixin, Base):
    __tablename__ = "purchases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="SET NULL"), nullable=True, index=True)
    invoice_number: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    purchasing_branch_id: Mapped[int] = mapped_column(
        ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    external_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    customer_name_raw: Mapped[str | None] = mapped_column(String(180), nullable=True)
    mobile_number_raw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    net_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    gold_weight: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("0.000"), nullable=False)
    diamond_cts: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("0.000"), nullable=False)
    silver_weight: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("0.000"), nullable=False)
    is_event_date_eligible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    reconciliation_status: Mapped[str] = mapped_column(String(40), default="needs_reconciliation", nullable=False, index=True)
    source_import_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True
    )

    event = relationship("Event")
    purchasing_branch = relationship("Branch")
    customer = relationship("Customer")
    items: Mapped[list["PurchaseItem"]] = relationship(back_populates="purchase", cascade="all, delete-orphan")
    attribution: Mapped["PurchaseAttribution | None"] = relationship(
        back_populates="purchase", uselist=False, cascade="all, delete-orphan"
    )
    reconciliation_item: Mapped["PurchaseReconciliationQueue | None"] = relationship(
        back_populates="purchase", uselist=False, cascade="all, delete-orphan"
    )
    adjustments: Mapped[list["PurchaseAdjustment"]] = relationship(
        back_populates="purchase", cascade="all, delete-orphan", order_by="PurchaseAdjustment.adjustment_date.desc()"
    )


class PurchaseItem(Base):
    __tablename__ = "purchase_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id", ondelete="CASCADE"), nullable=False, index=True)
    item_description: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal("1.000"), nullable=False)
    gross_weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    net_weight: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    diamond_cts: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    item_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)

    purchase: Mapped["Purchase"] = relationship(back_populates="items")


class PurchaseAttribution(TimestampMixin, Base):
    __tablename__ = "purchase_attributions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    purchase_id: Mapped[int] = mapped_column(
        ForeignKey("purchases.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    invitation_id: Mapped[int | None] = mapped_column(
        ForeignKey("invitations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    original_inviting_employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    original_inviting_branch_id: Mapped[int] = mapped_column(
        ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    purchasing_branch_id: Mapped[int] = mapped_column(
        ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    is_cross_branch: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    attribution_status: Mapped[str] = mapped_column(String(40), default="eligible_pending_policy", nullable=False, index=True)
    attribution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    purchase: Mapped["Purchase"] = relationship(back_populates="attribution")
    invitation = relationship("Invitation")
    original_inviting_employee = relationship("Employee", foreign_keys=[original_inviting_employee_id])
    original_inviting_branch = relationship("Branch", foreign_keys=[original_inviting_branch_id])
    purchasing_branch = relationship("Branch", foreign_keys=[purchasing_branch_id])


class PurchaseReconciliationQueue(Base):
    __tablename__ = "purchase_reconciliation_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    purchase_id: Mapped[int] = mapped_column(
        ForeignKey("purchases.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(String(80), nullable=False)
    candidate_customer_ids: Mapped[list[int]] = mapped_column(JSONType, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False, index=True)
    resolved_customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True
    )
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    purchase: Mapped["Purchase"] = relationship(back_populates="reconciliation_item")


class PurchaseAdjustment(Base):
    __tablename__ = "purchase_adjustments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    purchase_id: Mapped[int] = mapped_column(ForeignKey("purchases.id", ondelete="CASCADE"), nullable=False, index=True)
    adjustment_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    adjustment_date: Mapped[date] = mapped_column(Date, nullable=False)
    adjustment_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reference_credit_note: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    purchase: Mapped["Purchase"] = relationship(back_populates="adjustments")


class IncentivePolicy(TimestampMixin, Base):
    __tablename__ = "incentive_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id", ondelete="SET NULL"), nullable=True, index=True)
    policy_name: Mapped[str] = mapped_column(String(150), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="pending_management_approval", nullable=False, index=True)
    is_calculation_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    formula_config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Incentive(TimestampMixin, Base):
    __tablename__ = "incentives"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_id: Mapped[int | None] = mapped_column(
        ForeignKey("incentive_policies.id", ondelete="SET NULL"), nullable=True, index=True
    )
    purchase_attribution_id: Mapped[int] = mapped_column(
        ForeignKey("purchase_attributions.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, index=True)
    eligible_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    calculated_incentive_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="policy_pending", nullable=False, index=True)

    policy = relationship("IncentivePolicy")
    purchase_attribution = relationship("PurchaseAttribution")
    employee = relationship("Employee")
    branch = relationship("Branch")
    approvals: Mapped[list["IncentiveApproval"]] = relationship(
        back_populates="incentive", cascade="all, delete-orphan", order_by="IncentiveApproval.created_at.desc()"
    )


class IncentiveApproval(Base):
    __tablename__ = "incentive_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incentive_id: Mapped[int] = mapped_column(ForeignKey("incentives.id", ondelete="CASCADE"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    incentive: Mapped["Incentive"] = relationship(back_populates="approvals")
