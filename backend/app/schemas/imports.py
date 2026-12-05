from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ColumnDescriptor(BaseModel):
    column_letter: str
    header: str
    key: str


class ValidationAnomaly(BaseModel):
    code: str
    severity: str
    sqref: str
    column_letter: Optional[str] = None
    column_header: Optional[str] = None
    validation_type: str
    formula1: Optional[str] = None
    message: str


class ImportRowPreview(BaseModel):
    row_number: int
    classification: str  # new | updated | unchanged | conflicting | rejected
    external_customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    mobile_number: Optional[str] = None
    customer_category: Optional[str] = None
    source: Optional[str] = None
    original_inviter_name: Optional[str] = None
    employee_match_status: str  # matched | ambiguous | unmatched
    matched_employee_id: Optional[int] = None
    matched_employee_name: Optional[str] = None
    candidate_employees: List[Dict[str, Any]] = []
    invitation_status: str = "No response"
    feb6_attendance: Optional[str] = None
    feb6_slot: Optional[str] = None
    feb7_attendance: Optional[str] = None
    feb7_slot: Optional[str] = None
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    changes: Dict[str, Any] = {}
    raw_data: Dict[str, Any] = {}


class ImportSummaryStats(BaseModel):
    total_non_empty_rows: int = 0
    blank_rows_skipped: int = 0
    new_count: int = 0
    updated_count: int = 0
    unchanged_count: int = 0
    conflicting_count: int = 0
    rejected_count: int = 0
    employee_matched_count: int = 0
    employee_ambiguous_count: int = 0
    employee_unmatched_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    applied_new: Optional[int] = None
    applied_updated: Optional[int] = None
    skipped_unchanged: Optional[int] = None
    skipped_conflicts: Optional[int] = None


class ImportPreviewResponse(BaseModel):
    batch_id: int
    event_id: int
    file_name: str
    file_hash: str
    detected_sheets: List[str]
    selected_sheet: str
    header_row: int
    detected_columns: List[ColumnDescriptor]
    column_mapping: Dict[str, Optional[str]]
    validation_anomalies: List[ValidationAnomaly]
    section_a_targets: List[Dict[str, Any]] = []
    summary: ImportSummaryStats
    rows: List[ImportRowPreview]
    status: str


class RemapRequest(BaseModel):
    sheet_name: Optional[str] = None
    header_row: Optional[int] = Field(None, ge=1, le=200)
    column_mapping: Dict[str, Optional[str]]


class ConfirmImportRequest(BaseModel):
    conflict_strategy: str = Field(default="skip_conflicts", pattern="^(skip_conflicts|overwrite_with_audit)$")


class ImportBatchOut(BaseModel):
    id: int
    event_id: int
    import_type: str
    file_name: str
    file_hash: str
    sheet_name: str
    status: str
    validation_anomalies: List[Dict[str, Any]]
    summary_stats: Dict[str, Any]
    created_at: datetime
    confirmed_at: Optional[datetime] = None
