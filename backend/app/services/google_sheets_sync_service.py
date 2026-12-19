import hashlib
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event
from app.models.followups import Followup, FollowupType
from app.models.organization import Branch, Employee, EmployeeBranchHistory
from app.models.sales import Purchase
from app.models.sync import SheetRowState, SheetSyncRowLog, SheetSyncRun, SheetSyncSource
from app.models.system import AuditLog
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
        header_only = mapped_key.split("::", 1)[1]
        if header_only in raw_row:
            return raw_row.get(header_only)
    if target_field in raw_row:
        return raw_row.get(target_field)
    return None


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
        conflict_policy=conflict_policy,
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
    """Flag linked SheetRowState records as manually corrected so 'preserve_manual' never overwrites them silently."""
    if not entity_id:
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
) -> Tuple[Optional[str], Dict[str, Any], List[Dict[str, Any]]]:
    mapping = source.column_mapping or {}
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
) -> Tuple[Optional[str], Dict[str, Any], List[Dict[str, Any]]]:
    if source.entity_type == "guest_tracker":
        return _normalize_guest_tracker_row(source, row_num, raw_row)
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


def _load_full_sheet_rows(
    source: SheetSyncSource,
    client: SheetsClientProtocol,
) -> Tuple[List[Dict[str, str]], List[Tuple[int, Dict[str, Any]]]]:
    values = client.get_sheet_values(source.spreadsheet_id, source.worksheet_name)
    cols = _extract_sheet_columns(values, source.header_row_index)
    if not cols and source.header_row_index <= len(values):
        header_row = values[source.header_row_index - 1]
        cols = [
            {"column_letter": _col_letter(i), "column_index": i, "header": str(v).strip(), "key": f"{_col_letter(i)}::{str(v).strip()}"}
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
    source = db.get(SheetSyncSource, source_id)
    if not source:
        raise NotFoundException("SheetSyncSource", source_id)

    sheets_client = client or get_google_sheets_client()
    _, sheet_rows = _load_full_sheet_rows(source, sheets_client)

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
            elif st and st.manually_protected and source.conflict_policy == "preserve_manual":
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
) -> Tuple[str, int, Optional[str]]:
    ext_cid = normalized["external_customer_id"]
    cust = db.execute(select(Customer).where(Customer.external_customer_id == ext_cid)).scalar_one_or_none()
    is_new_cust = cust is None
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
        if existing_state and existing_state.manually_protected and source.conflict_policy == "preserve_manual":
            return "conflict_skipped", cust.id, "Preserved manual DB edits per conflict_policy=preserve_manual"
        cust.customer_name = normalized["customer_name"]
        if normalized["mobile_number"]:
            cust.mobile_number = normalized["mobile_number"]
        if normalized["customer_category"]:
            cust.customer_category = normalized["customer_category"]
        # Prevent blank sheet cells from wiping valid existing weights unless a numeric value was entered
        if normalized.get("gold_weight_provided", True):
            cust.gold_weight = Decimal(normalized["gold_weight"])
        if normalized.get("diamond_cts_provided", True):
            cust.diamond_cts = Decimal(normalized["diamond_cts"])
        if normalized.get("silver_weight_provided", True):
            cust.silver_weight = Decimal(normalized["silver_weight"])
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
        # CRITICAL BUSINESS RULE: Never overwrite existing attributed inviting_employee_id or historical inviting_branch_id!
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
        if att_status:
            att_rec = db.execute(
                select(EventAttendance).where(EventAttendance.invitation_id == inv.id, EventAttendance.event_date == ev_date)
            ).scalar_one_or_none()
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
        db.add(run)
        db.flush()

        existing_states = {
            s.business_key: s
            for s in db.execute(select(SheetRowState).where(SheetRowState.sync_source_id == source.id)).scalars().all()
        }

        present_keys: set[str] = set()
        inserted = updated = unchanged = conflict_skipped = failed = 0

        for row_num, raw_dict in rows:
            bkey, normalized, issues = _normalize_row_for_source(source, row_num, raw_dict)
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
                        db, source=source, event_id=event_id, normalized=normalized, existing_state=st, now_ts=now_ts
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
        }

        source.last_synced_at = now_ts
        if reconcile_missing:
            source.last_reconciled_at = now_ts
        source.last_sync_status = "partial_error" if failed > 0 else "synced"
        source.last_error_message = None if failed == 0 else f"{failed} row(s) recorded validation/apply errors."
        if trigger_source == "apps_script_webhook":
            source.webhook_event_count += 1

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

    sheets_client = client or get_google_sheets_client()
    _, rows = _load_full_sheet_rows(source, sheets_client)
    source.initial_sync_approved = True
    return _execute_rows_transaction(
        db,
        source=source,
        run_type="initial_sync",
        trigger_source="admin_ui",
        rows=rows,
        user_id=user_id,
        reconcile_missing=True,
    )


