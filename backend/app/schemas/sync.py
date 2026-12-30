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
    conflict_policy: Literal["preserve_manual", "sheet_wins"] = "sheet_wins"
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
    last_checked_at: Optional[datetime] = None
    last_reconciled_at: Optional[datetime] = None
    last_webhook_at: Optional[datetime] = None
    last_sync_status: str
    last_error_message: Optional[str] = None
    webhook_event_count: int
    current_published_snapshot_id: Optional[int] = None
    snapshot_revision: int = 0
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
    edited_range: Optional[str] = Field(None, max_length=64)
    edited_rows: List[AppsScriptWebhookRow] = Field(default_factory=list)
    reconcile_recommended: bool = False


class LiveSyncRevisionOut(BaseModel):
    revision: str
    snapshot_revision: int = 0
    snapshot_captured_at: Optional[datetime] = None
    active_sources_count: int
    last_synced_at: Optional[datetime] = None
    last_checked_at: Optional[datetime] = None
    last_webhook_at: Optional[datetime] = None
    webhook_event_count: int = 0
    last_run_status: Optional[str] = None
    last_run_type: Optional[str] = None
    last_sync_status: Optional[str] = None
    last_error_message: Optional[str] = None
    sync_enabled: bool
    poll_interval_seconds: int


class WorksheetSnapshotCellOut(BaseModel):
    row_number: int
    col_index: int
    col_letter: str
    coordinate: str
    section: str
    evaluated_value: Optional[str] = None
    display_value: Optional[str] = None
    numeric_value: Optional[float] = None
    formula: Optional[str] = None
    value_type: str


class WorksheetSectionAColumnOut(BaseModel):
    key: str
    label: str
    col_index: int
    col_letter: str


class WorksheetSectionACellValueOut(BaseModel):
    coordinate: str
    value: Any = None
    display_value: Optional[str] = None
    formula: Optional[str] = None
    value_type: str = "blank"


class WorksheetSectionARowOut(BaseModel):
    row_number: int
    source: str
    canonical_source: Optional[str] = None
    is_total_row: bool = False
    invite_target: Optional[float | int | str] = None
    personal_invitation: Optional[float | int | str] = None
    confirmed_customers: Optional[float | int | str] = None
    gold_weight: Optional[float | int | str] = None
    diamond_cts: Optional[float | int | str] = None
    cells: Dict[str, WorksheetSectionACellValueOut] = Field(default_factory=dict)


class WorksheetSnapshotOut(BaseModel):
    has_snapshot: bool
    source_id: Optional[int] = None
    snapshot_id: Optional[int] = None
    revision_number: int = 0
    spreadsheet_id: Optional[str] = None
    spreadsheet_title: Optional[str] = None
    worksheet_name: Optional[str] = None
    used_range: Optional[str] = None
    row_count: int = 0
    column_count: int = 0
    populated_cell_count: int = 0
    content_hash: Optional[str] = None
    captured_at: Optional[datetime] = None
    last_synced_at: Optional[datetime] = None
    last_checked_at: Optional[datetime] = None
    last_webhook_at: Optional[datetime] = None
    last_sync_status: Optional[str] = None
    last_error_message: Optional[str] = None
    section_a_present: bool = False
    section_a_title: Optional[str] = None
    section_a_sheet_banners: List[str] = Field(default_factory=list)
    section_a_header_row: Optional[int] = None
    section_a_columns: List[WorksheetSectionAColumnOut] = Field(default_factory=list)
    section_a_rows: List[WorksheetSectionARowOut] = Field(default_factory=list)
    section_a_totals: Optional[WorksheetSectionARowOut] = None
    section_b_meta: Dict[str, Any] = Field(default_factory=dict)
    cells: List[WorksheetSnapshotCellOut] = Field(default_factory=list)


class WorksheetSectionBColumnOut(BaseModel):
    column_letter: str
    column_index: int
    header: str
    key: str


class WorksheetSectionBCellOut(BaseModel):
    coordinate: str
    value: Optional[str] = None
    display_value: Optional[str] = None
    formula: Optional[str] = None
    value_type: str = "blank"


class WorksheetSectionBRowOut(BaseModel):
    row_number: int
    cells: Dict[str, WorksheetSectionBCellOut] = Field(default_factory=dict)


class SectionBDistributionBucketOut(BaseModel):
    key: str
    label: str
    count: int = 0
    gold_weight: float = 0.0
    diamond_cts: float = 0.0
    silver_weight: float = 0.0


class SectionBSessionCountOut(BaseModel):
    key: str
    label: str
    count: int = 0


class SectionBDateBreakdownOut(BaseModel):
    key: str
    label: str
    count: int = 0
    sessions: List[SectionBSessionCountOut] = Field(default_factory=list)


class SectionBSessionDistributionOut(BaseModel):
    key: str
    label: str
    feb6_count: int = 0
    feb7_count: int = 0
    total_count: int = 0


class WorksheetSectionBAnalyticsOut(BaseModel):
    total_customers: int = 0
    total_gold_weight: float = 0.0
    total_diamond_cts: float = 0.0
    total_silver_weight: float = 0.0
    feb6_count: int = 0
    feb7_count: int = 0
    category_distribution: List[SectionBDistributionBucketOut] = Field(default_factory=list)
    source_distribution: List[SectionBDistributionBucketOut] = Field(default_factory=list)
    date_distribution: List[SectionBDateBreakdownOut] = Field(default_factory=list)
    session_distribution: List[SectionBSessionDistributionOut] = Field(default_factory=list)


class WorksheetSectionBOut(BaseModel):
    has_snapshot: bool
    source_id: Optional[int] = None
    snapshot_id: Optional[int] = None
    revision_number: int = 0
    spreadsheet_title: Optional[str] = None
    worksheet_name: Optional[str] = None
    used_range: Optional[str] = None
    captured_at: Optional[datetime] = None
    last_synced_at: Optional[datetime] = None
    last_checked_at: Optional[datetime] = None
    last_webhook_at: Optional[datetime] = None
    last_sync_status: Optional[str] = None
    last_error_message: Optional[str] = None
    section_b_title: Optional[str] = None
    header_row: Optional[int] = None
    data_start_row: Optional[int] = None
    columns: List[WorksheetSectionBColumnOut] = Field(default_factory=list)
    column_roles: Dict[str, Optional[str]] = Field(default_factory=dict)
    source_options: List[str] = Field(default_factory=list)
    category_options: List[str] = Field(default_factory=list)
    analytics: Optional[WorksheetSectionBAnalyticsOut] = None
    items: List[WorksheetSectionBRowOut] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 50
    total_pages: int = 1
