from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import logging
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event, EventSourceTarget
from app.models.followups import Followup, FollowupType
from app.models.organization import Branch, Employee, EmployeeBranchHistory
from app.models.sales import Purchase
from app.models.sync import (
    SheetRowState,
    SheetSnapshot,
    SheetSnapshotCell,
    SheetSyncRowLog,
    SheetSyncRun,
    SheetSyncSource,
)
from app.schemas.sales import PurchaseCreate
from app.services.audit_service import log_audit
from app.services.employee_matching_service import match_employee_name, normalize_employee_name
from app.services.excel_import_service import (
    ALLOWED_ATTENDANCE,
    ALLOWED_INVITATION_STATUS,
    ALLOWED_TIME_SLOTS,
    CUST_ID_REGEX,
    _build_default_mapping,
    _normalize_cell_str,
    _normalize_source,
    normalize_mobile,
    parse_decimal,
)
from app.services.google_sheets_client import SheetsClientProtocol, extract_spreadsheet_id, get_google_sheets_client
from app.services.purchase_attribution_service import create_purchase_record

logger = logging.getLogger("hna.google_sheets_sync")
SUPPORTED_ENTITY_TYPES = ("guest_tracker", "employees", "followups", "purchases", "custom")


def _col_letter(col_idx_1based: int) -> str:
    res = ""
    n = col_idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _detect_sheet_header_row(values: List[List[Any]], explicit_header_row: Optional[int] = None) -> int:
    if explicit_header_row and explicit_header_row >= 1:
        return explicit_header_row
    # Check documented PSM template row 23 first if present, else first row with recognizable headers or non-empty text
    candidates = ([23] if len(values) >= 23 else []) + [
        r for r in range(1, min(len(values), 60) + 1) if r != 23
    ]
    for r in candidates:
        row = values[r - 1] if r - 1 < len(values) else []
        lowered = [str(c or "").strip().lower() for c in row]
        if any(
            kw in cell
            for cell in lowered
            for kw in ("cust id", "customers name", "customer name", "employee_code", "employee code", "invoice", "mobile")
        ):
            return r
    for r in range(1, min(len(values), 30) + 1):
        row = values[r - 1]
        if sum(1 for c in row if _normalize_cell_str(c) is not None) >= 2:
            return r
    return 1


def _extract_sheet_columns(values: List[List[Any]], header_row_index: int) -> List[Dict[str, str]]:
    if header_row_index < 1 or header_row_index > len(values):
        return []
    header_row = values[header_row_index - 1]
    cols: List[Dict[str, str]] = []
    for idx, val in enumerate(header_row, start=1):
        text = _normalize_cell_str(val)
        if text:
            letter = _col_letter(idx)
            cols.append({
                "column_letter": letter,
                "column_index": idx,
                "header": text,
                "key": f"{letter}::{text}",
            })
    return cols


def _suggest_column_mapping(entity_type: str, columns: List[Dict[str, str]]) -> Dict[str, Optional[str]]:
    if entity_type == "guest_tracker":
        # Only suggest documented Guest Tracker keys when those headers actually exist on the sheet
        return _build_default_mapping([{"column_letter": c["column_letter"], "header": c["header"], "key": c["key"]} for c in columns])
    if entity_type == "employees":
        mapping: Dict[str, Optional[str]] = {
            "employee_code": None,
            "employee_name": None,
            "branch_code_or_name": None,
            "designation": None,
            "mobile_number": None,
            "is_active": None,
        }
        for c in columns:
            h = c["header"].lower()
            if "code" in h or h == "emp id" or h == "employee id":
                mapping["employee_code"] = c["key"]
            elif "name" in h:
                mapping["employee_name"] = c["key"]
            elif "branch" in h:
                mapping["branch_code_or_name"] = c["key"]
            elif "designation" in h or "role" in h:
                mapping["designation"] = c["key"]
            elif "mobile" in h or "phone" in h:
                mapping["mobile_number"] = c["key"]
            elif "active" in h or "status" in h:
                mapping["is_active"] = c["key"]
        return mapping
    if entity_type == "followups":
        mapping = {
            "external_customer_id": None,
            "followup_type": None,
            "followup_date": None,
            "employee_name": None,
            "response_status": None,
            "remarks": None,
        }
        for c in columns:
            h = c["header"].lower()
            if "cust id" in h or "customer id" in h:
                mapping["external_customer_id"] = c["key"]
            elif "type" in h or "channel" in h:
                mapping["followup_type"] = c["key"]
            elif "date" in h:
                mapping["followup_date"] = c["key"]
            elif "employee" in h or "staff" in h or "caller" in h:
                mapping["employee_name"] = c["key"]
            elif "response" in h or "status" in h:
                mapping["response_status"] = c["key"]
            elif "remark" in h or "note" in h:
                mapping["remarks"] = c["key"]
        return mapping
    if entity_type == "purchases":
        mapping = {
            "invoice_number": None,
            "invoice_date": None,
            "purchasing_branch": None,
            "external_customer_id": None,
            "customer_name_raw": None,
            "mobile_number_raw": None,
            "total_amount": None,
            "net_amount": None,
            "gold_weight": None,
            "diamond_cts": None,
            "silver_weight": None,
        }
        for c in columns:
            h = c["header"].lower()
            if "invoice" in h and ("no" in h or "num" in h or "id" in h):
                mapping["invoice_number"] = c["key"]
            elif "date" in h:
                mapping["invoice_date"] = c["key"]
            elif "branch" in h or "store" in h:
                mapping["purchasing_branch"] = c["key"]
            elif "cust id" in h or "customer id" in h:
                mapping["external_customer_id"] = c["key"]
            elif "customer" in h and "name" in h:
                mapping["customer_name_raw"] = c["key"]
            elif "mobile" in h or "phone" in h:
                mapping["mobile_number_raw"] = c["key"]
            elif "net" in h and "amount" in h:
                mapping["net_amount"] = c["key"]
            elif "total" in h or "amount" in h or "value" in h:
                mapping["total_amount"] = c["key"]
            elif "gold" in h:
                mapping["gold_weight"] = c["key"]
            elif "diamond" in h:
                mapping["diamond_cts"] = c["key"]
            elif "silver" in h:
                mapping["silver_weight"] = c["key"]
        return mapping
    return {c["header"]: c["key"] for c in columns}