def process_webhook_changes(
    db: Session,
    *,
    spreadsheet_id: str,
    worksheet_name: str,
    trigger_type: str,
    delivery_id: Optional[str],
    edited_rows: List[Dict[str, Any]],
    reconcile_recommended: bool = False,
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

    if delivery_id:
        dup = db.execute(
            select(SheetSyncRun).where(
                SheetSyncRun.sync_source_id == source.id,
                SheetSyncRun.idempotency_key == delivery_id,
            )
        ).scalar_one_or_none()
        if dup:
            return {"status": "duplicate_ignored", "run_id": dup.id, "source_id": source.id, "duplicate": True}

    if trigger_type == "remove_row" or (reconcile_recommended and not edited_rows):
        sheets_client = client or get_google_sheets_client()
        if sheets_client.is_configured():
            _, full_rows = _load_full_sheet_rows(source, sheets_client)
            run = _execute_rows_transaction(
                db,
                source=source,
                run_type="webhook_delta",
                trigger_source="apps_script_webhook",
                rows=full_rows,
                idempotency_key=delivery_id,
                reconcile_missing=True,
            )
            return {"status": run.status, "run_id": run.id, "source_id": source.id, "duplicate": False}

    batch_rows: List[Tuple[int, Dict[str, Any]]] = []
    for item in edited_rows:
        r_num = int(item.get("row_number") or 0)
        vals = item.get("values") or {}
        if r_num >= source.data_start_row and any(_normalize_cell_str(v) is not None for v in vals.values()):
            batch_rows.append((r_num, vals))

    if not batch_rows:
        return {"status": "no_applicable_rows", "source_id": source.id, "duplicate": False}

    run = _execute_rows_transaction(
        db,
        source=source,
        run_type="webhook_delta",
        trigger_source="apps_script_webhook",
        rows=batch_rows,
        idempotency_key=delivery_id,
        reconcile_missing=bool(reconcile_recommended and trigger_type == "remove_row"),
    )
    return {
        "status": run.status,
        "run_id": run.id,
        "source_id": source.id,
        "duplicate": False,
        "rows_inserted": run.rows_inserted,
        "rows_updated": run.rows_updated,
        "rows_unchanged": run.rows_unchanged,
        "rows_failed": run.rows_failed,
    }


def reconcile_source(
    db: Session,
    *,
    source_id: int,
    trigger_source: str = "scheduler",
    user_id: Optional[int] = None,
    client: Optional[SheetsClientProtocol] = None,
) -> SheetSyncRun:
    source = db.get(SheetSyncSource, source_id)
    if not source:
        raise NotFoundException("SheetSyncSource", source_id)
    if not source.initial_sync_approved:
        raise BadRequestException("Cannot reconcile before initial full synchronization is approved.")
    sheets_client = client or get_google_sheets_client()
    _, rows = _load_full_sheet_rows(source, sheets_client)
    return _execute_rows_transaction(
        db,
        source=source,
        run_type="reconciliation",
        trigger_source=trigger_source,
        rows=rows,
        user_id=user_id,
        reconcile_missing=True,
    )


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


def get_live_sync_revision(db: Session) -> Dict[str, Any]:
    """Lightweight monotonic revision indicator so frontend auto-refreshes when Google Sheets or backend data changes."""
    latest_run = db.execute(select(SheetSyncRun).order_by(SheetSyncRun.id.desc()).limit(1)).scalar_one_or_none()
    latest_audit = db.execute(select(AuditLog.id, AuditLog.created_at).order_by(AuditLog.id.desc()).limit(1)).first()
    active_sources = db.execute(
        select(SheetSyncSource).where(
            SheetSyncSource.sync_enabled.is_(True),
            SheetSyncSource.initial_sync_approved.is_(True),
        )
        .order_by(SheetSyncSource.id)
    ).scalars().all()
    last_synced_at = db.execute(select(func.max(SheetSyncSource.last_synced_at))).scalar_one_or_none()
    errored = next((s for s in active_sources if s.last_sync_status in {"error", "partial_error"} or s.last_error_message), None)
    last_sync_status = (
        errored.last_sync_status
        if errored is not None
        else ("synced" if any(s.last_sync_status == "synced" for s in active_sources) else (active_sources[0].last_sync_status if active_sources else None))
    )
    last_error_message = errored.last_error_message if errored is not None else None
    run_id = latest_run.id if latest_run else 0
    audit_id = int(latest_audit[0]) if latest_audit else 0
    revision = f"r{run_id}-a{audit_id}"
    return {
        "revision": revision,
        "active_sources_count": len(active_sources),
        "last_synced_at": last_synced_at,
        "last_run_status": latest_run.status if latest_run else None,
        "last_run_type": latest_run.run_type if latest_run else None,
        "last_sync_status": last_sync_status,
        "last_error_message": last_error_message,
    }
