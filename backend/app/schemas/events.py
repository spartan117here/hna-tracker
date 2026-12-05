from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class EventSourceTargetItem(BaseModel):
    id: Optional[int] = None
    source_name: str = Field(..., min_length=1, max_length=100)
    branch_id: Optional[int] = None
    branch_name: Optional[str] = None
    invite_target: int = Field(..., ge=0)
    display_order: int = 0


class EventCreate(BaseModel):
    event_code: str = Field(..., min_length=2, max_length=50)
    event_name: str = Field(..., min_length=3, max_length=180)
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    event_year: Optional[int] = Field(None, ge=2024, le=2100)
    is_year_confirmed: bool = False
    status: str = Field("active", pattern="^(draft|active|completed|archived)$")
    description: Optional[str] = None
    source_targets: List[EventSourceTargetItem] = []


class EventUpdate(BaseModel):
    event_name: Optional[str] = Field(None, min_length=3, max_length=180)
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    event_year: Optional[int] = Field(None, ge=2024, le=2100)
    is_year_confirmed: Optional[bool] = None
    status: Optional[str] = Field(None, pattern="^(draft|active|completed|archived)$")
    description: Optional[str] = None


class EventOut(BaseModel):
    id: int
    event_code: str
    event_name: str
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    event_year: Optional[int] = None
    is_year_confirmed: bool
    status: str
    description: Optional[str] = None
    total_target: int = 0
    source_targets: List[EventSourceTargetItem] = []
    created_at: datetime
    updated_at: datetime
