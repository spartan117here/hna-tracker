from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator


class PurchaseItemInput(BaseModel):
    item_description: str = Field(..., min_length=1, max_length=200)
    category: Optional[str] = Field(None, max_length=80)
    quantity: Decimal = Field(default=Decimal("1.000"), gt=0)
    gross_weight: Optional[Decimal] = Field(None, ge=0)
    net_weight: Optional[Decimal] = Field(None, ge=0)
    diamond_cts: Optional[Decimal] = Field(None, ge=0)
    item_amount: Decimal = Field(..., ge=0)
    metadata_json: Optional[Dict[str, Any]] = None


class PurchaseItemOut(PurchaseItemInput):
    id: int

    model_config = {"from_attributes": True}


class PurchaseCreate(BaseModel):
    event_id: int
    invoice_number: str = Field(..., min_length=2, max_length=100)
    invoice_date: date
    purchasing_branch_id: int
    customer_id: Optional[int] = None
    external_customer_id: Optional[str] = Field(None, max_length=64)
    customer_name_raw: Optional[str] = Field(None, max_length=180)
    mobile_number_raw: Optional[str] = Field(None, max_length=32)
    total_amount: Decimal = Field(..., ge=0)
    gold_weight: Decimal = Field(default=Decimal("0.000"), ge=0)
    diamond_cts: Decimal = Field(default=Decimal("0.000"), ge=0)
    silver_weight: Decimal = Field(default=Decimal("0.000"), ge=0)
    items: List[PurchaseItemInput] = []

    @model_validator(mode="after")
    def validate_customer_or_raw_details(self) -> "PurchaseCreate":
        if not self.invoice_number or not self.invoice_number.strip():
            raise ValueError("Invoice number is required")
        if self.customer_id is None:
            has_raw = any(
                bool(val and val.strip())
                for val in (self.external_customer_id, self.customer_name_raw, self.mobile_number_raw)
            )
            if not has_raw:
                raise ValueError(
                    "Select a customer or provide at least one raw customer identifier (ERP Customer ID, customer name, or mobile number)"
                )
        return self


class PurchaseAttributionOut(BaseModel):
    id: int
    purchase_id: int
    invoice_number: Optional[str] = None
    invoice_date: Optional[date] = None
    customer_name: Optional[str] = None
    external_customer_id: Optional[str] = None
    total_amount: Optional[Decimal] = None
    net_amount: Optional[Decimal] = None
    invitation_id: Optional[int] = None
    original_inviting_employee_id: int
    original_inviting_employee_name: Optional[str] = None
    original_inviting_branch_id: int
    original_inviting_branch_name: Optional[str] = None
    purchasing_branch_id: int
    purchasing_branch_name: Optional[str] = None
    is_cross_branch: bool
    attribution_status: str
    attribution_notes: Optional[str] = None
    created_at: datetime


class PurchaseAdjustmentCreate(BaseModel):
    adjustment_type: str = Field(..., pattern="^(return|cancellation|partial_return|correction)$")
    adjustment_date: date
    adjustment_amount: Decimal = Field(..., gt=0)
    reason: str = Field(..., min_length=3, max_length=500)
    reference_credit_note: Optional[str] = Field(None, max_length=100)


class PurchaseAdjustmentOut(BaseModel):
    id: int
    purchase_id: int
    adjustment_type: str
    adjustment_date: date
    adjustment_amount: Decimal
    reason: str
    reference_credit_note: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class PurchaseOut(BaseModel):
    id: int
    event_id: Optional[int] = None
    invoice_number: str
    invoice_date: date
    purchasing_branch_id: int
    purchasing_branch_name: Optional[str] = None
    customer_id: Optional[int] = None
    customer_name: Optional[str] = None
    external_customer_id: Optional[str] = None
    customer_name_raw: Optional[str] = None
    mobile_number_raw: Optional[str] = None
    total_amount: Decimal
    net_amount: Decimal
    gold_weight: Decimal
    diamond_cts: Decimal
    silver_weight: Decimal
    is_event_date_eligible: bool
    reconciliation_status: str
    items: List[PurchaseItemOut] = []
    attribution: Optional[PurchaseAttributionOut] = None
    adjustments: List[PurchaseAdjustmentOut] = []
    created_at: datetime


class ReconciliationResolveRequest(BaseModel):
    customer_id: int
    notes: Optional[str] = None


class IncentivePolicyOut(BaseModel):
    id: int
    event_id: Optional[int] = None
    policy_name: str
    status: str
    is_calculation_enabled: bool
    formula_config: Dict[str, Any]
    notes: Optional[str] = None
    approved_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class IncentivePolicyUpdate(BaseModel):
    policy_name: Optional[str] = None
    status: Optional[str] = Field(None, pattern="^(pending_management_approval|active|archived)$")
    is_calculation_enabled: Optional[bool] = None
    formula_config: Optional[Dict[str, Any]] = None
    notes: Optional[str] = None


class IncentiveApprovalRequest(BaseModel):
    action: str = Field(..., pattern="^(approved|rejected|adjusted)$")
    remarks: Optional[str] = None


class IncentiveOut(BaseModel):
    id: int
    event_id: int
    policy_id: Optional[int] = None
    purchase_attribution_id: int
    invoice_number: Optional[str] = None
    customer_name: Optional[str] = None
    employee_id: int
    employee_name: Optional[str] = None
    branch_id: int
    branch_name: Optional[str] = None
    purchasing_branch_name: Optional[str] = None
    is_cross_branch: bool = False
    eligible_amount: Decimal
    calculated_incentive_amount: Optional[Decimal] = None
    status: str
    approvals: List[Dict[str, Any]] = []
    created_at: datetime
