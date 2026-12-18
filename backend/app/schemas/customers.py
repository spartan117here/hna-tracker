from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional
from pydantic import BaseModel, Field


class AttendanceOut(BaseModel):
    id: int
    invitation_id: int
    event_date: date
    attendance_status: str
    time_slot: Optional[str] = None
    remarks: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class AttendanceUpsertRequest(BaseModel):
    invitation_id: int
    event_date: date
    attendance_status: str = Field(..., pattern="^(Attended|No-show|Not applicable)$")
    time_slot: Optional[str] = Field(None, pattern="^(Morning|Afternoon|Evening)$")
    remarks: Optional[str] = None


class FollowupTypeCreate(BaseModel):
    code: str = Field(..., min_length=2, max_length=50)
    name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = None
    is_active: bool = True
    is_system_placeholder: bool = False
    display_order: int = 10


class FollowupTypeUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    description: Optional[str] = None
    is_active: Optional[bool] = None
    is_system_placeholder: Optional[bool] = None
    display_order: Optional[int] = None


class FollowupTypeOut(BaseModel):
    id: int
    code: str
    name: str
    description: Optional[str] = None
    is_active: bool
    is_system_placeholder: bool
    display_order: int

    model_config = {"from_attributes": True}


class FollowupCreate(BaseModel):
    invitation_id: int
    followup_type_id: int
    followup_date: date
    employee_id: Optional[int] = None
    response_status: str = Field(..., min_length=2, max_length=50)
    remarks: Optional[str] = None


class FollowupOut(BaseModel):
    id: int
    invitation_id: int
    customer_name: Optional[str] = None
    external_customer_id: Optional[str] = None
    followup_type_id: int
    followup_type_name: Optional[str] = None
    followup_date: date
    employee_id: Optional[int] = None
    employee_name: Optional[str] = None
    response_status: str
    remarks: Optional[str] = None
    source_import_id: Optional[int] = None
    created_at: datetime


class InvitationBriefOut(BaseModel):
    id: int
    event_id: int
    event_name: Optional[str] = None
    source: str
    inviting_employee_id: Optional[int] = None
    inviting_employee_name: Optional[str] = None
    original_inviter_name: Optional[str] = None
    inviting_branch_id: Optional[int] = None
    inviting_branch_name: Optional[str] = None
    invitation_status: str
    match_status: str
    is_personal_invitation: bool
    is_active: bool = True
    attendance_records: List[AttendanceOut] = []
    followups: List[FollowupOut] = []


class CustomerCreate(BaseModel):
    external_customer_id: Optional[str] = Field(None, max_length=64)
    customer_name: str = Field(..., min_length=2, max_length=180)
    mobile_number: Optional[str] = Field(None, max_length=32)
    customer_category: Optional[str] = Field(None, max_length=100)
    gold_weight: Decimal = Field(default=Decimal("0.000"), ge=0)
    diamond_cts: Decimal = Field(default=Decimal("0.000"), ge=0)
    silver_weight: Decimal = Field(default=Decimal("0.000"), ge=0)
    notes: Optional[str] = None


class CustomerUpdate(BaseModel):
    customer_name: Optional[str] = Field(None, min_length=2, max_length=180)
    mobile_number: Optional[str] = Field(None, max_length=32)
    customer_category: Optional[str] = Field(None, max_length=100)
    gold_weight: Optional[Decimal] = Field(None, ge=0)
    diamond_cts: Optional[Decimal] = Field(None, ge=0)
    silver_weight: Optional[Decimal] = Field(None, ge=0)
    notes: Optional[str] = None


class CustomerOut(BaseModel):
    id: int
    external_customer_id: Optional[str] = None
    customer_name: str
    mobile_number: Optional[str] = None
    customer_category: Optional[str] = None
    gold_weight: Decimal
    diamond_cts: Decimal
    silver_weight: Decimal
    notes: Optional[str] = None
    is_active: bool = True
    sheet_sync_status: Optional[str] = None
    last_synced_at: Optional[datetime] = None
    invitations: List[InvitationBriefOut] = []
    created_at: datetime
    updated_at: datetime


class InvitationCreate(BaseModel):
    event_id: int
    customer_id: int
    source: str = Field(..., min_length=1, max_length=100)
    inviting_employee_id: Optional[int] = None
    original_inviter_name: Optional[str] = Field(None, max_length=150)
    invitation_status: str = Field(default="No response", max_length=50)
    is_personal_invitation: bool = True


class InvitationUpdate(BaseModel):
    source: Optional[str] = Field(None, min_length=1, max_length=100)
    inviting_employee_id: Optional[int] = None
    invitation_status: Optional[str] = Field(None, max_length=50)
    is_personal_invitation: Optional[bool] = None


class ResolveEmployeeMatchRequest(BaseModel):
    employee_id: int
    save_alias: bool = True


class InvitationOut(BaseModel):
    id: int
    event_id: int
    event_name: Optional[str] = None
    customer_id: int
    external_customer_id: Optional[str] = None
    customer_name: str
    mobile_number: Optional[str] = None
    customer_category: Optional[str] = None
    gold_weight: Decimal
    diamond_cts: Decimal
    silver_weight: Decimal
    source: str
    inviting_employee_id: Optional[int] = None
    inviting_employee_name: Optional[str] = None
    original_inviter_name: Optional[str] = None
    inviting_branch_id: Optional[int] = None
    inviting_branch_name: Optional[str] = None
    invitation_status: str
    match_status: str
    is_personal_invitation: bool
    is_active: bool = True
    last_synced_at: Optional[datetime] = None
    attendance_records: List[AttendanceOut] = []
    created_at: datetime
    updated_at: datetime
