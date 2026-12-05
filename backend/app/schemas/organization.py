from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class BranchCreate(BaseModel):
    branch_code: str = Field(..., min_length=2, max_length=32)
    branch_name: str = Field(..., min_length=2, max_length=120)
    location: Optional[str] = Field(None, max_length=150)
    city: Optional[str] = Field(None, max_length=80)
    is_participating: bool = False
    is_active: bool = True


class BranchUpdate(BaseModel):
    branch_name: Optional[str] = Field(None, min_length=2, max_length=120)
    location: Optional[str] = Field(None, max_length=150)
    city: Optional[str] = Field(None, max_length=80)
    is_participating: Optional[bool] = None
    is_active: Optional[bool] = None


class BranchOut(BaseModel):
    id: int
    branch_code: str
    branch_name: str
    location: Optional[str] = None
    city: Optional[str] = None
    is_participating: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class EmployeeBranchHistoryOut(BaseModel):
    id: int
    employee_id: int
    branch_id: int
    branch_name: Optional[str] = None
    effective_from: date
    effective_to: Optional[date] = None
    transfer_reason: Optional[str] = None
    created_at: datetime


class EmployeeCreate(BaseModel):
    employee_code: str = Field(..., min_length=2, max_length=40)
    employee_name: str = Field(..., min_length=2, max_length=150)
    current_branch_id: Optional[int] = None
    designation: Optional[str] = Field(None, max_length=100)
    mobile_number: Optional[str] = Field(None, max_length=32)
    is_active: bool = True


class EmployeeUpdate(BaseModel):
    employee_name: Optional[str] = Field(None, min_length=2, max_length=150)
    designation: Optional[str] = Field(None, max_length=100)
    mobile_number: Optional[str] = Field(None, max_length=32)
    is_active: Optional[bool] = None


class EmployeeTransferRequest(BaseModel):
    new_branch_id: int
    effective_from: date
    transfer_reason: Optional[str] = Field(None, max_length=500)


class EmployeeOut(BaseModel):
    id: int
    employee_code: str
    employee_name: str
    normalized_name: str
    current_branch_id: Optional[int] = None
    current_branch_name: Optional[str] = None
    designation: Optional[str] = None
    mobile_number: Optional[str] = None
    is_active: bool
    branch_history: List[EmployeeBranchHistoryOut] = []
    created_at: datetime
    updated_at: datetime