def _row_dict_from_grid(row_values: List[Any], columns: List[Dict[str, str]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for col in columns:
        idx0 = col["column_index"] - 1
        out[col["key"]] = row_values[idx0] if idx0 < len(row_values) else None
    return out


def _mapped_value(raw_row: Dict[str, Any], mapping: Dict[str, Optional[str]], target_field: str) -> Any:
    mapped_key = mapping.get(target_field)
    if mapped_key and mapped_key in raw_row:
        return raw_row.get(mapped_key)
    if mapped_key and "::" in mapped_key:
        letter, header_only = mapped_key.split("::", 1)
        if header_only in raw_row:
            return raw_row.get(header_only)
        # Positional fallback by Excel column letter when a worksheet header text was renamed in place,
        # provided no other field explicitly maps to that incoming column key.
        other_keys = {v for k, v in mapping.items() if k != target_field and v}
        prefix = f"{letter}::"
        for raw_k, raw_v in raw_row.items():
            if isinstance(raw_k, str) and raw_k.startswith(prefix) and raw_k not in other_keys:
                return raw_v
    if target_field in raw_row:
        return raw_row.get(target_field)
    return None


def _mapped_key_present(raw_row: Dict[str, Any], mapping: Dict[str, Optional[str]], target_field: str) -> bool:
    mapped_key = mapping.get(target_field)
    if mapped_key and mapped_key in raw_row:
        return True
    if mapped_key and "::" in mapped_key:
        letter, header_only = mapped_key.split("::", 1)
        if header_only in raw_row:
            return True
        other_keys = {v for k, v in mapping.items() if k != target_field and v}
        prefix = f"{letter}::"
        if any(isinstance(raw_k, str) and raw_k.startswith(prefix) and raw_k not in other_keys for raw_k in raw_row):
            return True
    return target_field in raw_row


def _resolve_effective_column_mapping(
    entity_type: str,
    saved_mapping: Optional[Dict[str, Optional[str]]],
    cols: List[Dict[str, Any]],
) -> Dict[str, Optional[str]]:
    """Resolve current worksheet columns against saved mapping so renamed or shifted headers stay mapped."""
    base = dict(saved_mapping or {})
    if not cols:
        return base
    auto = _suggest_column_mapping(entity_type, cols)
    cols_by_key = {c["key"]: c for c in cols}
    cols_by_letter = {c["column_letter"]: c for c in cols}
    resolved: Dict[str, Optional[str]] = {}
    claimed_letters: set[str] = set()

    for field, saved_key in base.items():
        if saved_key and saved_key in cols_by_key:
            resolved[field] = saved_key
            claimed_letters.add(cols_by_key[saved_key]["column_letter"])
        elif auto.get(field) and auto[field] in cols_by_key:
            resolved[field] = auto[field]
            claimed_letters.add(cols_by_key[auto[field]]["column_letter"])

    for field, saved_key in base.items():
        if field in resolved or not saved_key:
            continue
        if "::" in saved_key:
            letter = saved_key.split("::", 1)[0]
            col_entry = cols_by_letter.get(letter)
            if col_entry and letter not in claimed_letters:
                resolved[field] = col_entry["key"]
                claimed_letters.add(letter)
                continue
        resolved[field] = saved_key

    for field, auto_key in auto.items():
        if field not in resolved and auto_key:
            resolved[field] = auto_key
    return resolved


def _compute_row_hash(payload: Dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_date_value(raw_val: Any) -> Optional[date]:
    if raw_val is None or str(raw_val).strip() == "":
        return None
    if isinstance(raw_val, datetime):
        return raw_val.date()
    if isinstance(raw_val, date):
        return raw_val
    # Google Sheets UNFORMATTED_VALUE encodes dates as days since 1899-12-30
    if isinstance(raw_val, (int, float)) and 20000 <= float(raw_val) <= 90000:
        from datetime import timedelta
        return date(1899, 12, 30) + timedelta(days=int(float(raw_val)))
    s = str(raw_val).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _parse_bool_flag(raw_val: Any, default: bool = True) -> bool:
    if raw_val is None or str(raw_val).strip() == "":
        return default
    s = str(raw_val).strip().lower()
    if s in {"false", "0", "no", "inactive", "disabled", "removed", "n"}:
        return False
    if s in {"true", "1", "yes", "active", "enabled", "y"}:
        return True
    return default


def inspect_spreadsheet(
    *,
    spreadsheet_id: str,
    worksheet_name: Optional[str] = None,
    entity_type: str = "guest_tracker",
    header_row_index: Optional[int] = None,
    client: Optional[SheetsClientProtocol] = None,
) -> Dict[str, Any]:
    """Read live spreadsheet structure, worksheets, headers, sample rows, and suggested mappings."""
    sheets_client = client or get_google_sheets_client()
    sid = extract_spreadsheet_id(spreadsheet_id)
    meta = sheets_client.get_spreadsheet_metadata(sid)
    worksheets = meta.get("worksheets", [])
    if not worksheets:
        raise BadRequestException("The Google Spreadsheet contains no worksheets.")

    if worksheet_name and worksheet_name.strip():
        req_ws = worksheet_name.strip()
        exact = next((w["title"] for w in worksheets if w["title"] == req_ws), None)
        ci_match = exact or next((w["title"] for w in worksheets if w["title"].strip().lower() == req_ws.lower()), None)
        if not ci_match:
            raise BadRequestException(
                f"Worksheet '{req_ws}' does not exist in spreadsheet. Available: {[w['title'] for w in worksheets]}"
            )
        chosen_ws = ci_match
    else:
        chosen_ws = worksheets[0]["title"]

    values = sheets_client.get_sheet_values(sid, chosen_ws)
    detected_header_row = _detect_sheet_header_row(values, explicit_header_row=header_row_index)
    columns = _extract_sheet_columns(values, detected_header_row)
    suggested_mapping = _suggest_column_mapping(entity_type, columns)

    data_rows: List[Dict[str, Any]] = []
    non_empty_count = 0
    for row_num in range(detected_header_row + 1, len(values) + 1):
        row_dict = _row_dict_from_grid(values[row_num - 1], columns)
        if any(_normalize_cell_str(v) is not None for v in row_dict.values()):
            non_empty_count += 1
            if len(data_rows) < 5:
                data_rows.append({"row_number": row_num, "values": row_dict})

    return {
        "spreadsheet_id": meta["spreadsheet_id"],
        "spreadsheet_title": meta.get("title", ""),
        "worksheets": worksheets,
        "selected_worksheet": chosen_ws,
        "entity_type": entity_type,
        "detected_header_row": detected_header_row,
        "suggested_data_start_row": detected_header_row + 1,
        "total_non_empty_rows": non_empty_count,
        "columns": columns,
        "suggested_mapping": suggested_mapping,
        "sample_rows": data_rows,
    }


def create_sync_source(
    db: Session,
    *,
    name: str,
    event_id: Optional[int],
    spreadsheet_id: str,
    worksheet_name: str,
    entity_type: str,
    header_row_index: int,
    data_start_row: int,
    column_mapping: Dict[str, Any],
    sync_enabled: bool,
    conflict_policy: str,
    deletion_policy: str,
    user_id: int,
) -> SheetSyncSource:
    if entity_type not in SUPPORTED_ENTITY_TYPES:
        raise BadRequestException(f"Unsupported entity_type '{entity_type}'")
    if event_id is not None and not db.get(Event, event_id):
        raise NotFoundException("Event", event_id)

    sid = extract_spreadsheet_id(spreadsheet_id)
    ws = worksheet_name.strip()
    existing = db.execute(
        select(SheetSyncSource).where(
            SheetSyncSource.spreadsheet_id == sid,
            SheetSyncSource.worksheet_name == ws,
        )
    ).scalar_one_or_none()
    if existing:
        raise ConflictException(f"Sync source for spreadsheet '{sid}' worksheet '{ws}' already exists")

    effective_conflict_policy = "sheet_wins" if entity_type == "guest_tracker" else conflict_policy

    source = SheetSyncSource(
        name=name.strip(),
        event_id=event_id,
        spreadsheet_id=sid,
        worksheet_name=ws,
        entity_type=entity_type,
        header_row_index=max(1, header_row_index),
        data_start_row=max(2, data_start_row),
        column_mapping={k: v for k, v in column_mapping.items() if v is not None},
        sync_enabled=sync_enabled,
        initial_sync_approved=False,
        conflict_policy=effective_conflict_policy,
        deletion_policy=deletion_policy,
        last_sync_status="pending_initial_sync",
        created_by_user_id=user_id,
    )
    db.add(source)
    db.flush()
    log_audit(
        db,
        user_id=user_id,
        action="sheet_sync_source_created",
        module="sheets_sync",
        entity_type="sheet_sync_source",
        entity_id=source.id,
        details={"spreadsheet_id": sid, "worksheet_name": ws, "entity_type": entity_type},
    )
    db.commit()
    db.refresh(source)
    return source


def mark_entity_manually_protected(db: Session, entity_type: str, entity_id: Optional[int]) -> None:
    """
    Google Sheets is the single source of truth for guest_tracker: app actions must never
    lock out subsequent Google Sheet updates. Retain protection only for non-sheet-owned modules.
    """
    if not entity_id or entity_type == "guest_tracker":
        return
    rows = db.execute(
        select(SheetRowState).where(
            SheetRowState.entity_type == entity_type,
            SheetRowState.entity_id == entity_id,
        )
    ).scalars().all()
    for state in rows:
        state.manually_protected = True


def _normalize_guest_tracker_row(
    source: SheetSyncSource,
    row_num: int,
    raw_row: Dict[str, Any],
    effective_mapping: Optional[Dict[str, Optional[str]]] = None,
) -> Tuple[Optional[str], Dict[str, Any], List[Dict[str, Any]]]:
    mapping = effective_mapping if effective_mapping is not None else (source.column_mapping or {})
    ext_cid = _normalize_cell_str(_mapped_value(raw_row, mapping, "external_customer_id"))
    cust_name = _normalize_cell_str(_mapped_value(raw_row, mapping, "customer_name"))
    mobile_raw = _mapped_value(raw_row, mapping, "mobile_number")
    category = _normalize_cell_str(_mapped_value(raw_row, mapping, "customer_category"))
    src_val = _normalize_source(_normalize_cell_str(_mapped_value(raw_row, mapping, "source")))
    inviter_raw = _normalize_cell_str(_mapped_value(raw_row, mapping, "inviter_name"))
    gold_raw = _mapped_value(raw_row, mapping, "gold_weight")
    diamond_raw = _mapped_value(raw_row, mapping, "diamond_cts")
    silver_raw = _mapped_value(raw_row, mapping, "silver_weight")
    gold_provided = _normalize_cell_str(gold_raw) is not None
    diamond_provided = _normalize_cell_str(diamond_raw) is not None
    silver_provided = _normalize_cell_str(silver_raw) is not None
    gold_val, gold_err = parse_decimal(gold_raw, "Gold Weight")
    diamond_val, diamond_err = parse_decimal(diamond_raw, "Diamond Cts")
    silver_val, silver_err = parse_decimal(silver_raw, "Silver Weight")
    status_raw = _normalize_cell_str(_mapped_value(raw_row, mapping, "invitation_status"))
    feb6_raw = _normalize_cell_str(_mapped_value(raw_row, mapping, "feb6_attendance"))
    feb6_slot_raw = _normalize_cell_str(_mapped_value(raw_row, mapping, "feb6_slot"))
    feb7_raw = _normalize_cell_str(_mapped_value(raw_row, mapping, "feb7_attendance"))
    feb7_slot_raw = _normalize_cell_str(_mapped_value(raw_row, mapping, "feb7_slot"))

    present_fields = {
        field: _mapped_key_present(raw_row, mapping, field)
        for field in (
            "mobile_number",
            "customer_category",
            "inviter_name",
            "gold_weight",
            "diamond_cts",
            "silver_weight",
            "feb6_attendance",
            "feb6_slot",
            "feb7_attendance",
            "feb7_slot",
        )
    }

    issues: List[Dict[str, Any]] = []
    if not ext_cid:
        issues.append({"severity": "error", "code": "MISSING_CUST_ID", "message": "Customer ID is required"})
    elif not CUST_ID_REGEX.match(ext_cid):
        issues.append({"severity": "error", "code": "INVALID_CUST_ID", "message": f"Invalid Customer ID '{ext_cid}'"})
    if not cust_name or len(cust_name) < 2:
        issues.append({"severity": "error", "code": "MISSING_CUST_NAME", "message": "Customer Name is required"})
    if not src_val:
        issues.append({"severity": "error", "code": "MISSING_SOURCE", "message": "Source / branch is required"})

    norm_mobile, mob_err = normalize_mobile(mobile_raw)
    if mob_err:
        issues.append({"severity": "warning", "code": "INVALID_MOBILE", "message": mob_err})
        norm_mobile = _normalize_cell_str(mobile_raw)

    for code_err, msg_err in [("GOLD_ERR", gold_err), ("DIAMOND_ERR", diamond_err), ("SILVER_ERR", silver_err)]:
        if msg_err:
            issues.append({"severity": "error", "code": code_err, "message": msg_err})

    inv_status = ALLOWED_INVITATION_STATUS.get((status_raw or "").lower(), "No response")
    if status_raw and status_raw.lower() not in ALLOWED_INVITATION_STATUS:
        issues.append({"severity": "warning", "code": "INVALID_STATUS", "message": f"Unrecognized response '{status_raw}'"})

    feb6_att = ALLOWED_ATTENDANCE.get((feb6_raw or "").lower()) if feb6_raw else None
    feb6_slot = ALLOWED_TIME_SLOTS.get((feb6_slot_raw or "").lower()) if feb6_slot_raw else None
    feb7_att = ALLOWED_ATTENDANCE.get((feb7_raw or "").lower()) if feb7_raw else None
    feb7_slot = ALLOWED_TIME_SLOTS.get((feb7_slot_raw or "").lower()) if feb7_slot_raw else None

    if feb6_raw and not feb6_att:
        issues.append({"severity": "warning", "code": "INVALID_ATTENDANCE", "message": f"Invalid Feb 6 attendance '{feb6_raw}'"})
    if feb7_raw and not feb7_att:
        issues.append({"severity": "warning", "code": "INVALID_ATTENDANCE", "message": f"Invalid Feb 7 attendance '{feb7_raw}'"})

    normalized = {
        "row_number": row_num,
        "external_customer_id": ext_cid,
        "customer_name": cust_name,
        "mobile_number": norm_mobile,
        "customer_category": category,
        "source": src_val,
        "original_inviter_name": inviter_raw,
        "gold_weight": str(gold_val),
        "gold_weight_provided": gold_provided,
        "diamond_cts": str(diamond_val),
        "diamond_cts_provided": diamond_provided,
        "silver_weight": str(silver_val),
        "silver_weight_provided": silver_provided,
        "invitation_status": inv_status,
        "feb6_attendance": feb6_att,
        "feb6_slot": feb6_slot,
        "feb7_attendance": feb7_att,
        "feb7_slot": feb7_slot,
        "present_fields": present_fields,
    }
    return ext_cid, normalized, issues


def _normalize_employee_row(
    source: SheetSyncSource,
    row_num: int,
    raw_row: Dict[str, Any],
) -> Tuple[Optional[str], Dict[str, Any], List[Dict[str, Any]]]:
    mapping = source.column_mapping or {}
    emp_code = _normalize_cell_str(_mapped_value(raw_row, mapping, "employee_code"))
    emp_name = _normalize_cell_str(_mapped_value(raw_row, mapping, "employee_name"))
    branch_ref = _normalize_cell_str(_mapped_value(raw_row, mapping, "branch_code_or_name"))
    designation = _normalize_cell_str(_mapped_value(raw_row, mapping, "designation"))
    mobile_raw = _mapped_value(raw_row, mapping, "mobile_number")
    is_active = _parse_bool_flag(_mapped_value(raw_row, mapping, "is_active"), default=True)

    issues: List[Dict[str, Any]] = []
    if not emp_code:
        issues.append({"severity": "error", "code": "MISSING_EMP_CODE", "message": "Employee code is required"})
    if not emp_name or len(emp_name) < 2:
        issues.append({"severity": "error", "code": "MISSING_EMP_NAME", "message": "Employee name is required"})
    norm_mobile, mob_err = normalize_mobile(mobile_raw)
    if mob_err:
        issues.append({"severity": "warning", "code": "INVALID_MOBILE", "message": mob_err})
        norm_mobile = _normalize_cell_str(mobile_raw)

    normalized = {
        "row_number": row_num,
        "employee_code": emp_code,
        "employee_name": emp_name,
        "branch_ref": branch_ref,
        "designation": designation,
        "mobile_number": norm_mobile,
        "is_active": is_active,
    }
    return emp_code, normalized, issues


def _normalize_followup_row(
    source: SheetSyncSource,
    row_num: int,
    raw_row: Dict[str, Any],
) -> Tuple[Optional[str], Dict[str, Any], List[Dict[str, Any]]]:
    mapping = source.column_mapping or {}
    ext_cid = _normalize_cell_str(_mapped_value(raw_row, mapping, "external_customer_id"))
    ftype = _normalize_cell_str(_mapped_value(raw_row, mapping, "followup_type"))
    fdate = _parse_date_value(_mapped_value(raw_row, mapping, "followup_date"))
    emp_name = _normalize_cell_str(_mapped_value(raw_row, mapping, "employee_name"))
    resp = _normalize_cell_str(_mapped_value(raw_row, mapping, "response_status"))
    remarks = _normalize_cell_str(_mapped_value(raw_row, mapping, "remarks"))

    issues: List[Dict[str, Any]] = []
    if not ext_cid:
        issues.append({"severity": "error", "code": "MISSING_CUST_ID", "message": "Customer ID is required"})
    if not ftype:
        issues.append({"severity": "error", "code": "MISSING_FOLLOWUP_TYPE", "message": "Follow-up type is required"})
    if not fdate:
        issues.append({"severity": "error", "code": "INVALID_FOLLOWUP_DATE", "message": "Valid follow-up date is required"})
    if not resp:
        issues.append({"severity": "error", "code": "MISSING_RESPONSE", "message": "Response status is required"})

    bkey = f"{ext_cid}::{ftype}::{fdate.isoformat() if fdate else ''}" if ext_cid and ftype and fdate else None
    normalized = {
        "row_number": row_num,
        "external_customer_id": ext_cid,
        "followup_type": ftype,
        "followup_date": fdate.isoformat() if fdate else None,
        "employee_name": emp_name,
        "response_status": resp,
        "remarks": remarks,
    }
    return bkey, normalized, issues


def _normalize_purchase_row(
    source: SheetSyncSource,
    row_num: int,
    raw_row: Dict[str, Any],
) -> Tuple[Optional[str], Dict[str, Any], List[Dict[str, Any]]]:
    mapping = source.column_mapping or {}
    invoice_no = _normalize_cell_str(_mapped_value(raw_row, mapping, "invoice_number"))
    inv_date = _parse_date_value(_mapped_value(raw_row, mapping, "invoice_date"))
    branch_ref = _normalize_cell_str(_mapped_value(raw_row, mapping, "purchasing_branch"))
    ext_cid = _normalize_cell_str(_mapped_value(raw_row, mapping, "external_customer_id"))
    cust_name = _normalize_cell_str(_mapped_value(raw_row, mapping, "customer_name_raw"))
    mobile_raw = _mapped_value(raw_row, mapping, "mobile_number_raw")
    total_amt, t_err = parse_decimal(_mapped_value(raw_row, mapping, "total_amount"), "Total Amount")
    net_amt_raw = _mapped_value(raw_row, mapping, "net_amount")
    net_amt, n_err = parse_decimal(net_amt_raw if net_amt_raw not in (None, "") else total_amt, "Net Amount")
    gold_wt, g_err = parse_decimal(_mapped_value(raw_row, mapping, "gold_weight"), "Gold Weight")
    diamond_cts, d_err = parse_decimal(_mapped_value(raw_row, mapping, "diamond_cts"), "Diamond Cts")
    silver_wt, s_err = parse_decimal(_mapped_value(raw_row, mapping, "silver_weight"), "Silver Weight")

    issues: List[Dict[str, Any]] = []
    if not invoice_no:
        issues.append({"severity": "error", "code": "MISSING_INVOICE", "message": "Invoice number is required"})
    if not inv_date:
        issues.append({"severity": "error", "code": "INVALID_INVOICE_DATE", "message": "Valid invoice date is required"})
    if not branch_ref:
        issues.append({"severity": "error", "code": "MISSING_BRANCH", "message": "Purchasing branch is required"})
    if not ext_cid and not cust_name and not _normalize_cell_str(mobile_raw):
        issues.append({"severity": "error", "code": "MISSING_CUSTOMER", "message": "Customer ID, name, or mobile is required"})
    for code, err in [("AMOUNT_ERR", t_err), ("NET_ERR", n_err), ("GOLD_ERR", g_err), ("DIA_ERR", d_err), ("SIL_ERR", s_err)]:
        if err:
            issues.append({"severity": "error", "code": code, "message": err})

    norm_mobile, _ = normalize_mobile(mobile_raw)
    normalized = {
        "row_number": row_num,
        "invoice_number": invoice_no,
        "invoice_date": inv_date.isoformat() if inv_date else None,
        "purchasing_branch": branch_ref,
        "external_customer_id": ext_cid,
        "customer_name_raw": cust_name,
        "mobile_number_raw": norm_mobile or _normalize_cell_str(mobile_raw),
        "total_amount": str(total_amt),
        "net_amount": str(net_amt),
        "gold_weight": str(gold_wt),
        "diamond_cts": str(diamond_cts),
        "silver_weight": str(silver_wt),
    }
    return invoice_no, normalized, issues


def _normalize_row_for_source(
    source: SheetSyncSource,
    row_num: int,
    raw_row: Dict[str, Any],
    effective_mapping: Optional[Dict[str, Optional[str]]] = None,
) -> Tuple[Optional[str], Dict[str, Any], List[Dict[str, Any]]]:
    if source.entity_type == "guest_tracker":
        return _normalize_guest_tracker_row(source, row_num, raw_row, effective_mapping=effective_mapping)
    if source.entity_type == "employees":
        return _normalize_employee_row(source, row_num, raw_row)
    if source.entity_type == "followups":
        return _normalize_followup_row(source, row_num, raw_row)
    if source.entity_type == "purchases":
        return _normalize_purchase_row(source, row_num, raw_row)
    # custom fallback: track first non-empty mapped key or row number
    bkey = _normalize_cell_str(raw_row.get("business_key")) or f"row:{row_num}"
    return bkey, {"row_number": row_num, **{str(k): _normalize_cell_str(v) for k, v in raw_row.items()}}, []


def _resolve_target_event_id(db: Session, source: SheetSyncSource) -> int:
    if source.event_id:
        return source.event_id
    ev = db.execute(select(Event).order_by(Event.id.desc()).limit(1)).scalar_one_or_none()
    if not ev:
        raise BadRequestException("No event is configured in the database")
    return ev.id


def _extract_section_b_rows_from_values(
    source: SheetSyncSource,
    values: List[List[Any]],
) -> Tuple[List[Dict[str, str]], List[Tuple[int, Dict[str, Any]]]]:
    cols = _extract_sheet_columns(values, source.header_row_index)
    if not cols and source.header_row_index <= len(values):
        header_row = values[source.header_row_index - 1]
        cols = [
            {
                "column_letter": _col_letter(i),
                "column_index": i,
                "header": str(v).strip(),
                "key": f"{_col_letter(i)}::{str(v).strip()}",
            }
            for i, v in enumerate(header_row, start=1)
            if _normalize_cell_str(v)
        ]
    rows: List[Tuple[int, Dict[str, Any]]] = []
    start = max(source.data_start_row, source.header_row_index + 1)
    for r_idx in range(start, len(values) + 1):
        rdict = _row_dict_from_grid(values[r_idx - 1], cols)
        if any(_normalize_cell_str(v) is not None for v in rdict.values()):
            rows.append((r_idx, rdict))
    return cols, rows


@dataclass(frozen=True)
class _SourceSyncSpec:
    """Lightweight detached source config so DB transactions close before Google API calls."""

    id: int
    event_id: Optional[int]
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


def _spec_from_source(source: SheetSyncSource) -> _SourceSyncSpec:
    return _SourceSyncSpec(
        id=source.id,
        event_id=source.event_id,
        spreadsheet_id=source.spreadsheet_id,
        worksheet_name=source.worksheet_name,
        entity_type=source.entity_type,
        header_row_index=source.header_row_index,
        data_start_row=source.data_start_row,
        column_mapping=dict(source.column_mapping or {}),
        sync_enabled=bool(source.sync_enabled),
        initial_sync_approved=bool(source.initial_sync_approved),
        conflict_policy=source.conflict_policy,
        deletion_policy=source.deletion_policy,
    )


_SOURCE_SYNC_LOCKS_GUARD = threading.Lock()
_SOURCE_SYNC_LOCKS: Dict[int, threading.Lock] = {}
_SOURCE_ADVISORY_LOCK_BASE = 88420000


def _get_source_thread_lock(source_id: int) -> threading.Lock:
    with _SOURCE_SYNC_LOCKS_GUARD:
        lock = _SOURCE_SYNC_LOCKS.get(source_id)
        if lock is None:
            lock = threading.Lock()
            _SOURCE_SYNC_LOCKS[source_id] = lock
        return lock


def _release_idle_read_tx(db: Session) -> None:
    """Close any clean read-only SQLAlchemy transaction before making external Google HTTP requests."""
    if db.in_transaction() and not (db.new or db.dirty or db.deleted):
        db.commit()


@contextmanager
def _source_sync_guard(db: Session, source_id: int, timeout_seconds: float = 60.0):
    """
    Serialize fetch + apply cycles per sync source without keeping a DB transaction open during external I/O.
    Uses an in-process per-source lock plus a non-transactional PostgreSQL session advisory lock.
    """
    thread_lock = _get_source_thread_lock(source_id)
    deadline = time.monotonic() + timeout_seconds
    if not thread_lock.acquire(timeout=timeout_seconds):
        raise ConflictException(f"Synchronization already in progress for source {source_id}.")

    pg_lock_conn = None
    pg_lock_id = _SOURCE_ADVISORY_LOCK_BASE + int(source_id)
    try:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            engine = bind.engine if hasattr(bind, "engine") else bind
            while True:
                conn = engine.connect()
                try:
                    acquired_pg = bool(
                        conn.execute(text("SELECT pg_try_advisory_lock(:lid)"), {"lid": pg_lock_id}).scalar()
                    )
                    conn.commit()  # Session-level advisory lock persists after commit with zero open tx
                    if acquired_pg:
                        pg_lock_conn = conn
                        break
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    raise
                conn.close()
                if time.monotonic() >= deadline:
                    raise ConflictException(f"Timed out waiting for PostgreSQL sync lock on source {source_id}.")
                time.sleep(0.1)
        yield
    finally:
        if pg_lock_conn is not None:
            try:
                pg_lock_conn.execute(text("SELECT pg_advisory_unlock(:lid)"), {"lid": pg_lock_id})
                pg_lock_conn.commit()
            except Exception:
                pass
            finally:
                try:
                    pg_lock_conn.close()
                except Exception:
                    pass
        thread_lock.release()


def _fetch_snapshot_bundle(
    source: SheetSyncSource | _SourceSyncSpec,
    client: SheetsClientProtocol,
) -> Dict[str, Any]:
    """Fetch complete used worksheet snapshot (UNFORMATTED_VALUE, FORMATTED_VALUE, FORMULA)."""
    if hasattr(client, "get_sheet_snapshot"):
        bundle = client.get_sheet_snapshot(source.spreadsheet_id, source.worksheet_name)
        col_validations = bundle.get("column_validations") or {}
        if not col_validations and hasattr(client, "get_worksheet_validations"):
            start_r = max(1, int(getattr(source, "data_start_row", 24) or 24))
            try:
                col_validations = client.get_worksheet_validations(
                    source.spreadsheet_id,
                    source.worksheet_name,
                    sample_start_row=start_r,
                    sample_end_row=start_r + 2,
                )
            except Exception:
                col_validations = {}
        return {
            "spreadsheet_id": bundle.get("spreadsheet_id") or source.spreadsheet_id,
            "spreadsheet_title": bundle.get("spreadsheet_title"),
            "worksheet_name": bundle.get("worksheet_name") or source.worksheet_name,
            "used_range": bundle.get("used_range"),
            "unformatted_values": bundle.get("unformatted_values") or [],
            "formatted_values": bundle.get("formatted_values") or bundle.get("unformatted_values") or [],
            "formula_values": bundle.get("formula_values") or [],
            "column_validations": col_validations,
        }

    values = client.get_sheet_values(source.spreadsheet_id, source.worksheet_name)
    title = None
    try:
        meta = client.get_spreadsheet_metadata(source.spreadsheet_id)
        title = meta.get("title")
    except Exception:
        title = None
    return {
        "spreadsheet_id": source.spreadsheet_id,
        "spreadsheet_title": title,
        "worksheet_name": source.worksheet_name,
        "used_range": None,
        "unformatted_values": values,
        "formatted_values": values,
        "formula_values": [],
    }


def _load_full_sheet_rows(
    source: SheetSyncSource | _SourceSyncSpec,
    client: SheetsClientProtocol,
) -> Tuple[List[Dict[str, str]], List[Tuple[int, Dict[str, Any]]]]:
    values = client.get_sheet_values(source.spreadsheet_id, source.worksheet_name)
    return _extract_section_b_rows_from_values(source, values)


_DECIMAL_TEXT_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_SHEET_ERROR_PREFIXES = ("#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#ERROR!")


def _parse_decimal_or_none(raw_val: Any) -> Optional[Decimal]:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, Decimal):
        return raw_val if raw_val.is_finite() else None
    if isinstance(raw_val, (int, float)):
        try:
            d = Decimal(str(raw_val))
            return d if d.is_finite() else None
        except (InvalidOperation, ValueError):
            return None
    if isinstance(raw_val, str):
        s = raw_val.strip()
        if not s or any(s.upper().startswith(err) for err in _SHEET_ERROR_PREFIXES):
            return None
        cleaned = s.replace(",", "").replace("₹", "").strip()
        if not _DECIMAL_TEXT_RE.match(cleaned):
            return None
        try:
            d = Decimal(cleaned)
            return d if d.is_finite() else None
        except (InvalidOperation, ValueError):
            return None
    return None


def _decimal_to_json_number(d: Decimal) -> int | float:
    if d == d.to_integral_value():
        return int(d)
    return float(d)


def _cell_is_present(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return val.strip() != ""
    return True


def _extract_cell_descriptor(
    u_val: Any,
    f_val: Any,
    fm_val: Any,
    *,
    expect_numeric: bool = False,
) -> Dict[str, Any]:
    """Normalize UNFORMATTED_VALUE + FORMATTED_VALUE + FORMULA while distinguishing cleared vs explicit 0."""
    formula_str = fm_val.strip() if isinstance(fm_val, str) and fm_val.strip().startswith("=") else None
    u_present = _cell_is_present(u_val)
    f_present = _cell_is_present(f_val)

    if not u_present and not f_present:
        return {
            "is_empty": formula_str is None,
            "value": None,
            "evaluated_value": None,
            "display_value": None,
            "numeric_value": None,
            "formula": formula_str,
            "value_type": "formula" if formula_str else "blank",
        }

    raw_str = str(u_val).strip() if u_present else str(f_val).strip()
    if any(raw_str.upper().startswith(err) for err in _SHEET_ERROR_PREFIXES):
        disp = str(f_val).strip() if f_present else raw_str
        return {
            "is_empty": False,
            "value": raw_str,
            "evaluated_value": raw_str,
            "display_value": disp,
            "numeric_value": None,
            "formula": formula_str,
            "value_type": "error",
        }

    if isinstance(u_val, bool):
        disp = str(f_val).strip() if f_present else ("TRUE" if u_val else "FALSE")
        return {
            "is_empty": False,
            "value": u_val,
            "evaluated_value": "true" if u_val else "false",
            "display_value": disp,
            "numeric_value": None,
            "formula": formula_str,
            "value_type": "formula" if formula_str else "boolean",
        }

    num_dec: Optional[Decimal] = None
    if isinstance(u_val, (int, float, Decimal)) and not isinstance(u_val, bool):
        num_dec = _parse_decimal_or_none(u_val)
    elif expect_numeric:
        num_dec = _parse_decimal_or_none(u_val if u_present else f_val)

    if num_dec is not None:
        json_num = _decimal_to_json_number(num_dec)
        disp = str(f_val).strip() if f_present else str(json_num)
        return {
            "is_empty": False,
            "value": json_num,
            "evaluated_value": str(json_num),
            "display_value": disp,
            "numeric_value": num_dec,
            "formula": formula_str,
            "value_type": "formula" if formula_str else "number",
        }

    text_val = raw_str
    disp = str(f_val).strip() if f_present else text_val
    return {
        "is_empty": False,
        "value": text_val,
        "evaluated_value": text_val,
        "display_value": disp,
        "numeric_value": None,
        "formula": formula_str,
        "value_type": "formula" if formula_str else "text",
    }


def _classify_section_a_header(header_text: str, col_idx: int) -> str:
    norm = re.sub(r"\s+", " ", header_text.strip().lower())
    if norm in {"source", "branch", "source / branch"}:
        return "source"
    if "target" in norm:
        return "invite_target"
    if "personal" in norm:
        return "personal_invitation"
    if "confirmed" in norm:
        return "confirmed_customers"
    if "gold" in norm:
        return "gold_weight"
    if "diamond" in norm:
        return "diamond_cts"
    slug = re.sub(r"[^a-z0-9]+", "_", norm).strip("_")
    return slug or f"col_{col_idx}"


def _grid_val(grid: List[List[Any]], r_idx_0: int, c_idx_0: int) -> Any:
    if r_idx_0 < 0 or r_idx_0 >= len(grid):
        return None
    row = grid[r_idx_0]
    if c_idx_0 < 0 or c_idx_0 >= len(row):
        return None
    return row[c_idx_0]


def _parse_section_a_from_grids(
    unformatted_values: List[List[Any]],
    formatted_values: List[List[Any]],
    formula_values: List[List[Any]],
    header_row_index: int,
) -> Dict[str, Any]:
    """Dynamically detect and extract Section A summary block (Invite progress by source) above Section B."""
    upper_limit = min(max(1, header_row_index - 1), max(len(unformatted_values), len(formatted_values)))
    detected_header_row: Optional[int] = None
    columns: List[Dict[str, Any]] = []

    for r_num in range(1, upper_limit + 1):
        u_row = unformatted_values[r_num - 1] if r_num - 1 < len(unformatted_values) else []
        f_row = formatted_values[r_num - 1] if r_num - 1 < len(formatted_values) else []
        width = max(len(u_row), len(f_row))
        non_empty: List[Tuple[int, str]] = []
        for c_num in range(1, width + 1):
            raw = _grid_val(formatted_values, r_num - 1, c_num - 1)
            if not _cell_is_present(raw):
                raw = _grid_val(unformatted_values, r_num - 1, c_num - 1)
            text = _normalize_cell_str(raw)
            if text:
                non_empty.append((c_num, text))
        if len(non_empty) < 2:
            continue
        labels_lower = [re.sub(r"\s+", " ", txt.lower()) for _, txt in non_empty]
        has_source = any(lbl in {"source", "branch", "source / branch"} for lbl in labels_lower)
        has_metric = any(
            any(k in lbl for k in ("target", "personal", "confirmed", "gold", "diamond"))
            for lbl in labels_lower
        )
        if has_source and has_metric:
            detected_header_row = r_num
            used_keys: set[str] = set()
            for c_num, label in non_empty:
                key = _classify_section_a_header(label, c_num)
                if key in used_keys:
                    key = f"{key}_{c_num}"
                used_keys.add(key)
                columns.append(
                    {
                        "key": key,
                        "label": re.sub(r"\s+", " ", label).strip(),
                        "col_index": c_num,
                        "col_letter": _col_letter(c_num),
                    }
                )
            break

    if not detected_header_row or not columns:
        return {
            "present": False,
            "title": None,
            "header_row": None,
            "end_row": None,
            "columns": [],
            "rows": [],
            "totals": None,
        }

    title: Optional[str] = None
    sheet_banners: List[str] = []
    # Scan upward from closest row above Section A headers (e.g. Row 5 "Invite progress by source")
    for t_row in range(detected_header_row - 1, max(0, detected_header_row - 5), -1):
        row_vals = formatted_values[t_row - 1] if t_row - 1 < len(formatted_values) else []
        for raw in row_vals:
            txt = _normalize_cell_str(raw)
            if txt:
                if title is None:
                    title = txt
                else:
                    sheet_banners.insert(0, txt)
                break

    rows_out: List[Dict[str, Any]] = []
    totals_out: Optional[Dict[str, Any]] = None
    end_row = detected_header_row

    for r_num in range(detected_header_row + 1, upper_limit + 1):
        # Stop if Section B title banner appears before header_row_index
        row_texts = [
            _normalize_cell_str(_grid_val(formatted_values, r_num - 1, c - 1))
            or _normalize_cell_str(_grid_val(unformatted_values, r_num - 1, c - 1))
            for c in range(1, max([col["col_index"] for col in columns]) + 1)
        ]
        if any(t and re.sub(r"\s+", " ", t.lower()) in {"customers list", "customer list"} for t in row_texts):
            break

        cells_by_key: Dict[str, Dict[str, Any]] = {}
        any_non_blank = False
        for col in columns:
            c_idx_0 = col["col_index"] - 1
            u_val = _grid_val(unformatted_values, r_num - 1, c_idx_0)
            f_val = _grid_val(formatted_values, r_num - 1, c_idx_0)
            fm_val = _grid_val(formula_values, r_num - 1, c_idx_0)
            desc = _extract_cell_descriptor(
                u_val,
                f_val,
                fm_val,
                expect_numeric=(col["key"] != "source"),
            )
            if not desc["is_empty"]:
                any_non_blank = True
            cells_by_key[col["key"]] = {
                "coordinate": f"{col['col_letter']}{r_num}",
                "value": desc["value"],
                "display_value": desc["display_value"],
                "formula": desc["formula"],
                "value_type": desc["value_type"],
            }

        if not any_non_blank:
            if totals_out is not None:
                break
            continue

        src_cell = cells_by_key.get("source") or {}
        source_label = _normalize_cell_str(src_cell.get("value"))
        if not source_label:
            # Skip label-less orphan blank divider rows unless there are numeric metrics
            continue

        is_total = re.sub(r"\s+", " ", source_label.lower()) in {"total", "grand total"}
        row_obj: Dict[str, Any] = {
            "row_number": r_num,
            "source": source_label,
            "canonical_source": "Total" if is_total else _normalize_source(source_label),
            "is_total_row": is_total,
            "invite_target": (cells_by_key.get("invite_target") or {}).get("value"),
            "personal_invitation": (cells_by_key.get("personal_invitation") or {}).get("value"),
            "confirmed_customers": (cells_by_key.get("confirmed_customers") or {}).get("value"),
            "gold_weight": (cells_by_key.get("gold_weight") or {}).get("value"),
            "diamond_cts": (cells_by_key.get("diamond_cts") or {}).get("value"),
            "cells": cells_by_key,
        }
        end_row = r_num
        if is_total:
            totals_out = row_obj
        else:
            rows_out.append(row_obj)

    return {
        "present": True,
        "title": title,
        "sheet_banners": sheet_banners,
        "header_row": detected_header_row,
        "end_row": end_row,
        "columns": columns,
        "rows": rows_out,
        "totals": totals_out,
    }


def _build_full_snapshot_artifacts(
    source: SheetSyncSource | _SourceSyncSpec,
    snapshot_bundle: Dict[str, Any],
    *,
    previous_content_hash: Optional[str] = None,
) -> Dict[str, Any]:
    unformatted_values: List[List[Any]] = snapshot_bundle.get("unformatted_values") or []
    formatted_values: List[List[Any]] = snapshot_bundle.get("formatted_values") or unformatted_values
    formula_values: List[List[Any]] = snapshot_bundle.get("formula_values") or []

    # Trim trailing completely empty rows and columns so formatting-only areas are never imported
    max_raw_rows = max(len(unformatted_values), len(formatted_values), len(formula_values))
    max_used_row = 0
    max_used_col = 0
    for r_num in range(1, max_raw_rows + 1):
        u_row = unformatted_values[r_num - 1] if r_num - 1 < len(unformatted_values) else []
        f_row = formatted_values[r_num - 1] if r_num - 1 < len(formatted_values) else []
        fm_row = formula_values[r_num - 1] if r_num - 1 < len(formula_values) else []
        row_width = max(len(u_row), len(f_row), len(fm_row))
        for c_num in range(1, row_width + 1):
            u_val = u_row[c_num - 1] if c_num - 1 < len(u_row) else None
            f_val = f_row[c_num - 1] if c_num - 1 < len(f_row) else None
            fm_val = fm_row[c_num - 1] if c_num - 1 < len(fm_row) else None
            if _cell_is_present(u_val) or _cell_is_present(f_val) or _cell_is_present(fm_val):
                max_used_row = max(max_used_row, r_num)
                max_used_col = max(max_used_col, c_num)

    section_a_payload = _parse_section_a_from_grids(
        unformatted_values,
        formatted_values,
        formula_values,
        source.header_row_index,
    )
    sa_rows_set: set[int] = set()
    if section_a_payload.get("present"):
        sa_start = max(1, int(section_a_payload["header_row"]) - 3)
        sa_end = int(section_a_payload.get("end_row") or section_a_payload["header_row"])
        sa_rows_set = set(range(sa_start, sa_end + 1))

    cols_b, rows_b = _extract_section_b_rows_from_values(source, unformatted_values)
    section_b_title: Optional[str] = None
    for b_t_row in range(max(1, source.header_row_index - 1), max(0, source.header_row_index - 3), -1):
        row_vals = formatted_values[b_t_row - 1] if b_t_row - 1 < len(formatted_values) else []
        for raw in row_vals:
            txt = _normalize_cell_str(raw)
            if txt:
                section_b_title = txt
                break
        if section_b_title:
            break

    section_b_meta: Dict[str, Any] = {
        "title": section_b_title,
        "header_row": source.header_row_index,
        "data_start_row": source.data_start_row,
        "columns": cols_b,
        "non_empty_row_count": len(rows_b),
    }
    column_validations = snapshot_bundle.get("column_validations") or {}
    if column_validations:
        section_b_meta["column_validations"] = column_validations

    # Stream canonical SHA-256 directly without buffering a duplicate hash_rows tuple list or huge JSON blob
    hasher = hashlib.sha256()
    hasher.update(b'{"cells": [')
    populated_cell_count = 0
    for r_num in range(1, max_used_row + 1):
        for c_num in range(1, max_used_col + 1):
            u_val = _grid_val(unformatted_values, r_num - 1, c_num - 1)
            f_val = _grid_val(formatted_values, r_num - 1, c_num - 1)
            fm_val = _grid_val(formula_values, r_num - 1, c_num - 1)
            desc = _extract_cell_descriptor(u_val, f_val, fm_val, expect_numeric=False)
            if desc["is_empty"]:
                continue
            if populated_cell_count > 0:
                hasher.update(b", ")
            hasher.update(
                json.dumps(
                    [r_num, c_num, desc["evaluated_value"], desc["display_value"], desc["formula"], desc["value_type"]],
                    default=str,
                ).encode("utf-8")
            )
            populated_cell_count += 1

    meta_tail = json.dumps(
        {
            "column_count": max_used_col,
            "row_count": max_used_row,
            "section_a": section_a_payload,
            "section_b_meta": section_b_meta,
        },
        sort_keys=True,
        default=str,
    )
    hasher.update(b"], " + meta_tail[1:].encode("utf-8"))
    content_hash = hasher.hexdigest()

    used_range = snapshot_bundle.get("used_range")
    if not used_range and max_used_row > 0 and max_used_col > 0:
        used_range = f"'{source.worksheet_name}'!A1:{_col_letter(max_used_col)}{max_used_row}"

    if previous_content_hash is not None and content_hash == previous_content_hash:
        return {
            "spreadsheet_title": snapshot_bundle.get("spreadsheet_title"),
            "worksheet_name": source.worksheet_name,
            "used_range": used_range,
            "row_count": max_used_row,
            "column_count": max_used_col,
            "populated_cell_count": populated_cell_count,
            "content_hash": content_hash,
            "section_a_payload": section_a_payload,
            "section_b_meta": section_b_meta,
            "cells_data": [],
        }

    cells_data: List[Dict[str, Any]] = []
    for r_num in range(1, max_used_row + 1):
        section_name = (
            "section_a"
            if r_num in sa_rows_set
            else (
                "section_b_header"
                if r_num == source.header_row_index
                else ("section_b_data" if r_num >= source.data_start_row else "other")
            )
        )
        for c_num in range(1, max_used_col + 1):
            u_val = _grid_val(unformatted_values, r_num - 1, c_num - 1)
            f_val = _grid_val(formatted_values, r_num - 1, c_num - 1)
            fm_val = _grid_val(formula_values, r_num - 1, c_num - 1)
            desc = _extract_cell_descriptor(u_val, f_val, fm_val, expect_numeric=False)
            if desc["is_empty"]:
                continue
            col_ltr = _col_letter(c_num)
            coord = f"{col_ltr}{r_num}"
            cells_data.append(
                {
                    "row_number": r_num,
                    "col_index": c_num,
                    "col_letter": col_ltr,
                    "coordinate": coord,
                    "section": section_name,
                    "evaluated_value": desc["evaluated_value"],
                    "display_value": desc["display_value"],
                    "numeric_value": desc["numeric_value"],
                    "formula": desc["formula"],
                    "value_type": desc["value_type"],
                }
            )

    return {
        "spreadsheet_title": snapshot_bundle.get("spreadsheet_title"),
        "worksheet_name": source.worksheet_name,
        "used_range": used_range,
        "row_count": max_used_row,
        "column_count": max_used_col,
        "populated_cell_count": len(cells_data),
        "content_hash": content_hash,
        "section_a_payload": section_a_payload,
        "section_b_meta": section_b_meta,
        "cells_data": cells_data,
    }


def _sync_section_a_targets_to_event(
    db: Session,
    *,
    event_id: Optional[int],
    section_a_payload: Dict[str, Any],
) -> None:
    if not event_id or not section_a_payload.get("present"):
        return
    existing_targets = {
        t.source_name: t
        for t in db.execute(select(EventSourceTarget).where(EventSourceTarget.event_id == event_id)).scalars().all()
    }
    for row in section_a_payload.get("rows") or []:
        canon = row.get("canonical_source") or row.get("source")
        raw_target = row.get("invite_target")
        if not canon or raw_target is None:
            continue
        target_dec = _parse_decimal_or_none(raw_target)
        if target_dec is None or target_dec < 0:
            continue
        target_int = int(target_dec)
        rec = existing_targets.get(canon)
        if rec is None:
            rec = EventSourceTarget(event_id=event_id, source_name=canon, invite_target=target_int)
            db.add(rec)
            existing_targets[canon] = rec
        elif rec.invite_target != target_int:
            rec.invite_target = target_int


def _persist_full_worksheet_snapshot(
    db: Session,
    *,
    source: SheetSyncSource,
    run: SheetSyncRun,
    event_id: Optional[int],
    snapshot_bundle: Dict[str, Any],
    now_ts: datetime,
) -> Dict[str, Any]:
    current_snap = (
        db.get(SheetSnapshot, source.current_published_snapshot_id)
        if source.current_published_snapshot_id
        else None
    )
    prev_hash = (
        current_snap.content_hash
        if (current_snap is not None and current_snap.status == "published")
        else None
    )
    artifacts = _build_full_snapshot_artifacts(
        source,
        snapshot_bundle,
        previous_content_hash=prev_hash,
    )
    if (
        current_snap is not None
        and current_snap.status == "published"
        and current_snap.content_hash == artifacts["content_hash"]
    ):
        _sync_section_a_targets_to_event(
            db, event_id=event_id, section_a_payload=artifacts["section_a_payload"]
        )
        return {
            "snapshot_id": current_snap.id,
            "snapshot_revision": current_snap.revision_number,
            "snapshot_changed": False,
            "populated_cell_count": artifacts["populated_cell_count"],
        }

    # Always derive next revision cleanly beyond any persisted revision rows for this source
    max_rev = db.execute(
        select(func.coalesce(func.max(SheetSnapshot.revision_number), 0)).where(
            SheetSnapshot.sync_source_id == source.id
        )
    ).scalar_one()
    next_rev = max(int(source.snapshot_revision or 0), int(max_rev or 0)) + 1

    prev_published = db.execute(
        select(SheetSnapshot).where(
            SheetSnapshot.sync_source_id == source.id,
            SheetSnapshot.status == "published",
        )
    ).scalars().all()
    for prev in prev_published:
        prev.status = "superseded"

    snapshot = SheetSnapshot(
        sync_source_id=source.id,
        sync_run_id=run.id,
        revision_number=next_rev,
        status="published",
        spreadsheet_title=artifacts["spreadsheet_title"],
        worksheet_name=artifacts["worksheet_name"],
        used_range=artifacts["used_range"],
        row_count=artifacts["row_count"],
        column_count=artifacts["column_count"],
        populated_cell_count=artifacts["populated_cell_count"],
        content_hash=artifacts["content_hash"],
        section_a_payload=artifacts["section_a_payload"],
        section_b_meta=artifacts["section_b_meta"],
        captured_at=now_ts,
    )
    db.add(snapshot)
    db.flush()

    cells_data = artifacts["cells_data"]
    if cells_data:
        chunk_size = 1000
        for offset in range(0, len(cells_data), chunk_size):
            batch = [
                {
                    "snapshot_id": snapshot.id,
                    "sync_source_id": source.id,
                    **cell,
                }
                for cell in cells_data[offset : offset + chunk_size]
            ]
            db.execute(insert(SheetSnapshotCell), batch)
        cells_data.clear()
        db.flush()

    source.current_published_snapshot_id = snapshot.id
    source.snapshot_revision = next_rev

    _sync_section_a_targets_to_event(
        db, event_id=event_id, section_a_payload=artifacts["section_a_payload"]
    )

    # Prune superseded cell rows older than the latest 5 snapshots while keeping snapshot header history
    recent_snapshot_ids = list(
        db.execute(
            select(SheetSnapshot.id)
            .where(SheetSnapshot.sync_source_id == source.id)
            .order_by(SheetSnapshot.revision_number.desc())
            .limit(5)
        ).scalars().all()
    )
    if recent_snapshot_ids:
        db.execute(
            delete(SheetSnapshotCell).where(
                SheetSnapshotCell.sync_source_id == source.id,
                SheetSnapshotCell.snapshot_id.notin_(recent_snapshot_ids),
            )
        )

    return {
        "snapshot_id": snapshot.id,
        "snapshot_revision": next_rev,
        "snapshot_changed": True,
        "populated_cell_count": artifacts["populated_cell_count"],
    }


def _entity_db_count(db: Session, source: SheetSyncSource) -> int:
    if source.entity_type == "guest_tracker":
        return db.execute(select(func.count(Customer.id)).where(Customer.is_active.is_(True))).scalar_one()
    if source.entity_type == "employees":
        return db.execute(select(func.count(Employee.id)).where(Employee.is_active.is_(True))).scalar_one()
    if source.entity_type == "followups":
        return db.execute(select(func.count(Followup.id))).scalar_one()
    if source.entity_type == "purchases":
        return db.execute(select(func.count(Purchase.id))).scalar_one()
    return db.execute(
        select(func.count(SheetRowState.id)).where(
            SheetRowState.sync_source_id == source.id,
            SheetRowState.sync_status == "active",
        )
    ).scalar_one()


def preview_initial_sync(
    db: Session,
    *,
    source_id: int,
    user_id: int,
    client: Optional[SheetsClientProtocol] = None,
) -> SheetSyncRun:
    """Inspect connected worksheet, validate rows, check existing DB state, and stage initial approval preview."""
    with _source_sync_guard(db, source_id):
        source = db.get(SheetSyncSource, source_id)
        if not source:
            raise NotFoundException("SheetSyncSource", source_id)

        spec = _spec_from_source(source)
        _release_idle_read_tx(db)

        sheets_client = client or get_google_sheets_client()
        _, sheet_rows = _load_full_sheet_rows(spec, sheets_client)

        source = db.get(SheetSyncSource, source_id)
        if not source:
            raise NotFoundException("SheetSyncSource", source_id)

    existing_states = {
        s.business_key: s
        for s in db.execute(select(SheetRowState).where(SheetRowState.sync_source_id == source.id)).scalars().all()
    }

    seen_keys: set[str] = set()
    to_insert = 0
    to_update = 0
    unchanged = 0
    skipped_conflict = 0
    failed = 0
    preview_rows: List[Dict[str, Any]] = []

    for r_num, raw_dict in sheet_rows:
        bkey, normalized, issues = _normalize_row_for_source(source, r_num, raw_dict)
        errors = [i for i in issues if i["severity"] == "error"]
        warnings = [i for i in issues if i["severity"] != "error"]

        if bkey and bkey in seen_keys:
            errors.append({"severity": "error", "code": "DUPLICATE_IN_SHEET", "message": f"Duplicate key '{bkey}' in sheet"})
        if bkey:
            seen_keys.add(bkey)

        row_hash = _compute_row_hash({k: v for k, v in normalized.items() if k != "row_number"})
        proposed = "insert"
        if errors or not bkey:
            proposed = "error"
            failed += 1
        else:
            st = existing_states.get(bkey)
            exists_in_db = st is not None
            if not exists_in_db and source.entity_type == "guest_tracker":
                exists_in_db = (
                    db.execute(select(Customer.id).where(Customer.external_customer_id == bkey)).scalar_one_or_none()
                    is not None
                )
            elif not exists_in_db and source.entity_type == "employees":
                exists_in_db = (
                    db.execute(select(Employee.id).where(Employee.employee_code == bkey)).scalar_one_or_none() is not None
                )
            elif not exists_in_db and source.entity_type == "purchases":
                exists_in_db = (
                    db.execute(select(Purchase.id).where(Purchase.invoice_number == bkey)).scalar_one_or_none() is not None
                )

            if st and st.row_content_hash == row_hash and st.sync_status == "active":
                proposed = "unchanged"
                unchanged += 1
            elif st and st.manually_protected and source.conflict_policy == "preserve_manual" and source.entity_type != "guest_tracker":
                proposed = "conflict"
                skipped_conflict += 1
            elif exists_in_db:
                proposed = "update"
                to_update += 1
            else:
                proposed = "insert"
                to_insert += 1

        preview_rows.append({
            "row_number": r_num,
            "business_key": bkey,
            "proposed_action": proposed,
            "errors": errors,
            "warnings": warnings,
            "normalized": normalized,
        })

    to_deactivate = sum(
        1 for k, st in existing_states.items() if st.sync_status == "active" and k not in seen_keys
    )
    current_db_count = _entity_db_count(db, source)
    valid_sheet_rows = len(sheet_rows) - failed

    summary_payload = {
        "rows_scanned": len(sheet_rows),
        "valid_sheet_rows": valid_sheet_rows,
        "proposed_insert": to_insert,
        "proposed_update": to_update,
        "proposed_unchanged": unchanged,
        "proposed_soft_deactivate": to_deactivate,
        "proposed_conflict_skip": skipped_conflict,
        "validation_errors": failed,
        "current_db_count": current_db_count,
    }

    run = SheetSyncRun(
        sync_source_id=source.id,
        event_id=source.event_id,
        run_type="initial_preview",
        trigger_source="admin_ui",
        status="previewed",
        rows_scanned=len(sheet_rows),
        rows_inserted=to_insert,
        rows_updated=to_update,
        rows_unchanged=unchanged,
        rows_soft_deactivated=to_deactivate,
        rows_skipped_conflict=skipped_conflict,
        rows_failed=failed,
        preview_payload={"rows": preview_rows[:250]},
        summary_payload=summary_payload,
        triggered_by_user_id=user_id,
        completed_at=datetime.now(timezone.utc),
    )
    source.last_sync_status = "previewed"
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _apply_guest_tracker_row(
    db: Session,
    *,
    source: SheetSyncSource,
    event_id: int,
    normalized: Dict[str, Any],
    existing_state: Optional[SheetRowState],
    now_ts: datetime,
    clear_missing_fields: bool = False,
) -> Tuple[str, int, Optional[str]]:
    ext_cid = normalized["external_customer_id"]
    cust = db.execute(select(Customer).where(Customer.external_customer_id == ext_cid)).scalar_one_or_none()
    is_new_cust = cust is None
    # Google Sheets is the single source of truth for Guest Tracker: sheet always wins and clears stale values
    sheet_wins = True
    mapping = source.column_mapping or {}
    present_fields = normalized.get("present_fields") or {}

    def _can_clear(field_key: str) -> bool:
        return bool(clear_missing_fields or present_fields.get(field_key))

    if cust is None:
        cust = Customer(
            external_customer_id=ext_cid,
            customer_name=normalized["customer_name"],
            mobile_number=normalized["mobile_number"],
            customer_category=normalized["customer_category"],
            gold_weight=Decimal(normalized["gold_weight"]),
            diamond_cts=Decimal(normalized["diamond_cts"]),
            silver_weight=Decimal(normalized["silver_weight"]),
            is_active=True,
            sheet_sync_status="active",
            last_synced_at=now_ts,
        )
        db.add(cust)
        db.flush()
    else:
        cust.customer_name = normalized["customer_name"]
        if normalized["mobile_number"]:
            cust.mobile_number = normalized["mobile_number"]
        elif _can_clear("mobile_number") and sheet_wins and mapping.get("mobile_number"):
            cust.mobile_number = None
        if normalized["customer_category"]:
            cust.customer_category = normalized["customer_category"]
        elif _can_clear("customer_category") and sheet_wins and mapping.get("customer_category"):
            cust.customer_category = None
        if normalized.get("gold_weight_provided", True):
            cust.gold_weight = Decimal(normalized["gold_weight"])
        elif _can_clear("gold_weight") and sheet_wins and mapping.get("gold_weight"):
            cust.gold_weight = Decimal("0.000")
        if normalized.get("diamond_cts_provided", True):
            cust.diamond_cts = Decimal(normalized["diamond_cts"])
        elif _can_clear("diamond_cts") and sheet_wins and mapping.get("diamond_cts"):
            cust.diamond_cts = Decimal("0.000")
        if normalized.get("silver_weight_provided", True):
            cust.silver_weight = Decimal(normalized["silver_weight"])
        elif _can_clear("silver_weight") and sheet_wins and mapping.get("silver_weight"):
            cust.silver_weight = Decimal("0.000")
        cust.is_active = True
        cust.sheet_sync_status = "active"
        cust.last_synced_at = now_ts

    inv = db.execute(
        select(Invitation).where(Invitation.event_id == event_id, Invitation.customer_id == cust.id)
    ).scalar_one_or_none()

    match_res = match_employee_name(db, normalized.get("original_inviter_name"))
    matched_emp = match_res.employee if match_res.status == "matched" else None

    if inv is None:
        inv = Invitation(
            event_id=event_id,
            customer_id=cust.id,
            source=normalized["source"],
            inviting_employee_id=matched_emp.id if matched_emp else None,
            original_inviter_name=normalized.get("original_inviter_name"),
            inviting_branch_id=matched_emp.current_branch_id if matched_emp else None,
            invitation_status=normalized["invitation_status"],
            match_status=match_res.status,
            is_personal_invitation=True,
            is_active=True,
            last_synced_at=now_ts,
        )
        db.add(inv)
        db.flush()
    else:
        inv.source = normalized["source"]
        inv.is_active = True
        inv.last_synced_at = now_ts
        if normalized.get("invitation_status") and normalized["invitation_status"] != "No response":
            inv.invitation_status = normalized["invitation_status"]
        if sheet_wins:
            incoming_inviter = normalized.get("original_inviter_name")
            if incoming_inviter != inv.original_inviter_name:
                if incoming_inviter:
                    inv.original_inviter_name = incoming_inviter
                    inv.match_status = match_res.status
                    if matched_emp is not None:
                        inv.inviting_employee_id = matched_emp.id
                        inv.inviting_branch_id = matched_emp.current_branch_id
                    else:
                        inv.inviting_employee_id = None
                        inv.inviting_branch_id = None
                elif _can_clear("inviter_name") and mapping.get("inviter_name"):
                    inv.original_inviter_name = None
                    inv.inviting_employee_id = None
                    inv.inviting_branch_id = None
                    inv.match_status = "unmatched"
            elif inv.inviting_employee_id is None and matched_emp is not None:
                inv.inviting_employee_id = matched_emp.id
                inv.inviting_branch_id = matched_emp.current_branch_id
                inv.match_status = "matched"
        else:
            if inv.inviting_employee_id is None and matched_emp is not None:
                inv.inviting_employee_id = matched_emp.id
                inv.inviting_branch_id = matched_emp.current_branch_id
                inv.match_status = "matched"
            if not inv.original_inviter_name and normalized.get("original_inviter_name"):
                inv.original_inviter_name = normalized["original_inviter_name"]

    event = db.get(Event, event_id)
    d1 = event.start_date if event and event.start_date else date(2027, 2, 6)
    d2 = event.end_date if event and event.end_date else date(2027, 2, 7)
    for ev_date, att_key, slot_key in [
        (d1, "feb6_attendance", "feb6_slot"),
        (d2, "feb7_attendance", "feb7_slot"),
    ]:
        att_status = normalized.get(att_key)
        slot_val = normalized.get(slot_key)
        att_rec = db.execute(
            select(EventAttendance).where(EventAttendance.invitation_id == inv.id, EventAttendance.event_date == ev_date)
        ).scalar_one_or_none()
        if att_status:
            if att_rec is None:
                db.add(
                    EventAttendance(
                        invitation_id=inv.id,
                        event_date=ev_date,
                        attendance_status=att_status,
                        time_slot=slot_val,
                    )
                )
            else:
                att_rec.attendance_status = att_status
                if slot_val is not None:
                    att_rec.time_slot = slot_val
                elif _can_clear(slot_key) and sheet_wins and mapping.get(slot_key):
                    att_rec.time_slot = None
        elif _can_clear(att_key) and sheet_wins and att_rec is not None and mapping.get(att_key):
            db.delete(att_rec)

    return ("inserted" if is_new_cust else "updated"), cust.id, None


def _apply_employee_row(
    db: Session,
    *,
    source: SheetSyncSource,
    normalized: Dict[str, Any],
    existing_state: Optional[SheetRowState],
) -> Tuple[str, int, Optional[str]]:
    code = normalized["employee_code"]
    emp = db.execute(select(Employee).where(Employee.employee_code == code)).scalar_one_or_none()
    branch_id: Optional[int] = None
    if normalized.get("branch_ref"):
        ref = normalized["branch_ref"].strip()
        br = db.execute(
            select(Branch).where(
                (func.lower(Branch.branch_code) == ref.lower()) | (func.lower(Branch.branch_name) == ref.lower())
            )
        ).scalar_one_or_none()
        if not br:
            raise BadRequestException(f"Unknown branch '{ref}' for employee '{code}'")
        branch_id = br.id

    is_new = emp is None
    if emp is None:
        emp = Employee(
            employee_code=code,
            employee_name=normalized["employee_name"],
            normalized_name=normalize_employee_name(normalized["employee_name"]),
            current_branch_id=branch_id,
            designation=normalized.get("designation"),
            mobile_number=normalized.get("mobile_number"),
            is_active=normalized.get("is_active", True),
        )
        db.add(emp)
        db.flush()
        if branch_id:
            db.add(
                EmployeeBranchHistory(
                    employee_id=emp.id,
                    branch_id=branch_id,
                    effective_from=date.today(),
                    transfer_reason="Google Sheets initial assignment",
                )
            )
        return "inserted", emp.id, None

    if existing_state and existing_state.manually_protected and source.conflict_policy == "preserve_manual":
        return "conflict_skipped", emp.id, "Preserved manual DB edits per conflict_policy=preserve_manual"

    emp.employee_name = normalized["employee_name"]
    emp.normalized_name = normalize_employee_name(normalized["employee_name"])
    if normalized.get("designation"):
        emp.designation = normalized["designation"]
    if normalized.get("mobile_number"):
        emp.mobile_number = normalized["mobile_number"]
    emp.is_active = normalized.get("is_active", True)

    # Branch transfer updates current_branch_id and history WITHOUT touching historical Invitation/PurchaseAttribution!
    if branch_id is not None and emp.current_branch_id != branch_id:
        open_hist = db.execute(
            select(EmployeeBranchHistory).where(
                EmployeeBranchHistory.employee_id == emp.id,
                EmployeeBranchHistory.effective_to.is_(None),
            )
        ).scalar_one_or_none()
        if open_hist:
            open_hist.effective_to = date.today()
        db.add(
            EmployeeBranchHistory(
                employee_id=emp.id,
                branch_id=branch_id,
                effective_from=date.today(),
                transfer_reason="Synchronized branch update from Google Sheets",
            )
        )
        emp.current_branch_id = branch_id
    return ("inserted" if is_new else "updated"), emp.id, None


def _apply_followup_row(
    db: Session,
    *,
    source: SheetSyncSource,
    event_id: int,
    bkey: str,
    normalized: Dict[str, Any],
    existing_state: Optional[SheetRowState],
) -> Tuple[str, int, Optional[str]]:
    ext_cid = normalized["external_customer_id"]
    cust = db.execute(select(Customer).where(Customer.external_customer_id == ext_cid)).scalar_one_or_none()
    if not cust:
        raise BadRequestException(f"Customer '{ext_cid}' does not exist yet for follow-up")
    inv = db.execute(
        select(Invitation).where(Invitation.event_id == event_id, Invitation.customer_id == cust.id)
    ).scalar_one_or_none()
    if not inv:
        raise BadRequestException(f"No invitation for customer '{ext_cid}' in event {event_id}")

    ft_ref = normalized["followup_type"].strip().lower()
    ftype = db.execute(
        select(FollowupType).where(
            (func.lower(FollowupType.code) == ft_ref) | (func.lower(FollowupType.name) == ft_ref)
        )
    ).scalar_one_or_none()
    if not ftype:
        raise BadRequestException(f"Unknown follow-up type '{normalized['followup_type']}'")

    emp_id = None
    if normalized.get("employee_name"):
        res = match_employee_name(db, normalized["employee_name"])
        if res.status == "matched" and res.employee is not None:
            emp_id = res.employee.id

    fdate = date.fromisoformat(normalized["followup_date"])
    ext_hash = hashlib.sha256(bkey.encode("utf-8")).hexdigest()
    existing = db.execute(select(Followup).where(Followup.external_row_hash == ext_hash)).scalar_one_or_none()
    if existing is None:
        rec = Followup(
            invitation_id=inv.id,
            followup_type_id=ftype.id,
            followup_date=fdate,
            employee_id=emp_id,
            response_status=normalized["response_status"],
            remarks=normalized.get("remarks"),
            external_row_hash=ext_hash,
        )
        db.add(rec)
        db.flush()
        return "inserted", rec.id, None

    if existing_state and existing_state.manually_protected and source.conflict_policy == "preserve_manual":
        return "conflict_skipped", existing.id, "Preserved manual DB edits per conflict_policy=preserve_manual"

    existing.followup_type_id = ftype.id
    existing.followup_date = fdate
    if emp_id is not None:
        existing.employee_id = emp_id
    existing.response_status = normalized["response_status"]
    existing.remarks = normalized.get("remarks")
    return "updated", existing.id, None


def _apply_purchase_row(
    db: Session,
    *,
    source: SheetSyncSource,
    event_id: int,
    normalized: Dict[str, Any],
    existing_state: Optional[SheetRowState],
    user_id: Optional[int],
) -> Tuple[str, int, Optional[str]]:
    invoice_no = normalized["invoice_number"]
    existing = db.execute(select(Purchase).where(Purchase.invoice_number == invoice_no)).scalar_one_or_none()
    if existing is not None:
        if existing_state and existing_state.manually_protected and source.conflict_policy == "preserve_manual":
            return "conflict_skipped", existing.id, "Preserved manual DB/reconciliation edits per conflict_policy"
        # Preserve existing attribution, reconciliation, and adjustments; update only raw totals if policy permits
        if source.conflict_policy == "sheet_wins":
            existing.total_amount = Decimal(normalized["total_amount"])
            existing.net_amount = Decimal(normalized["net_amount"])
            existing.gold_weight = Decimal(normalized["gold_weight"])
            existing.diamond_cts = Decimal(normalized["diamond_cts"])
            existing.silver_weight = Decimal(normalized["silver_weight"])
            return "updated", existing.id, None
        return "conflict_skipped", existing.id, "Existing invoice preserved without overwriting resolved attribution"

    bref = normalized["purchasing_branch"].strip().lower()
    branch = db.execute(
        select(Branch).where((func.lower(Branch.branch_code) == bref) | (func.lower(Branch.branch_name) == bref))
    ).scalar_one_or_none()
    if not branch:
        raise BadRequestException(f"Unknown purchasing branch '{normalized['purchasing_branch']}'")

    cust = None
    if normalized.get("external_customer_id"):
        cust = db.execute(
            select(Customer).where(Customer.external_customer_id == normalized["external_customer_id"])
        ).scalar_one_or_none()

    payload = PurchaseCreate(
        event_id=event_id,
        invoice_number=invoice_no,
        invoice_date=date.fromisoformat(normalized["invoice_date"]),
        purchasing_branch_id=branch.id,
        customer_id=cust.id if cust else None,
        external_customer_id=normalized.get("external_customer_id"),
        customer_name_raw=normalized.get("customer_name_raw"),
        mobile_number_raw=normalized.get("mobile_number_raw"),
        total_amount=Decimal(normalized["total_amount"]),
        net_amount=Decimal(normalized["net_amount"]),
        gold_weight=Decimal(normalized["gold_weight"]),
        diamond_cts=Decimal(normalized["diamond_cts"]),
        silver_weight=Decimal(normalized["silver_weight"]),
    )
    created = create_purchase_record(db, payload=payload, user_id=user_id or 1)
    return "inserted", created.id, None


def _soft_deactivate_missing_rows(
    db: Session,
    *,
    source: SheetSyncSource,
    present_keys: set[str],
    run: SheetSyncRun,
    now_ts: datetime,
) -> int:
    if source.deletion_policy == "ignore":
        return 0
    active_states = db.execute(
        select(SheetRowState).where(
            SheetRowState.sync_source_id == source.id,
            SheetRowState.sync_status == "active",
        )
    ).scalars().all()
    deactivated = 0
    for state in active_states:
        if state.business_key in present_keys:
            continue
        if source.deletion_policy == "flag_reconciliation":
            state.sync_status = "reconciliation_pending"
            db.add(
                SheetSyncRowLog(
                    sync_run_id=run.id,
                    sync_source_id=source.id,
                    sheet_row_number=state.sheet_row_number,
                    business_key=state.business_key,
                    action="conflict_skipped",
                    severity="warning",
                    error_code="MISSING_IN_SHEET",
                    message="Row absent from latest Google Sheets snapshot; flagged for reconciliation.",
                    raw_row_payload={"business_key": state.business_key},
                )
            )
            deactivated += 1
            continue

        # soft_deactivate: NEVER physically delete historical customers/purchases/attributions/followups!
        state.sync_status = "soft_deactivated"
        state.last_seen_run_id = run.id
        state.last_synced_at = now_ts
        if source.entity_type == "guest_tracker" and state.entity_id:
            target_event_id = _resolve_target_event_id(db, source)
            inv = db.execute(
                select(Invitation).where(
                    Invitation.event_id == target_event_id,
                    Invitation.customer_id == state.entity_id,
                )
            ).scalar_one_or_none()
            if inv:
                inv.is_active = False
                inv.last_synced_at = now_ts
                db.flush()
            cust = db.get(Customer, state.entity_id)
            if cust:
                other_active = db.execute(
                    select(func.count(Invitation.id)).where(
                        Invitation.customer_id == cust.id,
                        Invitation.is_active.is_(True),
                    )
                ).scalar_one()
                cust.sheet_sync_status = "deactivated_from_sheet"
                cust.last_synced_at = now_ts
                if other_active == 0:
                    cust.is_active = False
        elif source.entity_type == "employees" and state.entity_id:
            emp = db.get(Employee, state.entity_id)
            if emp:
                emp.is_active = False
        db.add(
            SheetSyncRowLog(
                sync_run_id=run.id,
                sync_source_id=source.id,
                sheet_row_number=state.sheet_row_number,
                business_key=state.business_key,
                action="soft_deactivated",
                severity="info",
                error_code="SOFT_DEACTIVATED_FROM_SHEET",
                message="Row removed from Google Sheet; soft-deactivated while preserving audit & purchase history.",
                raw_row_payload={"business_key": state.business_key},
            )
        )
        deactivated += 1
    return deactivated


def _execute_rows_transaction(
    db: Session,
    *,
    source: SheetSyncSource,
    run_type: str,
    trigger_source: str,
    rows: List[Tuple[int, Dict[str, Any]]],
    idempotency_key: Optional[str] = None,
    user_id: Optional[int] = None,
    reconcile_missing: bool = False,
    snapshot_bundle: Optional[Dict[str, Any]] = None,
) -> SheetSyncRun:
    if idempotency_key:
        existing_run = db.execute(
            select(SheetSyncRun).where(
                SheetSyncRun.sync_source_id == source.id,
                SheetSyncRun.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing_run:
            return existing_run

    now_ts = datetime.now(timezone.utc)
    event_id = _resolve_target_event_id(db, source) if source.entity_type in {"guest_tracker", "followups", "purchases"} else source.event_id

    run = SheetSyncRun(
        sync_source_id=source.id,
        event_id=event_id,
        run_type=run_type,
        trigger_source=trigger_source,
        idempotency_key=idempotency_key,
        status="running",
        rows_scanned=len(rows),
        triggered_by_user_id=user_id,
        started_at=now_ts,
    )
    try:
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            db.execute(
                select(SheetSyncSource).where(SheetSyncSource.id == source.id).with_for_update()
            ).scalar_one()

        db.add(run)
        db.flush()

        existing_states = {
            s.business_key: s
            for s in db.execute(select(SheetRowState).where(SheetRowState.sync_source_id == source.id)).scalars().all()
        }

        effective_mapping = source.column_mapping or {}
        if snapshot_bundle is not None:
            u_vals = snapshot_bundle.get("unformatted_values") or []
            live_cols = _extract_sheet_columns(u_vals, source.header_row_index)
            if live_cols:
                effective_mapping = _resolve_effective_column_mapping(source.entity_type, effective_mapping, live_cols)
                if source.entity_type == "guest_tracker" and effective_mapping != (source.column_mapping or {}):
                    source.column_mapping = effective_mapping

        present_keys: set[str] = set()
        inserted = updated = unchanged = conflict_skipped = failed = 0

        for row_num, raw_dict in rows:
            bkey, normalized, issues = _normalize_row_for_source(source, row_num, raw_dict, effective_mapping=effective_mapping)
            errors = [i for i in issues if i["severity"] == "error"]
            if errors or not bkey:
                failed += 1
                msg = "; ".join(e["message"] for e in errors) or "Missing business key"
                db.add(
                    SheetSyncRowLog(
                        sync_run_id=run.id,
                        sync_source_id=source.id,
                        sheet_row_number=row_num,
                        business_key=bkey,
                        action="failed",
                        severity="error",
                        error_code=errors[0]["code"] if errors else "MISSING_KEY",
                        message=msg,
                        raw_row_payload={"row_number": row_num, "values": raw_dict},
                        retry_status="pending_retry",
                    )
                )
                continue

            if bkey in present_keys:
                conflict_skipped += 1
                db.add(
                    SheetSyncRowLog(
                        sync_run_id=run.id,
                        sync_source_id=source.id,
                        sheet_row_number=row_num,
                        business_key=bkey,
                        action="conflict_skipped",
                        severity="warning",
                        error_code="DUPLICATE_IN_SHEET",
                        message=f"Duplicate business key '{bkey}' in worksheet snapshot; preserved first occurrence.",
                        raw_row_payload={"row_number": row_num, "values": raw_dict},
                    )
                )
                continue

            present_keys.add(bkey)
            row_hash = _compute_row_hash({k: v for k, v in normalized.items() if k != "row_number"})
            st = existing_states.get(bkey)

            if st and st.row_content_hash == row_hash and st.sync_status == "active" and run_type != "retry_errors":
                unchanged += 1
                st.sheet_row_number = row_num
                st.last_seen_run_id = run.id
                continue

            try:
                if source.entity_type == "guest_tracker":
                    action, ent_id, note = _apply_guest_tracker_row(
                        db,
                        source=source,
                        event_id=event_id,
                        normalized=normalized,
                        existing_state=st,
                        now_ts=now_ts,
                        clear_missing_fields=reconcile_missing,
                    )
                elif source.entity_type == "employees":
                    action, ent_id, note = _apply_employee_row(
                        db, source=source, normalized=normalized, existing_state=st
                    )
                elif source.entity_type == "followups":
                    action, ent_id, note = _apply_followup_row(
                        db, source=source, event_id=event_id, bkey=bkey, normalized=normalized, existing_state=st
                    )
                elif source.entity_type == "purchases":
                    action, ent_id, note = _apply_purchase_row(
                        db, source=source, event_id=event_id, normalized=normalized, existing_state=st, user_id=user_id
                    )
                else:
                    action, ent_id, note = ("updated" if st else "inserted"), None, None
            except (BadRequestException, ConflictException, NotFoundException) as row_exc:
                failed += 1
                db.add(
                    SheetSyncRowLog(
                        sync_run_id=run.id,
                        sync_source_id=source.id,
                        sheet_row_number=row_num,
                        business_key=bkey,
                        action="failed",
                        severity="error",
                        error_code="ROW_APPLY_FAILED",
                        message=row_exc.detail,
                        raw_row_payload={"row_number": row_num, "values": raw_dict},
                        retry_status="pending_retry",
                    )
                )
                continue

            if action == "inserted":
                inserted += 1
            elif action == "updated":
                updated += 1
            elif action == "conflict_skipped":
                conflict_skipped += 1

            if st is None:
                st = SheetRowState(
                    sync_source_id=source.id,
                    sheet_row_number=row_num,
                    business_key=bkey,
                    entity_type=source.entity_type,
                    entity_id=ent_id,
                    row_content_hash=row_hash,
                    sync_status="active",
                    manually_protected=False,
                    last_seen_run_id=run.id,
                    last_synced_at=now_ts,
                )
                db.add(st)
                existing_states[bkey] = st
            else:
                st.sheet_row_number = row_num
                if ent_id is not None:
                    st.entity_id = ent_id
                if action != "conflict_skipped":
                    st.row_content_hash = row_hash
                st.sync_status = "active"
                st.last_seen_run_id = run.id
                st.last_synced_at = now_ts

            db.add(
                SheetSyncRowLog(
                    sync_run_id=run.id,
                    sync_source_id=source.id,
                    sheet_row_number=row_num,
                    business_key=bkey,
                    action=action,
                    severity="warning" if action == "conflict_skipped" else "info",
                    error_code="CONFLICT_PRESERVED" if action == "conflict_skipped" else None,
                    message=note,
                    raw_row_payload={},
                )
            )

        deactivated = (
            _soft_deactivate_missing_rows(db, source=source, present_keys=present_keys, run=run, now_ts=now_ts)
            if reconcile_missing
            else 0
        )

        snapshot_summary: Dict[str, Any] = {}
        if snapshot_bundle is not None:
            snapshot_summary = _persist_full_worksheet_snapshot(
                db,
                source=source,
                run=run,
                event_id=event_id,
                snapshot_bundle=snapshot_bundle,
                now_ts=now_ts,
            )

        snapshot_changed = bool(snapshot_summary.get("snapshot_changed"))
        data_changed = bool(
            run_type == "initial_sync"
            or source.last_synced_at is None
            or snapshot_changed
            or inserted > 0
            or updated > 0
            or deactivated > 0
        )

        run.rows_inserted = inserted
        run.rows_updated = updated
        run.rows_unchanged = unchanged
        run.rows_soft_deactivated = deactivated
        run.rows_skipped_conflict = conflict_skipped
        run.rows_failed = failed
        run.completed_at = now_ts
        run.status = "completed_with_errors" if failed > 0 else "completed"
        run.summary_payload = {
            "db_record_count_after_sync": _entity_db_count(db, source),
            "reconciled_missing_rows": reconcile_missing,
            "data_changed": data_changed,
            **snapshot_summary,
        }

        source.last_checked_at = now_ts
        if data_changed:
            source.last_synced_at = now_ts
        if reconcile_missing:
            source.last_reconciled_at = now_ts
        source.last_sync_status = "partial_error" if failed > 0 else "synced"
        source.last_error_message = None if failed == 0 else f"{failed} row(s) recorded validation/apply errors."
        if trigger_source == "apps_script_webhook":
            source.webhook_event_count += 1
            source.last_webhook_at = now_ts

        log_audit(
            db,
            user_id=user_id,
            action=f"google_sheets_{run_type}",
            module="sheets_sync",
            entity_type="sheet_sync_run",
            entity_id=run.id,
            details={
                "source_id": source.id,
                "inserted": inserted,
                "updated": updated,
                "unchanged": unchanged,
                "soft_deactivated": deactivated,
                "skipped_conflict": conflict_skipped,
                "failed": failed,
                **snapshot_summary,
            },
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException("Synchronization transaction aborted cleanly due to a database constraint conflict.") from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(run)
    return run


def approve_and_execute_initial_sync(
    db: Session,
    *,
    source_id: int,
    user_id: int,
    client: Optional[SheetsClientProtocol] = None,
) -> SheetSyncRun:
    with _source_sync_guard(db, source_id):
        source = db.get(SheetSyncSource, source_id)
        if not source:
            raise NotFoundException("SheetSyncSource", source_id)

        has_preview = db.execute(
            select(SheetSyncRun.id)
            .where(
                SheetSyncRun.sync_source_id == source.id,
                SheetSyncRun.run_type == "initial_preview",
            )
            .limit(1)
        ).scalar_one_or_none()
        if not has_preview:
            raise BadRequestException("Run initial sync preview before approving initial production synchronization.")

        spec = _spec_from_source(source)
        _release_idle_read_tx(db)

        sheets_client = client or get_google_sheets_client()
        snapshot_bundle = _fetch_snapshot_bundle(spec, sheets_client)
        rows: List[Tuple[int, Dict[str, Any]]] = []
        try:
            _, rows = _extract_section_b_rows_from_values(spec, snapshot_bundle["unformatted_values"])
            source = db.get(SheetSyncSource, source_id)
            if not source:
                raise NotFoundException("SheetSyncSource", source_id)
            source.initial_sync_approved = True
            return _execute_rows_transaction(
                db,
                source=source,
                run_type="initial_sync",
                trigger_source="admin_ui",
                rows=rows,
                user_id=user_id,
                reconcile_missing=True,
                snapshot_bundle=snapshot_bundle,
            )
        finally:
            rows.clear()
            snapshot_bundle.clear()


def process_webhook_changes(
    db: Session,
    *,
    spreadsheet_id: str,
    worksheet_name: str,
    trigger_type: str,
    delivery_id: Optional[str],
    edited_rows: List[Dict[str, Any]],
    reconcile_recommended: bool = False,
    edited_range: Optional[str] = None,
    client: Optional[SheetsClientProtocol] = None,
) -> Dict[str, Any]:
    sid = spreadsheet_id.strip()
    ws = worksheet_name.strip()
    source = db.execute(
        select(SheetSyncSource).where(
            SheetSyncSource.spreadsheet_id == sid,
            SheetSyncSource.worksheet_name == ws,
        )
    ).scalar_one_or_none()
    if not source:
        raise NotFoundException("SheetSyncSource", f"{sid}/{ws}")
    if not source.sync_enabled:
        return {"status": "sync_disabled", "source_id": source.id, "duplicate": False}
    if not source.initial_sync_approved:
        return {
            "status": "initial_sync_approval_required",
            "source_id": source.id,
            "duplicate": False,
            "message": "Initial sync must be previewed and approved before live webhooks write to PostgreSQL.",
        }

    source_id = source.id
    if delivery_id:
        dup = db.execute(
            select(SheetSyncRun).where(
                SheetSyncRun.sync_source_id == source_id,
                SheetSyncRun.idempotency_key == delivery_id,
            )
        ).scalar_one_or_none()
        if dup:
            return {"status": "duplicate_ignored", "run_id": dup.id, "source_id": source_id, "duplicate": True}

    _release_idle_read_tx(db)

    with _source_sync_guard(db, source_id):
        source = db.get(SheetSyncSource, source_id)
        if not source:
            raise NotFoundException("SheetSyncSource", f"{sid}/{ws}")
        if not source.sync_enabled:
            return {"status": "sync_disabled", "source_id": source_id, "duplicate": False}
        if not source.initial_sync_approved:
            return {
                "status": "initial_sync_approval_required",
                "source_id": source_id,
                "duplicate": False,
                "message": "Initial sync must be previewed and approved before live webhooks write to PostgreSQL.",
            }
        if delivery_id:
            dup = db.execute(
                select(SheetSyncRun).where(
                    SheetSyncRun.sync_source_id == source_id,
                    SheetSyncRun.idempotency_key == delivery_id,
                )
            ).scalar_one_or_none()
            if dup:
                return {"status": "duplicate_ignored", "run_id": dup.id, "source_id": source_id, "duplicate": True}

        spec = _spec_from_source(source)
        _release_idle_read_tx(db)

        any_above_data_start = any(int(item.get("row_number") or 0) < spec.data_start_row for item in edited_rows)
        batch_rows: List[Tuple[int, Dict[str, Any]]] = []
        any_cleared_data_row = False
        for item in edited_rows:
            r_num = int(item.get("row_number") or 0)
            vals = item.get("values") or {}
            if r_num >= spec.data_start_row:
                if any(_normalize_cell_str(v) is not None for v in vals.values()):
                    batch_rows.append((r_num, vals))
                else:
                    any_cleared_data_row = True

        wants_full_reconcile = (
            trigger_type in {"remove_row", "change", "sheet_edit", "section_a_edit", "header_edit"}
            or any_above_data_start
            or any_cleared_data_row
            or (reconcile_recommended and not edited_rows)
        )

        sheets_client = client or get_google_sheets_client()
        if wants_full_reconcile:
            if sheets_client.is_configured():
                snapshot_bundle = _fetch_snapshot_bundle(spec, sheets_client)
                full_rows: List[Tuple[int, Dict[str, Any]]] = []
                try:
                    _, full_rows = _extract_section_b_rows_from_values(spec, snapshot_bundle["unformatted_values"])
                    source = db.get(SheetSyncSource, source_id)
                    if not source:
                        raise NotFoundException("SheetSyncSource", f"{sid}/{ws}")
                    run = _execute_rows_transaction(
                        db,
                        source=source,
                        run_type="webhook_delta",
                        trigger_source="apps_script_webhook",
                        rows=full_rows,
                        idempotency_key=delivery_id,
                        reconcile_missing=True,
                        snapshot_bundle=snapshot_bundle,
                    )
                    return {
                        "status": run.status,
                        "run_id": run.id,
                        "source_id": source_id,
                        "duplicate": False,
                        "rows_inserted": run.rows_inserted,
                        "rows_updated": run.rows_updated,
                        "rows_unchanged": run.rows_unchanged,
                        "rows_soft_deactivated": run.rows_soft_deactivated,
                        "rows_failed": run.rows_failed,
                        "snapshot_revision": source.snapshot_revision,
                    }
                finally:
                    full_rows.clear()
                    snapshot_bundle.clear()
            if not batch_rows:
                return {"status": "no_applicable_rows", "source_id": source_id, "duplicate": False}

        if not batch_rows:
            return {"status": "no_applicable_rows", "source_id": source_id, "duplicate": False}

        snapshot_bundle = (
            _fetch_snapshot_bundle(spec, sheets_client)
            if (reconcile_recommended or spec.entity_type == "guest_tracker") and sheets_client.is_configured()
            else None
        )
        try:
            source = db.get(SheetSyncSource, source_id)
            if not source:
                raise NotFoundException("SheetSyncSource", f"{sid}/{ws}")
            run = _execute_rows_transaction(
                db,
                source=source,
                run_type="webhook_delta",
                trigger_source="apps_script_webhook",
                rows=batch_rows,
                idempotency_key=delivery_id,
                reconcile_missing=False,
                snapshot_bundle=snapshot_bundle,
            )
            return {
                "status": run.status,
                "run_id": run.id,
                "source_id": source_id,
                "duplicate": False,
                "rows_inserted": run.rows_inserted,
                "rows_updated": run.rows_updated,
                "rows_unchanged": run.rows_unchanged,
                "rows_soft_deactivated": run.rows_soft_deactivated,
                "rows_failed": run.rows_failed,
                "snapshot_revision": source.snapshot_revision,
            }
        finally:
            batch_rows.clear()
            if snapshot_bundle is not None:
                snapshot_bundle.clear()


def reconcile_source(
    db: Session,
    *,
    source_id: int,
    trigger_source: str = "scheduler",
    user_id: Optional[int] = None,
    client: Optional[SheetsClientProtocol] = None,
) -> SheetSyncRun:
    with _source_sync_guard(db, source_id):
        source = db.get(SheetSyncSource, source_id)
        if not source:
            raise NotFoundException("SheetSyncSource", source_id)
        if not source.initial_sync_approved:
            raise BadRequestException("Cannot reconcile before initial full synchronization is approved.")

        spec = _spec_from_source(source)
        _release_idle_read_tx(db)

        sheets_client = client or get_google_sheets_client()
        snapshot_bundle = _fetch_snapshot_bundle(spec, sheets_client)
        rows: List[Tuple[int, Dict[str, Any]]] = []
        try:
            _, rows = _extract_section_b_rows_from_values(spec, snapshot_bundle["unformatted_values"])
            source = db.get(SheetSyncSource, source_id)
            if not source:
                raise NotFoundException("SheetSyncSource", source_id)
            return _execute_rows_transaction(
                db,
                source=source,
                run_type="reconciliation",
                trigger_source=trigger_source,
                rows=rows,
                user_id=user_id,
                reconcile_missing=True,
                snapshot_bundle=snapshot_bundle,
            )
        finally:
            rows.clear()
            snapshot_bundle.clear()


def retry_failed_rows(
    db: Session,
    *,
    source_id: int,
    user_id: int,
) -> SheetSyncRun:
    source = db.get(SheetSyncSource, source_id)
    if not source:
        raise NotFoundException("SheetSyncSource", source_id)
    if not source.initial_sync_approved:
        raise BadRequestException("Approve initial sync before retrying failed rows.")

    pending_logs = db.execute(
        select(SheetSyncRowLog).where(
            SheetSyncRowLog.sync_source_id == source.id,
            SheetSyncRowLog.action == "failed",
            SheetSyncRowLog.retry_status.in_(["none", "pending_retry", "retried_failed"]),
        )
        .order_by(SheetSyncRowLog.id.desc())
    ).scalars().all()
    if not pending_logs:
        raise BadRequestException("There are no failed rows pending retry for this source.")

    latest_by_row: Dict[int, Tuple[int, Dict[str, Any]]] = {}
    for log in pending_logs:
        if isinstance(log.raw_row_payload, dict) and log.sheet_row_number not in latest_by_row:
            r_num = int(log.raw_row_payload.get("row_number") or log.sheet_row_number)
            latest_by_row[log.sheet_row_number] = (r_num, log.raw_row_payload.get("values") or {})
    retry_rows = list(latest_by_row.values())
    run = _execute_rows_transaction(
        db,
        source=source,
        run_type="retry_errors",
        trigger_source="admin_ui",
        rows=retry_rows,
        user_id=user_id,
        reconcile_missing=False,
    )
    now_ts = datetime.now(timezone.utc)
    failed_row_nums = {
        rl.sheet_row_number
        for rl in db.execute(
            select(SheetSyncRowLog).where(SheetSyncRowLog.sync_run_id == run.id, SheetSyncRowLog.action == "failed")
        ).scalars().all()
    }
    for log in pending_logs:
        log.retry_status = "retried_failed" if log.sheet_row_number in failed_row_nums else "retried_succeeded"
        log.retried_at = now_ts
    db.commit()
    return run


def validate_managed_sheets_config(db: Session) -> Dict[str, Any]:
    """
    Validate backend-owned Google Sheets env vars (HNA_GOOGLE_SPREADSHEET_ID,
    HNA_GOOGLE_WORKSHEET, HNA_GOOGLE_HEADER_ROW) against the persisted Supabase source
    at startup without resetting mappings, creating duplicates, or altering approvals.
    """
    cfg = get_settings()
    if not cfg.GOOGLE_SHEETS_SYNC_ENABLED:
        return {"configured": False, "validated": True, "reason": "sync_disabled"}

    raw_sid = (cfg.HNA_GOOGLE_SPREADSHEET_ID or "").strip()
    env_ws = (cfg.HNA_GOOGLE_WORKSHEET or "").strip()
    env_hdr = int(cfg.HNA_GOOGLE_HEADER_ROW or 23)

    if not raw_sid:
        logger.warning(
            "HNA_GOOGLE_SPREADSHEET_ID is not set in environment; using existing persisted SheetSyncSource records."
        )
        return {"configured": False, "validated": True, "reason": "env_spreadsheet_id_unset"}

    if not env_ws:
        raise ValueError("HNA_GOOGLE_WORKSHEET must be non-empty when HNA_GOOGLE_SPREADSHEET_ID is set.")
    if env_hdr < 1:
        raise ValueError("HNA_GOOGLE_HEADER_ROW must be >= 1.")

    env_sid = extract_spreadsheet_id(raw_sid)
    src = db.execute(
        select(SheetSyncSource).where(
            SheetSyncSource.spreadsheet_id == env_sid,
            SheetSyncSource.worksheet_name == env_ws,
        )
    ).scalar_one_or_none()

    if src is None:
        any_src = db.execute(select(SheetSyncSource).order_by(SheetSyncSource.id).limit(1)).scalar_one_or_none()
        if any_src is not None:
            raise ValueError(
                f"Configured HNA_GOOGLE_SPREADSHEET_ID='{env_sid}' / HNA_GOOGLE_WORKSHEET='{env_ws}' "
                f"does not match existing persisted source #{any_src.id} "
                f"('{any_src.spreadsheet_id}' / '{any_src.worksheet_name}')."
            )
        logger.warning(
            "Configured HNA_GOOGLE_SPREADSHEET_ID=%s worksheet='%s' has no SheetSyncSource row yet in database.",
            env_sid,
            env_ws,
        )
        return {
            "configured": True,
            "validated": False,
            "spreadsheet_id": env_sid,
            "worksheet_name": env_ws,
            "header_row_index": env_hdr,
            "source_id": None,
        }

    if src.header_row_index != env_hdr:
        raise ValueError(
            f"Configured HNA_GOOGLE_HEADER_ROW={env_hdr} does not match persisted source #{src.id} "
            f"header_row_index={src.header_row_index}."
        )

    logger.info(
        "Verified managed Google Sheets source #%s (%s / '%s', header_row=%s, enabled=%s, approved=%s, mappings=%s)",
        src.id,
        src.spreadsheet_id,
        src.worksheet_name,
        src.header_row_index,
        src.sync_enabled,
        src.initial_sync_approved,
        len(src.column_mapping or {}),
    )
    return {
        "configured": True,
        "validated": True,
        "spreadsheet_id": src.spreadsheet_id,
        "worksheet_name": src.worksheet_name,
        "header_row_index": src.header_row_index,
        "source_id": src.id,
        "sync_enabled": src.sync_enabled,
        "initial_sync_approved": src.initial_sync_approved,
    }


def _to_epoch_us(dt: Optional[datetime]) -> int:
    if dt is None:
        return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1_000_000)


def get_live_sync_revision(db: Session) -> Dict[str, Any]:
    """
    Lightweight monotonic data-only revision indicator for ETag / 304 polling.
    Never queries Google Sheets, full row sets, or AuditLog (so logins never trigger UI reloads),
    and ignores no-op scheduler checks whose data/snapshot hash did not change.
    """
    latest_run = db.execute(select(SheetSyncRun).order_by(SheetSyncRun.id.desc()).limit(1)).scalar_one_or_none()
    active_sources = db.execute(
        select(SheetSyncSource)
        .where(
            SheetSyncSource.sync_enabled.is_(True),
            SheetSyncSource.initial_sync_approved.is_(True),
        )
        .order_by(SheetSyncSource.id)
    ).scalars().all()
    last_synced_at = db.execute(select(func.max(SheetSyncSource.last_synced_at))).scalar_one_or_none()
    last_checked_at = db.execute(select(func.max(SheetSyncSource.last_checked_at))).scalar_one_or_none()
    last_webhook_at = db.execute(select(func.max(SheetSyncSource.last_webhook_at))).scalar_one_or_none()
    webhook_event_count = sum(int(s.webhook_event_count or 0) for s in active_sources)

    snapshot_ids = [s.current_published_snapshot_id for s in active_sources if s.current_published_snapshot_id]
    snapshot_rev = max((int(s.snapshot_revision or 0) for s in active_sources), default=0)
    snapshot_captured_at = None
    snap_hash_tag = "none"
    if snapshot_ids:
        snap_rows = db.execute(
            select(SheetSnapshot.id, SheetSnapshot.captured_at, SheetSnapshot.content_hash)
            .where(SheetSnapshot.id.in_(snapshot_ids))
            .order_by(SheetSnapshot.id)
        ).all()
        caps = [r[1] for r in snap_rows if r[1] is not None]
        snapshot_captured_at = max(caps) if caps else None
        joined_hashes = "|".join(f"{r[0]}:{r[2]}" for r in snap_rows)
        if joined_hashes:
            snap_hash_tag = hashlib.sha256(joined_hashes.encode("utf-8")).hexdigest()[:12]

    max_cust_ts = db.execute(select(func.max(Customer.updated_at))).scalar_one_or_none()
    max_inv_ts = db.execute(select(func.max(Invitation.updated_at))).scalar_one_or_none()
    max_ev_ts = db.execute(select(func.max(Event.updated_at))).scalar_one_or_none()
    op_us = max(
        _to_epoch_us(last_synced_at),
        _to_epoch_us(snapshot_captured_at),
        _to_epoch_us(max_cust_ts),
        _to_epoch_us(max_inv_ts),
        _to_epoch_us(max_ev_ts),
    )

    errored = next((s for s in active_sources if s.last_sync_status in {"error", "partial_error"} or s.last_error_message), None)
    last_sync_status = (
        errored.last_sync_status
        if errored is not None
        else ("synced" if any(s.last_sync_status == "synced" for s in active_sources) else (active_sources[0].last_sync_status if active_sources else None))
    )
    last_error_message = errored.last_error_message if errored is not None else None
    status_sig = f"{last_sync_status or 'none'}|{last_error_message or ''}"
    status_digest = hashlib.sha256(status_sig.encode("utf-8")).hexdigest()[:8]

    revision = f"s{snapshot_rev}-h{snap_hash_tag}-t{op_us}-src{len(active_sources)}-{status_digest}"
    return {
        "revision": revision,
        "snapshot_revision": snapshot_rev,
        "snapshot_captured_at": snapshot_captured_at,
        "active_sources_count": len(active_sources),
        "last_synced_at": last_synced_at,
        "last_checked_at": last_checked_at,
        "last_webhook_at": last_webhook_at,
        "webhook_event_count": webhook_event_count,
        "last_run_status": latest_run.status if latest_run else None,
        "last_run_type": latest_run.run_type if latest_run else None,
        "last_sync_status": last_sync_status,
        "last_error_message": last_error_message,
    }


def get_published_worksheet_snapshot(
    db: Session,
    *,
    source_id: Optional[int] = None,
    include_cells: bool = False,
) -> Dict[str, Any]:
    """Return the latest atomically published full-worksheet snapshot for dashboard and inspection views."""
    stmt = select(SheetSyncSource).where(SheetSyncSource.entity_type == "guest_tracker")
    if source_id is not None:
        stmt = stmt.where(SheetSyncSource.id == source_id)
    else:
        stmt = stmt.where(
            SheetSyncSource.sync_enabled.is_(True),
            SheetSyncSource.initial_sync_approved.is_(True),
        ).order_by(SheetSyncSource.id.asc())

    source = db.execute(stmt.limit(1)).scalar_one_or_none()
    if not source or not source.current_published_snapshot_id:
        return {
            "has_snapshot": False,
            "source_id": source.id if source else None,
            "snapshot_id": None,
            "revision_number": int(source.snapshot_revision or 0) if source else 0,
            "spreadsheet_id": source.spreadsheet_id if source else None,
            "spreadsheet_title": None,
            "worksheet_name": source.worksheet_name if source else None,
            "used_range": None,
            "row_count": 0,
            "column_count": 0,
            "populated_cell_count": 0,
            "content_hash": None,
            "captured_at": None,
            "last_synced_at": source.last_synced_at if source else None,
            "last_checked_at": source.last_checked_at if source else None,
            "last_webhook_at": source.last_webhook_at if source else None,
            "last_sync_status": source.last_sync_status if source else None,
            "last_error_message": source.last_error_message if source else None,
            "section_a_present": False,
            "section_a_title": None,
            "section_a_header_row": None,
            "section_a_columns": [],
            "section_a_rows": [],
            "section_a_totals": None,
            "section_b_meta": {},
            "cells": [],
        }

    snap = db.get(SheetSnapshot, source.current_published_snapshot_id)
    if not snap or snap.status != "published":
        return {
            "has_snapshot": False,
            "source_id": source.id,
            "snapshot_id": None,
            "revision_number": int(source.snapshot_revision or 0),
            "spreadsheet_id": source.spreadsheet_id,
            "spreadsheet_title": None,
            "worksheet_name": source.worksheet_name,
            "used_range": None,
            "row_count": 0,
            "column_count": 0,
            "populated_cell_count": 0,
            "content_hash": None,
            "captured_at": None,
            "last_synced_at": source.last_synced_at,
            "last_checked_at": source.last_checked_at,
            "last_webhook_at": source.last_webhook_at,
            "last_sync_status": source.last_sync_status,
            "last_error_message": source.last_error_message,
            "section_a_present": False,
            "section_a_title": None,
            "section_a_header_row": None,
            "section_a_columns": [],
            "section_a_rows": [],
            "section_a_totals": None,
            "section_b_meta": {},
            "cells": [],
        }

    sa = snap.section_a_payload or {}
    cells_out: List[Dict[str, Any]] = []
    if include_cells:
        cell_rows = (
            db.execute(
                select(SheetSnapshotCell)
                .where(SheetSnapshotCell.snapshot_id == snap.id)
                .order_by(SheetSnapshotCell.row_number, SheetSnapshotCell.col_index)
            )
            .scalars()
            .all()
        )
        cells_out = [
            {
                "row_number": c.row_number,
                "col_index": c.col_index,
                "col_letter": c.col_letter,
                "coordinate": c.coordinate,
                "section": c.section,
                "evaluated_value": c.evaluated_value,
                "display_value": c.display_value,
                "numeric_value": float(c.numeric_value) if c.numeric_value is not None else None,
                "formula": c.formula,
                "value_type": c.value_type,
            }
            for c in cell_rows
        ]

    return {
        "has_snapshot": True,
        "source_id": source.id,
        "snapshot_id": snap.id,
        "revision_number": snap.revision_number,
        "spreadsheet_id": source.spreadsheet_id,
        "spreadsheet_title": snap.spreadsheet_title,
        "worksheet_name": snap.worksheet_name,
        "used_range": snap.used_range,
        "row_count": snap.row_count,
        "column_count": snap.column_count,
        "populated_cell_count": snap.populated_cell_count,
        "content_hash": snap.content_hash,
        "captured_at": snap.captured_at,
        "last_synced_at": source.last_synced_at,
        "last_checked_at": source.last_checked_at,
        "last_webhook_at": source.last_webhook_at,
        "last_sync_status": source.last_sync_status,
        "last_error_message": source.last_error_message,
        "section_a_present": bool(sa.get("present")),
        "section_a_title": sa.get("title"),
        "section_a_sheet_banners": sa.get("sheet_banners") or [],
        "section_a_header_row": sa.get("header_row"),
        "section_a_columns": sa.get("columns") or [],
        "section_a_rows": sa.get("rows") or [],
        "section_a_totals": sa.get("totals"),
        "section_b_meta": snap.section_b_meta or {},
        "cells": cells_out,
    }


_NEGATIVE_DATE_ENTRIES = {
    "no",
    "n",
    "nil",
    "none",
    "n/a",
    "na",
    "-",
    "--",
    "not invited",
    "not attending",
    "declined",
    "cancelled",
    "canceled",
    "0",
    "false",
}


GUEST_TRACKER_CATEGORIES: tuple[str, ...] = (
    "New HNI",
    "Existing Swarna Mahal customer",
    "Pothys textile HNI",
    "Top vendor",
    "Other",
)


def _identify_section_b_column_roles(ordered_columns: List[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """
    Positionally map Section B columns to semantic roles so duplicated headers like
    Column L ('M/A/E ...') and Column N ('M/A/E ...') are cleanly bound to Feb 6th vs Feb 7th.
    """
    roles: Dict[str, Optional[str]] = {
        "cust_id": None,
        "customer_name": None,
        "mobile_number": None,
        "customer_category": None,
        "source": None,
        "inviter_name": None,
        "gold_weight": None,
        "diamond_cts": None,
        "silver_weight": None,
        "feb6": None,
        "feb6_session": None,
        "feb7": None,
        "feb7_session": None,
    }
    last_date_role: Optional[str] = None

    for col in ordered_columns:
        ltr = str(col.get("column_letter") or "").strip()
        if not ltr:
            continue
        hdr = re.sub(r"\s+", " ", str(col.get("header") or "").strip().lower())

        if not roles["cust_id"] and (
            "cust id" in hdr or "customer id" in hdr or "client code" in hdr or hdr == "id"
        ):
            roles["cust_id"] = ltr
        elif not roles["inviter_name"] and (
            "invite person" in hdr or "invited by" in hdr or "inviter" in hdr or "staff" in hdr or "employee" in hdr
        ):
            roles["inviter_name"] = ltr
        elif not roles["customer_name"] and (
            "customers name" in hdr or "customer name" in hdr or "guest full name" in hdr or "guest name" in hdr or "name" in hdr
        ):
            roles["customer_name"] = ltr
        elif not roles["mobile_number"] and ("mobile" in hdr or "phone" in hdr or "contact" in hdr):
            roles["mobile_number"] = ltr
        elif not roles["customer_category"] and ("category" in hdr or "segment" in hdr or "tier" in hdr):
            roles["customer_category"] = ltr
        elif not roles["source"] and hdr in {"source", "branch", "source / branch"}:
            roles["source"] = ltr
        elif not roles["gold_weight"] and "gold" in hdr:
            roles["gold_weight"] = ltr
        elif not roles["diamond_cts"] and "diamond" in hdr:
            roles["diamond_cts"] = ltr
        elif not roles["silver_weight"] and "silver" in hdr:
            roles["silver_weight"] = ltr
        elif "m/a/e" in hdr or "morning/afternoon/evening" in hdr or "session" in hdr or "slot" in hdr:
            if "feb 6" in hdr or "feb6" in hdr or "day 1" in hdr:
                roles["feb6_session"] = ltr
            elif "feb 7" in hdr or "feb7" in hdr or "day 2" in hdr:
                roles["feb7_session"] = ltr
            elif last_date_role == "feb6" and not roles["feb6_session"]:
                roles["feb6_session"] = ltr
            elif last_date_role == "feb7" and not roles["feb7_session"]:
                roles["feb7_session"] = ltr
            elif not roles["feb6_session"]:
                roles["feb6_session"] = ltr
            elif not roles["feb7_session"]:
                roles["feb7_session"] = ltr
        elif not roles["feb6"] and ("feb 6" in hdr or "feb6" in hdr or "february 6" in hdr or "day 1" in hdr):
            roles["feb6"] = ltr
            last_date_role = "feb6"
        elif not roles["feb7"] and ("feb 7" in hdr or "feb7" in hdr or "february 7" in hdr or "day 2" in hdr):
            roles["feb7"] = ltr
            last_date_role = "feb7"

    return roles


def _row_cell_text(row_cells: Dict[str, Dict[str, Any]], col_letter: Optional[str]) -> Optional[str]:
    if not col_letter:
        return None
    cell = row_cells.get(col_letter)
    if not cell:
        return None
    disp = _normalize_cell_str(cell.get("display_value"))
    if disp is not None:
        return disp
    return _normalize_cell_str(cell.get("value"))


def _row_cell_decimal(row_cells: Dict[str, Dict[str, Any]], col_letter: Optional[str]) -> Decimal:
    if not col_letter:
        return Decimal("0.000")
    cell = row_cells.get(col_letter)
    if not cell:
        return Decimal("0.000")
    for candidate in (cell.get("value"), cell.get("display_value")):
        if candidate is None or str(candidate).strip() == "":
            continue
        cleaned = re.sub(r"[,\s]", "", str(candidate))
        try:
            return Decimal(cleaned)
        except InvalidOperation:
            continue
    return Decimal("0.000")


def _normalize_session_info(raw_val: Optional[str]) -> Optional[Tuple[str, str]]:
    txt = _normalize_cell_str(raw_val)
    if not txt:
        return None
    low = txt.lower()
    if low in {"-", "--", "na", "n/a", "nil", "none"}:
        return None
    if low in {"m", "morning", "morn", "am"}:
        return ("M", "Morning")
    if low in {"a", "afternoon", "aft", "noon", "pm"}:
        return ("A", "Afternoon")
    if low in {"e", "evening", "eve"}:
        return ("E", "Evening")
    return (txt.upper(), txt)


def _is_active_date_entry(date_text: Optional[str], session_text: Optional[str]) -> bool:
    if _normalize_session_info(session_text) is not None:
        return True
    txt = _normalize_cell_str(date_text)
    if not txt:
        return False
    return txt.lower() not in _NEGATIVE_DATE_ENTRIES


def _compute_section_b_analytics(
    rows_by_num: Dict[int, Dict[str, Dict[str, Any]]],
    roles: Dict[str, Optional[str]],
) -> Dict[str, Any]:
    total_customers = 0
    gold_sum = Decimal("0.000")
    diamond_sum = Decimal("0.000")
    silver_sum = Decimal("0.000")
    feb6_count = 0
    feb7_count = 0

    cat_buckets: Dict[str, Dict[str, Any]] = {}
    src_buckets: Dict[str, Dict[str, Any]] = {}
    session_order_base = [("M", "Morning"), ("A", "Afternoon"), ("E", "Evening")]
    sess_counts: Dict[str, Dict[str, Any]] = {
        k: {"key": k, "label": lbl, "feb6_count": 0, "feb7_count": 0, "total_count": 0}
        for k, lbl in session_order_base
    }

    for r_num in sorted(rows_by_num):
        rc = rows_by_num[r_num]
        if not rc:
            continue
        total_customers += 1
        g = _row_cell_decimal(rc, roles.get("gold_weight"))
        d = _row_cell_decimal(rc, roles.get("diamond_cts"))
        s = _row_cell_decimal(rc, roles.get("silver_weight"))
        gold_sum += g
        diamond_sum += d
        silver_sum += s

        cat_raw = _row_cell_text(rc, roles.get("customer_category"))
        cat_label = cat_raw or "Uncategorized"
        cat_key = cat_raw.lower() if cat_raw else "__uncategorized__"
        cb = cat_buckets.setdefault(
            cat_key,
            {
                "key": cat_key,
                "label": cat_label,
                "count": 0,
                "gold_weight": Decimal("0.000"),
                "diamond_cts": Decimal("0.000"),
                "silver_weight": Decimal("0.000"),
            },
        )
        cb["count"] += 1
        cb["gold_weight"] += g
        cb["diamond_cts"] += d
        cb["silver_weight"] += s

        src_raw = _row_cell_text(rc, roles.get("source"))
        src_canon = _normalize_source(src_raw) if src_raw else None
        src_label = src_canon or "Unspecified"
        src_key = src_label.lower() if src_canon else "__unspecified__"
        sb = src_buckets.setdefault(
            src_key,
            {
                "key": src_key,
                "label": src_label,
                "count": 0,
                "gold_weight": Decimal("0.000"),
                "diamond_cts": Decimal("0.000"),
                "silver_weight": Decimal("0.000"),
            },
        )
        sb["count"] += 1
        sb["gold_weight"] += g
        sb["diamond_cts"] += d
        sb["silver_weight"] += s

        f6_text = _row_cell_text(rc, roles.get("feb6"))
        f6_sess_text = _row_cell_text(rc, roles.get("feb6_session"))
        f6_sess = _normalize_session_info(f6_sess_text)
        if _is_active_date_entry(f6_text, f6_sess_text):
            feb6_count += 1
        if f6_sess is not None:
            sk, slbl = f6_sess
            entry = sess_counts.setdefault(
                sk, {"key": sk, "label": slbl, "feb6_count": 0, "feb7_count": 0, "total_count": 0}
            )
            entry["feb6_count"] += 1
            entry["total_count"] += 1

        f7_text = _row_cell_text(rc, roles.get("feb7"))
        f7_sess_text = _row_cell_text(rc, roles.get("feb7_session"))
        f7_sess = _normalize_session_info(f7_sess_text)
        if _is_active_date_entry(f7_text, f7_sess_text):
            feb7_count += 1
        if f7_sess is not None:
            sk, slbl = f7_sess
            entry = sess_counts.setdefault(
                sk, {"key": sk, "label": slbl, "feb6_count": 0, "feb7_count": 0, "total_count": 0}
            )
            entry["feb7_count"] += 1
            entry["total_count"] += 1

    def _serialize_buckets(bucket_map: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        ordered = sorted(bucket_map.values(), key=lambda x: (-x["count"], x["label"].lower()))
        return [
            {
                "key": b["key"],
                "label": b["label"],
                "count": b["count"],
                "gold_weight": round(float(b["gold_weight"]), 3),
                "diamond_cts": round(float(b["diamond_cts"]), 3),
                "silver_weight": round(float(b["silver_weight"]), 3),
            }
            for b in ordered
        ]

    ordered_sessions = list(sess_counts.values())
    if total_customers == 0:
        session_distribution: List[Dict[str, Any]] = []
        date_distribution: List[Dict[str, Any]] = []
    else:
        session_distribution = ordered_sessions
        date_distribution = [
            {
                "key": "feb6",
                "label": "Feb 6th",
                "count": feb6_count,
                "sessions": [
                    {"key": s["key"], "label": s["label"], "count": s["feb6_count"]}
                    for s in ordered_sessions
                    if s["feb6_count"] > 0 or s["key"] in {"M", "A", "E"}
                ],
            },
            {
                "key": "feb7",
                "label": "Feb 7th",
                "count": feb7_count,
                "sessions": [
                    {"key": s["key"], "label": s["label"], "count": s["feb7_count"]}
                    for s in ordered_sessions
                    if s["feb7_count"] > 0 or s["key"] in {"M", "A", "E"}
                ],
            },
        ]

    return {
        "total_customers": total_customers,
        "total_gold_weight": round(float(gold_sum), 3),
        "total_diamond_cts": round(float(diamond_sum), 3),
        "total_silver_weight": round(float(silver_sum), 3),
        "feb6_count": feb6_count,
        "feb7_count": feb7_count,
        "category_distribution": _serialize_buckets(cat_buckets),
        "source_distribution": _serialize_buckets(src_buckets),
        "date_distribution": date_distribution,
        "session_distribution": session_distribution,
    }


def get_published_section_b_rows(
    db: Session,
    *,
    source_id: Optional[int] = None,
    search: Optional[str] = None,
    source_filter: Optional[str] = None,
    category_filter: Optional[str] = None,
    event_date_filter: Optional[str] = None,
    session_filter: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
    unpaginated: bool = False,
) -> Dict[str, Any]:
    """
    Serve the exact Section B customer table (headers, dynamic columns, row numbers, cells,
    formulas, literal 0 vs cleared blanks), positional column roles, faceted filters,
    and real-time aggregated Customer Analytics directly from the published worksheet snapshot.
    """
    snap = get_published_worksheet_snapshot(db, source_id=source_id, include_cells=False)
    sb_meta = snap.get("section_b_meta") or {}
    columns: List[Dict[str, Any]] = list(sb_meta.get("columns") or [])
    header_row = sb_meta.get("header_row")
    data_start_row = sb_meta.get("data_start_row")
    section_b_title = sb_meta.get("title")
    roles = _identify_section_b_column_roles(columns)

    if not snap.get("has_snapshot") or not snap.get("snapshot_id"):
        return {
            "has_snapshot": False,
            "source_id": snap.get("source_id"),
            "snapshot_id": None,
            "revision_number": snap.get("revision_number", 0),
            "spreadsheet_title": snap.get("spreadsheet_title"),
            "worksheet_name": snap.get("worksheet_name"),
            "used_range": None,
            "captured_at": None,
            "last_synced_at": snap.get("last_synced_at"),
            "last_checked_at": snap.get("last_checked_at"),
            "last_webhook_at": snap.get("last_webhook_at"),
            "last_sync_status": snap.get("last_sync_status"),
            "last_error_message": snap.get("last_error_message"),
            "section_b_title": section_b_title,
            "header_row": header_row,
            "data_start_row": data_start_row,
            "columns": columns,
            "column_roles": roles,
            "source_options": [],
            "category_options": [],
            "analytics": _compute_section_b_analytics({}, roles),
            "items": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "total_pages": 1,
        }

    snapshot_id = int(snap["snapshot_id"])
    cell_rows = db.execute(
        select(
            SheetSnapshotCell.row_number,
            SheetSnapshotCell.col_index,
            SheetSnapshotCell.col_letter,
            SheetSnapshotCell.coordinate,
            SheetSnapshotCell.evaluated_value,
            SheetSnapshotCell.display_value,
            SheetSnapshotCell.formula,
            SheetSnapshotCell.value_type,
        )
        .where(
            SheetSnapshotCell.snapshot_id == snapshot_id,
            SheetSnapshotCell.section == "section_b_data",
        )
        .order_by(SheetSnapshotCell.row_number, SheetSnapshotCell.col_index)
    ).all()

    rows_by_num: Dict[int, Dict[str, Dict[str, Any]]] = {}
    extra_cols_by_letter: Dict[str, Dict[str, Any]] = {
        c["column_letter"]: c for c in columns if c.get("column_letter")
    }
    for c in cell_rows:
        row_cells = rows_by_num.setdefault(c.row_number, {})
        disp = c.display_value if c.display_value is not None else c.evaluated_value
        row_cells[c.col_letter] = {
            "coordinate": c.coordinate,
            "value": c.evaluated_value,
            "display_value": disp,
            "formula": c.formula,
            "value_type": c.value_type,
        }
        if c.col_letter not in extra_cols_by_letter:
            extra_cols_by_letter[c.col_letter] = {
                "column_letter": c.col_letter,
                "column_index": c.col_index,
                "header": f"Column {c.col_letter}",
                "key": f"{c.col_letter}::Column {c.col_letter}",
            }

    ordered_columns = sorted(extra_cols_by_letter.values(), key=lambda col: int(col.get("column_index") or 0))
    roles = _identify_section_b_column_roles(ordered_columns)
    source_col_letter = roles.get("source")
    cat_col_letter = roles.get("customer_category")

    # Build source & category options from live Google Sheets structure, dropdown validations, and rows
    col_validations = sb_meta.get("column_validations") or {}
    seen_sources: List[str] = []
    seen_sources_lower: set[str] = set()
    for sa_row in snap.get("section_a_rows") or []:
        lbl = _normalize_cell_str(sa_row.get("source"))
        if lbl and lbl.lower() not in seen_sources_lower:
            seen_sources_lower.add(lbl.lower())
            seen_sources.append(lbl)
    if source_col_letter:
        for lbl in col_validations.get(source_col_letter) or []:
            canon = _normalize_source(_normalize_cell_str(lbl))
            if canon and canon.lower() not in seen_sources_lower:
                seen_sources_lower.add(canon.lower())
                seen_sources.append(canon)
        for r_num in sorted(rows_by_num):
            lbl = _row_cell_text(rows_by_num[r_num], source_col_letter)
            canon = _normalize_source(lbl)
            if canon and canon.lower() not in seen_sources_lower:
                seen_sources_lower.add(canon.lower())
                seen_sources.append(canon)

    seen_categories: List[str] = []
    seen_categories_lower: set[str] = set()
    sheet_cat_validation = (
        col_validations.get(cat_col_letter)
        if cat_col_letter and isinstance(col_validations.get(cat_col_letter), list)
        else col_validations.get("E")
        if isinstance(col_validations.get("E"), list)
        else None
    )
    seed_categories = (
        sheet_cat_validation
        if sheet_cat_validation
        else list(GUEST_TRACKER_CATEGORIES)
    )
    for cat_opt in seed_categories:
        clean_opt = _normalize_cell_str(cat_opt)
        if clean_opt and clean_opt.lower() not in seen_categories_lower:
            seen_categories_lower.add(clean_opt.lower())
            seen_categories.append(clean_opt)
    if cat_col_letter:
        for r_num in sorted(rows_by_num):
            cat_val = _row_cell_text(rows_by_num[r_num], cat_col_letter)
            if cat_val and cat_val.lower() not in seen_categories_lower:
                seen_categories_lower.add(cat_val.lower())
                seen_categories.append(cat_val)

    analytics = _compute_section_b_analytics(rows_by_num, roles)

    q_lower = (search or "").strip().lower()
    src_filter_lower = (source_filter or "").strip().lower()
    src_filter_canon = (_normalize_source(source_filter) or "").lower() if src_filter_lower else ""
    cat_filter_lower = (category_filter or "").strip().lower()
    date_filter_lower = (event_date_filter or "").strip().lower()
    sess_filter_norm = _normalize_session_info(session_filter)
    sess_filter_key = sess_filter_norm[0].lower() if sess_filter_norm else ""

    matched_row_nums: List[int] = []
    for r_num in sorted(rows_by_num):
        row_cells = rows_by_num[r_num]
        if not row_cells:
            continue
        if src_filter_lower:
            raw_src = _row_cell_text(row_cells, source_col_letter) or ""
            canon_src = (_normalize_source(raw_src) or "").lower() if raw_src else ""
            if src_filter_lower == "__unspecified__":
                if canon_src or raw_src:
                    continue
            else:
                if not source_col_letter:
                    continue
                if raw_src.lower() != src_filter_lower and canon_src != src_filter_canon:
                    continue
        if cat_filter_lower:
            raw_cat = _row_cell_text(row_cells, cat_col_letter) or ""
            if cat_filter_lower in {"__uncategorized__", "uncategorized"}:
                if raw_cat:
                    continue
            elif raw_cat.lower() != cat_filter_lower:
                continue

        f6_text = _row_cell_text(row_cells, roles.get("feb6"))
        f6_sess_text = _row_cell_text(row_cells, roles.get("feb6_session"))
        f7_text = _row_cell_text(row_cells, roles.get("feb7"))
        f7_sess_text = _row_cell_text(row_cells, roles.get("feb7_session"))
        f6_active = _is_active_date_entry(f6_text, f6_sess_text)
        f7_active = _is_active_date_entry(f7_text, f7_sess_text)

        if date_filter_lower == "feb6" and not f6_active:
            continue
        if date_filter_lower == "feb7" and not f7_active:
            continue
        if date_filter_lower == "both" and not (f6_active and f7_active):
            continue

        if sess_filter_key:
            f6_s = _normalize_session_info(f6_sess_text)
            f7_s = _normalize_session_info(f7_sess_text)
            f6_match = f6_s is not None and f6_s[0].lower() == sess_filter_key
            f7_match = f7_s is not None and f7_s[0].lower() == sess_filter_key
            if date_filter_lower == "feb6":
                if not f6_match:
                    continue
            elif date_filter_lower == "feb7":
                if not f7_match:
                    continue
            elif not (f6_match or f7_match):
                continue

        if q_lower:
            haystack_hit = any(
                q_lower in str(cell.get("display_value") or cell.get("value") or "").lower()
                for cell in row_cells.values()
            )
            if not haystack_hit:
                continue
        matched_row_nums.append(r_num)

    total = len(matched_row_nums)
    if unpaginated:
        sliced_row_nums = matched_row_nums
        total_pages = 1
    else:
        total_pages = max(1, (total + page_size - 1) // page_size)
        start = max(0, (page - 1) * page_size)
        sliced_row_nums = matched_row_nums[start : start + page_size]

    items = [
        {"row_number": r_num, "cells": rows_by_num[r_num]}
        for r_num in sliced_row_nums
    ]

    return {
        "has_snapshot": True,
        "source_id": snap.get("source_id"),
        "snapshot_id": snapshot_id,
        "revision_number": snap.get("revision_number", 0),
        "spreadsheet_title": snap.get("spreadsheet_title"),
        "worksheet_name": snap.get("worksheet_name"),
        "used_range": snap.get("used_range"),
        "captured_at": snap.get("captured_at"),
        "last_synced_at": snap.get("last_synced_at"),
        "last_checked_at": snap.get("last_checked_at"),
        "last_webhook_at": snap.get("last_webhook_at"),
        "last_sync_status": snap.get("last_sync_status"),
        "last_error_message": snap.get("last_error_message"),
        "section_b_title": section_b_title,
        "header_row": header_row,
        "data_start_row": data_start_row,
        "columns": ordered_columns,
        "column_roles": roles,
        "source_options": seen_sources,
        "category_options": seen_categories,
        "analytics": analytics,
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }
