from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class SheetInspectRequest(BaseModel):
    spreadsheet_id: str = Field(..., min_length=5, max_length=512)
    worksheet_name: Optional[str] = Field(None, max_length=150)
    entity_type: Literal["guest_tracker", "employees", "followups", "purchases", "custom"] = "guest_tracker"
    header_row_index: Optional[int] = Field(None, ge=1, le=200)


class SheetSyncSourceCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    event_id: Optional[int] = None
    spreadsheet_id: str = Field(..., min_length=5, max_length=512)
    worksheet_name: str = Field(..., min_length=1, max_length=150)
    entity_type: Literal["guest_tracker", "employees", "followups", "purchases", "custom"] = "guest_tracker"
    header_row_index: int = Field(default=1, ge=1, le=200)
    data_start_row: int = Field(default=2, ge=2, le=500)
    column_mapping: Dict[str, Optional[str]] = Field(default_factory=dict)
    sync_enabled: bool = True
    conflict_policy: Literal["preserve_manual", "sheet_wins"] = "preserve_manual"
    deletion_policy: Literal["soft_deactivate", "flag_reconciliation", "ignore"] = "soft_deactivate"


class SheetSyncSourceUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=150)
    event_id: Optional[int] = None
    header_row_index: Optional[int] = Field(None, ge=1, le=200)
    data_start_row: Optional[int] = Field(None, ge=2, le=500)
    column_mapping: Optional[Dict[str, Optional[str]]] = None
    sync_enabled: Optional[bool] = None
    conflict_policy: Optional[Literal["preserve_manual", "sheet_wins"]] = None
    deletion_policy: Optional[Literal["soft_deactivate", "flag_reconciliation", "ignore"]] = None


class SheetSyncSourceOut(BaseModel):
    id: int
    name: str
    event_id: Optional[int] = None
    spreadsheet_id: str
    worksheet_name: str
    entity_type: str
    header_row_index: int
    data_start_row: int
    column_mapping: Dict[str, Any]
    sync_enabled: bool
    initial_sync_approved: bool
    conflict_policy: str
    deletion_policy: str
    last_synced_at: Optional[datetime] = None
    last_reconciled_at: Optional[datetime] = None
    last_sync_status: str
    last_error_message: Optional[str] = None
    webhook_event_count: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class SheetSyncRowLogOut(BaseModel):
    id: int
    sync_run_id: int
    sync_source_id: int
    sheet_row_number: int
    business_key: Optional[str] = None
    action: str
    severity: str
    error_code: Optional[str] = None
    message: Optional[str] = None
    retry_status: str
    retried_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class SheetSyncRunOut(BaseModel):
    id: int
    sync_source_id: int
    event_id: Optional[int] = None
    run_type: str
    trigger_source: str
    idempotency_key: Optional[str] = None
    status: str
    rows_scanned: int
    rows_inserted: int
    rows_updated: int
    rows_unchanged: int
    rows_soft_deactivated: int
    rows_skipped_conflict: int
    rows_failed: int
    preview_payload: Optional[Dict[str, Any]] = None
    summary_payload: Dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None
    started_at: datetime
    completed_at: Optional[datetime] = None
    row_logs: List[SheetSyncRowLogOut] = []

    model_config = {"from_attributes": True}


class AppsScriptWebhookRow(BaseModel):
    row_number: int = Field(..., ge=1)
    values: Dict[str, Any] = Field(default_factory=dict)


class AppsScriptWebhookPayload(BaseModel):
    spreadsheet_id: str = Field(..., min_length=5, max_length=128)
    worksheet_name: str = Field(..., min_length=1, max_length=150)
    trigger_type: str = Field(default="edit", max_length=40)
    delivery_id: Optional[str] = Field(None, max_length=128)
    edited_rows: List[AppsScriptWebhookRow] = Field(default_factory=list)
    reconcile_recommended: bool = False


class LiveSyncRevisionOut(BaseModel):
    revision: str
    active_sources_count: int
    last_synced_at: Optional[datetime] = None
    last_run_status: Optional[str] = None
    last_run_type: Optional[str] = None
    last_sync_status: Optional[str] = None
    last_error_message: Optional[str] = None
    sync_enabled: bool
    poll_interval_seconds: int
