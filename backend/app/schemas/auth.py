from datetime import datetime
from typing import List, Optional
from pydantic import AliasChoices, BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    username: str = Field(
        ...,
        min_length=2,
        max_length=150,
        validation_alias=AliasChoices("username", "username_or_email"),
    )
    password: str = Field(..., min_length=1, max_length=128)


class RoleOut(BaseModel):
    id: int
    code: str
    name: str
    description: Optional[str] = None

    model_config = {"from_attributes": True}


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    full_name: str
    branch_id: Optional[int] = None
    branch_name: Optional[str] = None
    employee_id: Optional[int] = None
    employee_name: Optional[str] = None
    is_active: bool
    roles: List[RoleOut] = []
    permissions: List[str] = []
    last_login_at: Optional[datetime] = None
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    user: UserOut


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=80)
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=150)
    password: str = Field(..., min_length=8, max_length=128)
    branch_id: Optional[int] = None
    employee_id: Optional[int] = None
    role_codes: List[str] = Field(..., min_length=1)
    is_active: bool = True


class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    full_name: Optional[str] = Field(None, min_length=2, max_length=150)
    password: Optional[str] = Field(None, min_length=8, max_length=128)
    branch_id: Optional[int] = None
    employee_id: Optional[int] = None
    role_codes: Optional[List[str]] = None
    is_active: Optional[bool] = None
