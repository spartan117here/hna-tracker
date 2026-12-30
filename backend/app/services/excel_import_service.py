import hashlib
import io
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter, range_boundaries
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event
from app.models.imports import ImportBatch, ImportChangeLog, ImportRowError
from app.models.organization import Branch, Employee
from app.services.audit_service import log_audit
from app.services.employee_matching_service import match_employee_name

CUST_ID_REGEX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-_]{2,63}$")

ALLOWED_ATTENDANCE = {
    "attended": "Attended",
    "no-show": "No-show",
    "no show": "No-show",
    "not applicable": "Not applicable",
    "na": "Not applicable",
    "n/a": "Not applicable",
}

ALLOWED_TIME_SLOTS = {
    "m": "Morning",
    "morning": "Morning",
    "a": "Afternoon",
    "afternoon": "Afternoon",
    "e": "Evening",
    "evening": "Evening",
}

ALLOWED_INVITATION_STATUS = {
    "no response": "No response",
    "interested": "Interested",
    "confirmed": "Confirmed",
    "declined": "Declined",
    "follow-up needed": "Follow-up needed",
    "followup needed": "Follow-up needed",
}

CANONICAL_SOURCES = {
    "chromepet": "Chromepet",
    "padi": "Padi",
    "pnm": "PNM",
    "kpm": "KPM",
    "pondy": "Pondy",
    "tpj": "TPJ",
    "slm": "SLM",
    "cbe": "CBE",
    "tvl": "TVL",
    "ngl": "NGL",
    "tvm": "TVM",
    "vly": "VLY",
    "other marketing": "Other marketing",
}


def _normalize_cell_str(raw_val: Any) -> Optional[str]:
    if raw_val is None:
        return None
    if isinstance(raw_val, float) and raw_val.is_integer():
        return str(int(raw_val))
    s = str(raw_val).strip()
    return s if s != "" else None


def _normalize_source(raw_source: Optional[str]) -> Optional[str]:
    if not raw_source:
        return None
    collapsed = " ".join(raw_source.strip().split())
    return CANONICAL_SOURCES.get(collapsed.lower(), collapsed)


def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def normalize_mobile(raw_val: Any) -> Tuple[Optional[str], Optional[str]]:
    """Normalize mobile number and return (normalized_value, error_message)."""
    if raw_val is None or str(raw_val).strip() == "":
        return None, None
    s = str(raw_val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    digits = re.sub(r"\D", "", s)
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits, None
    return s, f"Invalid Indian 10-digit mobile number: '{raw_val}'"


def parse_decimal(raw_val: Any, field_label: str) -> Tuple[Decimal, Optional[str]]:
    if raw_val is None or str(raw_val).strip() == "":
        return Decimal("0.000"), None
    try:
        cleaned = str(raw_val).strip().replace(",", "")
        dec = Decimal(cleaned)
        if dec < 0:
            return Decimal("0.000"), f"{field_label} cannot be negative ({raw_val})"
        return dec.quantize(Decimal("0.001")), None
    except (InvalidOperation, ValueError):
        return (
            Decimal("0.000"),
            f"Non-numeric value '{raw_val}' in '{field_label}' (check for shifted Excel validation dropdowns)",
        )


def _detect_header_row(ws) -> int:
    """Detect the customer list header row, prioritizing row 23 (master template) or scanning for Cust ID."""
    for candidate in [23] + [r for r in range(1, min(ws.max_row + 1, 60)) if r != 23]:
        row_vals = [str(ws.cell(candidate, c).value or "").strip().lower() for c in range(1, min(ws.max_column + 1, 20))]
        if any("cust id" in v or "customers name" in v or "customer name" in v for v in row_vals):
            return candidate
    return 1


def _extract_columns(ws, header_row: int) -> List[Dict[str, str]]:
    cols: List[Dict[str, str]] = []
    for c in range(1, min(ws.max_column + 1, 30)):
        val = ws.cell(header_row, c).value
        if val is not None and str(val).strip() != "":
            letter = get_column_letter(c)
            header = str(val).strip()
            cols.append({
                "column_letter": letter,
                "header": header,
                "key": f"{letter}::{header}",
            })
    return cols


def _build_default_mapping(columns: List[Dict[str, str]]) -> Dict[str, Optional[str]]:
    """Build deterministic default column mapping using headers and positional disambiguation for Feb 6/7 slots."""
    mapping: Dict[str, Optional[str]] = {
        "external_customer_id": None,
        "customer_name": None,
        "mobile_number": None,
        "customer_category": None,
        "source": None,
        "inviter_name": None,
        "gold_weight": None,
        "diamond_cts": None,
        "silver_weight": None,
        "invitation_status": None,
        "feb6_attendance": None,
        "feb6_slot": None,
        "feb7_attendance": None,
        "feb7_slot": None,
    }
    mae_cols: List[Dict[str, str]] = []
    for col in columns:
        h = col["header"].lower()
        key = col["key"]
        if "cust id" in h or h == "customer id":
            mapping["external_customer_id"] = key
        elif "customer" in h and "name" in h:
            mapping["customer_name"] = key
        elif "mobile" in h or "phone" in h:
            mapping["mobile_number"] = key
        elif "category" in h:
            mapping["customer_category"] = key
        elif h == "source":
            mapping["source"] = key
        elif "invite person" in h or "inviter" in h or "invited by" in h:
            mapping["inviter_name"] = key
        elif "gold" in h:
            mapping["gold_weight"] = key
        elif "diamond" in h:
            mapping["diamond_cts"] = key
        elif "silver" in h:
            mapping["silver_weight"] = key
        elif "response" in h or "invitation status" in h or "status" in h:
            mapping["invitation_status"] = key
        elif "feb 6" in h or "feb6" in h:
            mapping["feb6_attendance"] = key
        elif "feb 7" in h or "feb7" in h:
            mapping["feb7_attendance"] = key
        elif "m/a/e" in h or "slot" in h:
            mae_cols.append(col)

    if len(mae_cols) >= 1:
        mapping["feb6_slot"] = mae_cols[0]["key"]
    if len(mae_cols) >= 2:
        mapping["feb7_slot"] = mae_cols[1]["key"]
    return mapping


def _extract_section_a(ws) -> List[Dict[str, Any]]:
    targets: List[Dict[str, Any]] = []
    if ws.cell(6, 2).value and str(ws.cell(6, 2).value).strip().lower() == "source":
        for r in range(7, 21):
            src = ws.cell(r, 2).value
            tgt = ws.cell(r, 3).value
            if src is not None:
                targets.append({
                    "row": r,
                    "source": str(src).strip(),
                    "invite_target": tgt if isinstance(tgt, (int, float)) else str(tgt),
                })
    return targets


def _detect_validation_anomalies(ws, header_row: int, columns: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """
    Inspect worksheet data validations and flag inconsistencies with column headings
    rather than silently reinterpreting them.
    """
    col_header_by_letter = {c["column_letter"]: c["header"] for c in columns}
    anomalies: List[Dict[str, Any]] = []
    validated_letters = set()

    for dv in ws.data_validations.dataValidation:
        sqref_str = str(dv.sqref)
        for part in sqref_str.split():
            try:
                min_col, min_row, max_col, max_row = range_boundaries(part)
            except Exception:
                continue
            for col_idx in range(min_col, max_col + 1):
                letter = get_column_letter(col_idx)
                validated_letters.add(letter)
                header = col_header_by_letter.get(letter, "")
                h_lower = header.lower()
                f1 = str(dv.formula1 or "")
                f1_lower = f1.lower()

                # Anomaly 1: Response status list attached to non-status column (e.g. I24:I1023 Diamond - Cts)
                if dv.type == "list" and ("no response" in f1_lower or "confirmed" in f1_lower) and (
                    "diamond" in h_lower or "gold" in h_lower or "silver" in h_lower or "weight" in h_lower or "cts" in h_lower
                ):
                    anomalies.append({
                        "code": "VALIDATION_HEADER_MISMATCH",
                        "severity": "warning",
                        "sqref": sqref_str,
                        "column_letter": letter,
                        "column_header": header,
                        "validation_type": dv.type or "list",
                        "formula1": f1,
                        "message": (
                            f"Excel validation {sqref_str} enforces response choices ({f1}) on column {letter} "
                            f"whose header is '{header}'. Do not enter response text in a numeric column without remapping."
                        ),
                    })

                # Anomaly 2: Whole number restriction on weight column (e.g. J24:J1023 Silver - Weight)
                if dv.type == "whole" and ("weight" in h_lower or "silver" in h_lower or "gold" in h_lower or "diamond" in h_lower):
                    anomalies.append({
                        "code": "WHOLE_NUMBER_ON_WEIGHT_COLUMN",
                        "severity": "warning",
                        "sqref": sqref_str,
                        "column_letter": letter,
                        "column_header": header,
                        "validation_type": dv.type or "whole",
                        "formula1": f1,
                        "message": (
                            f"Excel validation {sqref_str} enforces whole integers (>= {f1}) on column {letter} "
                            f"('{header}'), which prevents decimal weights and may reflect a shifted column layout."
                        ),
                    })

                # Anomaly 3: Source dropdown vs Section A summary codes
                if dv.type == "list" and "source" in h_lower and "other store" in f1_lower:
                    anomalies.append({
                        "code": "SOURCE_DROPDOWN_SUMMARY_DIFF",
                        "severity": "info",
                        "sqref": sqref_str,
                        "column_letter": letter,
                        "column_header": header,
                        "validation_type": dv.type or "list",
                        "formula1": f1,
                        "message": (
                            f"Column {letter} ('{header}') uses 'Other Store 1..7' while Section A summary lists "
                            f"branch codes (TPJ, SLM, CBE, TVL, NGL, TVM, VLY). Verify source mapping."
                        ),
                    })

    # Anomaly 4: Feb 6th lacks attendance dropdown while Feb 7th has it
    feb6_cols = [c for c in columns if "feb 6" in c["header"].lower()]
    feb7_cols = [c for c in columns if "feb 7" in c["header"].lower()]
    if feb6_cols and feb7_cols:
        if feb7_cols[0]["column_letter"] in validated_letters and feb6_cols[0]["column_letter"] not in validated_letters:
            anomalies.append({
                "code": "MISSING_ATTENDANCE_VALIDATION",
                "severity": "info",
                "sqref": f"{feb6_cols[0]['column_letter']}{header_row + 1}:...",
                "column_letter": feb6_cols[0]["column_letter"],
                "column_header": feb6_cols[0]["header"],
                "validation_type": "missing",
                "formula1": None,
                "message": (
                    f"Column {feb7_cols[0]['column_letter']} ('{feb7_cols[0]['header']}') has an Attendance dropdown, "
                    f"whereas Column {feb6_cols[0]['column_letter']} ('{feb6_cols[0]['header']}') is missing attendance validation."
                ),
            })

    return anomalies


def _col_index_from_key(col_key: Optional[str]) -> Optional[int]:
    if not col_key or "::" not in col_key:
        return None
    letter = col_key.split("::", 1)[0].strip()
    try:
        return column_index_from_string(letter)
    except Exception:
        return None


def _read_rows_with_pandas_and_openpyxl(
    ws, header_row: int, columns: List[Dict[str, str]]
) -> Tuple[List[Tuple[int, Dict[str, Any]]], int]:
    """Extract non-empty rows after header_row, using pandas for clean NaN/type normalization."""
    raw_records: List[Dict[str, Any]] = []
    col_keys = [c["key"] for c in columns]
    col_indices = [column_index_from_string(c["column_letter"]) for c in columns]

    blank_skipped = 0
    for r in range(header_row + 1, ws.max_row + 1):
        row_dict: Dict[str, Any] = {"__row_number": r}
        has_value = False
        for key, c_idx in zip(col_keys, col_indices):
            val = ws.cell(r, c_idx).value
            if val is not None and str(val).strip() != "":
                has_value = True
            row_dict[key] = val
        if has_value:
            raw_records.append(row_dict)
        else:
            blank_skipped += 1

    if not raw_records:
        return [], blank_skipped

    import pandas as pd

    df = pd.DataFrame(raw_records)
    cleaned_records: List[Tuple[int, Dict[str, Any]]] = []
    for rec in df.to_dict(orient="records"):
        row_num = int(rec["__row_number"])
        row_clean = {
            k: (None if (v is None or (isinstance(v, float) and pd.isna(v)) or pd.isna(v) is True) else v)
            for k, v in rec.items()
            if k != "__row_number"
        }
        cleaned_records.append((row_num, row_clean))
    return cleaned_records, blank_skipped


def _evaluate_preview_rows(
    db: Session,
    event: Event,
    rows: List[Tuple[int, Dict[str, Any]]],
    column_mapping: Dict[str, Optional[str]],
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    all_db_customers = db.execute(select(Customer)).scalars().all()
    existing_customers = {
        c.external_customer_id: c
        for c in all_db_customers
        if c.external_customer_id
    }
    existing_by_mobile: Dict[str, List[Customer]] = {}
    for c in all_db_customers:
        if c.mobile_number:
            existing_by_mobile.setdefault(c.mobile_number, []).append(c)
    existing_invitations = {
        inv.customer_id: inv
        for inv in db.execute(
            select(Invitation)
            .options(joinedload(Invitation.attendance_records))
            .where(Invitation.event_id == event.id)
        ).unique().scalars().all()
    }

    seen_cust_ids_in_file: Dict[str, int] = {}
    seen_mobiles_in_file: Dict[str, Tuple[int, Optional[str]]] = {}
    evaluated: List[Dict[str, Any]] = []

    stats = {
        "total_non_empty_rows": len(rows),
        "new_count": 0,
        "updated_count": 0,
        "unchanged_count": 0,
        "conflicting_count": 0,
        "rejected_count": 0,
        "employee_matched_count": 0,
        "employee_ambiguous_count": 0,
        "employee_unmatched_count": 0,
        "error_count": 0,
        "warning_count": 0,
    }

    def get_mapped_val(raw_data: Dict[str, Any], field: str) -> Any:
        key = column_mapping.get(field)
        if not key:
            return None
        return raw_data.get(key)

    for row_num, raw_data in rows:
        errors: List[Dict[str, Any]] = []
        warnings: List[Dict[str, Any]] = []

        raw_cid = get_mapped_val(raw_data, "external_customer_id")
        ext_cid = _normalize_cell_str(raw_cid)
        raw_name = get_mapped_val(raw_data, "customer_name")
        cust_name = _normalize_cell_str(raw_name)
        raw_source = get_mapped_val(raw_data, "source")
        source_val = _normalize_source(_normalize_cell_str(raw_source))
        raw_cat = get_mapped_val(raw_data, "customer_category")
        cust_cat = _normalize_cell_str(raw_cat)
        raw_inviter = get_mapped_val(raw_data, "inviter_name")
        inviter_name = _normalize_cell_str(raw_inviter)

        # Validate Cust ID
        if not ext_cid:
            errors.append({"field": "external_customer_id", "code": "MISSING_CUST_ID", "message": "Cust ID is missing"})
        elif not CUST_ID_REGEX.match(ext_cid):
            errors.append({
                "field": "external_customer_id",
                "code": "INVALID_CUST_ID",
                "message": f"Invalid Cust ID format '{ext_cid}'. Expected 3-64 alphanumeric/hyphen/underscore characters.",
            })
        elif ext_cid in seen_cust_ids_in_file:
            errors.append({
                "field": "external_customer_id",
                "code": "DUPLICATE_IN_FILE",
                "message": f"Duplicate Cust ID '{ext_cid}' in workbook (first seen on row {seen_cust_ids_in_file[ext_cid]})",
            })
        else:
            seen_cust_ids_in_file[ext_cid] = row_num

        if not cust_name:
            errors.append({"field": "customer_name", "code": "MISSING_CUSTOMER_NAME", "message": "Customers Name is required"})
        if not source_val:
            errors.append({"field": "source", "code": "MISSING_SOURCE", "message": "Source is required"})

        norm_mobile, mobile_err = normalize_mobile(get_mapped_val(raw_data, "mobile_number"))
        if mobile_err:
            errors.append({"field": "mobile_number", "code": "INVALID_MOBILE", "message": mobile_err})
        elif not norm_mobile:
            warnings.append({"field": "mobile_number", "code": "MISSING_MOBILE", "message": "Mobile number is missing"})
        else:
            if norm_mobile in seen_mobiles_in_file:
                prev_row, prev_cid = seen_mobiles_in_file[norm_mobile]
                if prev_cid != ext_cid:
                    warnings.append({
                        "field": "mobile_number",
                        "code": "DUPLICATE_MOBILE_IN_FILE",
                        "message": f"Mobile number '{norm_mobile}' also appears on row {prev_row} (Cust ID {prev_cid or '?'})",
                    })
            else:
                seen_mobiles_in_file[norm_mobile] = (row_num, ext_cid)

            db_mob_matches = existing_by_mobile.get(norm_mobile, [])
            other_db_custs = [c for c in db_mob_matches if c.external_customer_id != ext_cid]
            if other_db_custs:
                warnings.append({
                    "field": "mobile_number",
                    "code": "EXISTING_MOBILE_MATCH",
                    "message": f"Mobile '{norm_mobile}' already belongs to DB customer {other_db_custs[0].customer_name} ({other_db_custs[0].external_customer_id or other_db_custs[0].id})",
                })

        if not cust_cat:
            warnings.append({"field": "customer_category", "code": "MISSING_CATEGORY", "message": "Cust Category is missing"})

        gold_wt, g_err = parse_decimal(get_mapped_val(raw_data, "gold_weight"), "Gold - Weight")
        diamond_cts, d_err = parse_decimal(get_mapped_val(raw_data, "diamond_cts"), "Diamond - Cts")
        silver_wt, s_err = parse_decimal(get_mapped_val(raw_data, "silver_weight"), "Silver - Weight")
        for fld, msg in [("gold_weight", g_err), ("diamond_cts", d_err), ("silver_weight", s_err)]:
            if msg:
                errors.append({"field": fld, "code": "INVALID_NUMERIC", "message": msg})

        # Invitation status
        raw_inv_stat = get_mapped_val(raw_data, "invitation_status")
        inv_status = "No response"
        if raw_inv_stat is not None and str(raw_inv_stat).strip() != "":
            mapped_stat = ALLOWED_INVITATION_STATUS.get(str(raw_inv_stat).strip().lower())
            if not mapped_stat:
                warnings.append({
                    "field": "invitation_status",
                    "code": "UNKNOWN_INVITATION_STATUS",
                    "message": f"Unrecognized invitation status '{raw_inv_stat}'; defaulting to 'No response'",
                })
            else:
                inv_status = mapped_stat

        # Attendance Feb 6 & Feb 7
        def parse_att_pair(att_field: str, slot_field: str, label: str) -> Tuple[Optional[str], Optional[str]]:
            raw_a = get_mapped_val(raw_data, att_field)
            raw_s = get_mapped_val(raw_data, slot_field)
            a_val = None
            s_val = None
            if raw_a is not None and str(raw_a).strip() != "":
                a_val = ALLOWED_ATTENDANCE.get(str(raw_a).strip().lower())
                if not a_val:
                    errors.append({
                        "field": att_field,
                        "code": "INVALID_ATTENDANCE",
                        "message": f"Invalid {label} attendance status '{raw_a}' (expected Attended / No-show / Not applicable)",
                    })
            if raw_s is not None and str(raw_s).strip() != "":
                s_val = ALLOWED_TIME_SLOTS.get(str(raw_s).strip().lower())
                if not s_val:
                    errors.append({
                        "field": slot_field,
                        "code": "INVALID_TIME_SLOT",
                        "message": f"Invalid {label} M/A/E time slot '{raw_s}' (expected M/Morning, A/Afternoon, E/Evening)",
                    })
            return a_val, s_val

        feb6_att, feb6_slot = parse_att_pair("feb6_attendance", "feb6_slot", "Feb 6th")
        feb7_att, feb7_slot = parse_att_pair("feb7_attendance", "feb7_slot", "Feb 7th")

        # Employee name matching
        emp_match = match_employee_name(db, inviter_name)
        if emp_match.status == "matched":
            stats["employee_matched_count"] += 1
        elif emp_match.status == "ambiguous":
            stats["employee_ambiguous_count"] += 1
            warnings.append({
                "field": "inviter_name",
                "code": "AMBIGUOUS_EMPLOYEE",
                "message": emp_match.reason,
            })
        else:
            stats["employee_unmatched_count"] += 1
            warnings.append({
                "field": "inviter_name",
                "code": "UNMATCHED_EMPLOYEE",
                "message": emp_match.reason,
            })

        # Classification: rejected | conflicting | new | updated | unchanged
        changes: Dict[str, Any] = {}
        if errors:
            classification = "rejected"
            stats["rejected_count"] += 1
        else:
            existing_cust = existing_customers.get(ext_cid) if ext_cid else None
            if not existing_cust:
                classification = "new"
                stats["new_count"] += 1
            else:
                # Check for identity conflict (e.g. completely different customer name for same external Cust ID)
                if existing_cust.customer_name.strip().lower() != cust_name.strip().lower():
                    classification = "conflicting"
                    stats["conflicting_count"] += 1
                    warnings.append({
                        "field": "customer_name",
                        "code": "CUSTOMER_NAME_CONFLICT",
                        "message": f"Cust ID '{ext_cid}' belongs to '{existing_cust.customer_name}' in DB, but Excel has '{cust_name}'",
                    })
                    changes["customer_name"] = {"before": existing_cust.customer_name, "after": cust_name}
                else:
                    # Compare updateable fields
                    if norm_mobile and norm_mobile != existing_cust.mobile_number:
                        changes["mobile_number"] = {"before": existing_cust.mobile_number, "after": norm_mobile}
                    if cust_cat and cust_cat != existing_cust.customer_category:
                        changes["customer_category"] = {"before": existing_cust.customer_category, "after": cust_cat}
                    if gold_wt != existing_cust.gold_weight:
                        changes["gold_weight"] = {"before": str(existing_cust.gold_weight), "after": str(gold_wt)}
                    if diamond_cts != existing_cust.diamond_cts:
                        changes["diamond_cts"] = {"before": str(existing_cust.diamond_cts), "after": str(diamond_cts)}
                    if silver_wt != existing_cust.silver_weight:
                        changes["silver_weight"] = {"before": str(existing_cust.silver_weight), "after": str(silver_wt)}

                    existing_inv = existing_invitations.get(existing_cust.id)
                    if not existing_inv:
                        changes["invitation"] = {"before": None, "after": f"New invitation for event {event.event_code}"}
                    else:
                        if source_val and source_val != existing_inv.source:
                            changes["source"] = {"before": existing_inv.source, "after": source_val}
                        if inviter_name and inviter_name != existing_inv.original_inviter_name:
                            changes["original_inviter_name"] = {"before": existing_inv.original_inviter_name, "after": inviter_name}
                        if raw_inv_stat is not None and str(raw_inv_stat).strip() != "" and inv_status != existing_inv.invitation_status:
                            changes["invitation_status"] = {"before": existing_inv.invitation_status, "after": inv_status}

                        att_by_date = {a.event_date: a for a in existing_inv.attendance_records}
                        d1 = event.start_date or date(2027, 2, 6)
                        d2 = event.end_date or date(2027, 2, 7)
                        if feb6_att and (d1 not in att_by_date or att_by_date[d1].attendance_status != feb6_att or att_by_date[d1].time_slot != feb6_slot):
                            changes["feb6_attendance"] = {
                                "before": f"{att_by_date[d1].attendance_status} ({att_by_date[d1].time_slot})" if d1 in att_by_date else None,
                                "after": f"{feb6_att} ({feb6_slot})",
                            }
                        if feb7_att and (d2 not in att_by_date or att_by_date[d2].attendance_status != feb7_att or att_by_date[d2].time_slot != feb7_slot):
                            changes["feb7_attendance"] = {
                                "before": f"{att_by_date[d2].attendance_status} ({att_by_date[d2].time_slot})" if d2 in att_by_date else None,
                                "after": f"{feb7_att} ({feb7_slot})",
                            }

                    if changes:
                        classification = "updated"
                        stats["updated_count"] += 1
                    else:
                        classification = "unchanged"
                        stats["unchanged_count"] += 1

        stats["error_count"] += len(errors)
        stats["warning_count"] += len(warnings)

        evaluated.append({
            "row_number": row_num,
            "classification": classification,
            "external_customer_id": ext_cid,
            "customer_name": cust_name,
            "mobile_number": norm_mobile,
            "customer_category": cust_cat,
            "source": source_val,
            "original_inviter_name": inviter_name,
            "employee_match_status": emp_match.status,
            "matched_employee_id": emp_match.employee.id if emp_match.employee else None,
            "matched_employee_name": emp_match.employee.employee_name if emp_match.employee else None,
            "candidate_employees": [
                {"id": c.id, "employee_code": c.employee_code, "employee_name": c.employee_name, "branch_id": c.current_branch_id}
                for c in emp_match.candidates
            ],
            "invitation_status": inv_status,
            "gold_weight": str(gold_wt),
            "diamond_cts": str(diamond_cts),
            "silver_weight": str(silver_wt),
            "feb6_attendance": feb6_att,
            "feb6_slot": feb6_slot,
            "feb7_attendance": feb7_att,
            "feb7_slot": feb7_slot,
            "errors": errors,
            "warnings": warnings,
            "changes": changes,
            "raw_data": {k: (str(v) if v is not None else None) for k, v in raw_data.items()},
        })

    return evaluated, stats


def preview_excel_import(
    db: Session,
    *,
    event_id: int,
    file_name: str,
    content: bytes,
    user_id: int,
    sheet_name: Optional[str] = None,
    header_row: Optional[int] = None,
    custom_mapping: Optional[Dict[str, Optional[str]]] = None,
) -> ImportBatch:
    event = db.get(Event, event_id)
    if not event:
        raise NotFoundException("Event", event_id)

    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    except Exception as exc:
        raise BadRequestException(f"Unable to parse Excel file '{file_name}': {exc}")

    detected_sheets = list(wb.sheetnames)
    if not detected_sheets:
        raise BadRequestException("Uploaded workbook contains no worksheets")

    selected_sheet = sheet_name if sheet_name and sheet_name in detected_sheets else (
        "Guest Tracker" if "Guest Tracker" in detected_sheets else detected_sheets[0]
    )
    ws = wb[selected_sheet]

    resolved_header_row = header_row or _detect_header_row(ws)
    columns = _extract_columns(ws, resolved_header_row)
    if not columns:
        raise BadRequestException(f"No column headers detected on row {resolved_header_row} of sheet '{selected_sheet}'")

    col_mapping = custom_mapping if custom_mapping is not None else _build_default_mapping(columns)
    anomalies = _detect_validation_anomalies(ws, resolved_header_row, columns)
    section_a = _extract_section_a(ws)
    rows, blank_skipped = _read_rows_with_pandas_and_openpyxl(ws, resolved_header_row, columns)

    evaluated_rows, stats = _evaluate_preview_rows(db, event, rows, col_mapping)
    stats["blank_rows_skipped"] = blank_skipped

    file_hash = compute_sha256(content)
    batch = ImportBatch(
        event_id=event.id,
        import_type="master_tracker",
        file_name=file_name,
        file_hash=file_hash,
        sheet_name=selected_sheet,
        status="previewed",
        column_mapping=col_mapping,
        validation_anomalies=anomalies,
        summary_stats=stats,
        preview_payload={
            "detected_sheets": detected_sheets,
            "header_row": resolved_header_row,
            "detected_columns": columns,
            "section_a_targets": section_a,
            "rows": evaluated_rows,
            # Store minimal re-parse capability via rows/columns
        },
        uploaded_by_user_id=user_id,
    )
    db.add(batch)
    db.flush()

    log_audit(
        db,
        user_id=user_id,
        action="excel_import_previewed",
        module="imports",
        entity_type="import_batch",
        entity_id=batch.id,
        details={"file_name": file_name, "sheet": selected_sheet, "summary": stats},
    )
    db.commit()
    db.refresh(batch)
    return batch


def remap_preview_batch(
    db: Session,
    *,
    batch_id: int,
    column_mapping: Dict[str, Optional[str]],
    user_id: int,
) -> ImportBatch:
    batch = db.get(ImportBatch, batch_id)
    if not batch:
        raise NotFoundException("ImportBatch", batch_id)
    if batch.status == "confirmed":
        raise BadRequestException("Cannot remap an already confirmed import batch")

    event = db.get(Event, batch.event_id)
    payload = batch.preview_payload or {}
    existing_rows = payload.get("rows", [])
    rows_input = [(int(r["row_number"]), r.get("raw_data", {})) for r in existing_rows]

    evaluated_rows, stats = _evaluate_preview_rows(db, event, rows_input, column_mapping)
    stats["blank_rows_skipped"] = (batch.summary_stats or {}).get("blank_rows_skipped", 0)

    batch.column_mapping = column_mapping
    batch.summary_stats = stats
    payload["rows"] = evaluated_rows
    batch.preview_payload = payload

    log_audit(
        db,
        user_id=user_id,
        action="excel_import_remapped",
        module="imports",
        entity_type="import_batch",
        entity_id=batch.id,
        details={"column_mapping": column_mapping},
    )
    db.commit()
    db.refresh(batch)
    return batch


def _apply_confirmed_import_rows(
    db: Session,
    *,
    batch: ImportBatch,
    event: Event,
    rows: list[dict[str, Any]],
    d1: date,
    d2: date,
    user_id: int,
    conflict_strategy: str,
) -> dict[str, Any]:
    """Apply previewed import rows into customer, invitation, and attendance tables."""
    applied_new = 0
    applied_updated = 0
    skipped_unchanged = 0
    skipped_conflicts = 0
    rejected_count = 0

    for row in rows:
        row_num = row["row_number"]
        classification = row["classification"]

        # Log row-level errors and warnings into import_row_errors
        for err in row.get("errors", []):
            db.add(
                ImportRowError(
                    import_batch_id=batch.id,
                    row_number=row_num,
                    severity="error",
                    field_name=err.get("field"),
                    error_code=err.get("code", "VALIDATION_ERROR"),
                    message=err.get("message", "Validation failed"),
                    raw_row_data=row.get("raw_data", {}),
                )
            )
        for warn in row.get("warnings", []):
            db.add(
                ImportRowError(
                    import_batch_id=batch.id,
                    row_number=row_num,
                    severity="warning",
                    field_name=warn.get("field"),
                    error_code=warn.get("code", "VALIDATION_WARNING"),
                    message=warn.get("message", "Warning"),
                    raw_row_data=row.get("raw_data", {}),
                )
            )

        if classification == "rejected":
            rejected_count += 1
            db.add(
                ImportChangeLog(
                    import_batch_id=batch.id,
                    row_number=row_num,
                    entity_type="customer",
                    entity_id=None,
                    action="rejected",
                    diff_payload={"errors": row.get("errors", [])},
                )
            )
            continue

        if classification == "unchanged":
            skipped_unchanged += 1
            db.add(
                ImportChangeLog(
                    import_batch_id=batch.id,
                    row_number=row_num,
                    entity_type="customer",
                    entity_id=None,
                    action="unchanged",
                    diff_payload={"external_customer_id": row["external_customer_id"]},
                )
            )
            continue

        if classification == "conflicting" and conflict_strategy == "skip_conflicts":
            skipped_conflicts += 1
            db.add(
                ImportChangeLog(
                    import_batch_id=batch.id,
                    row_number=row_num,
                    entity_type="customer",
                    entity_id=None,
                    action="conflict",
                    diff_payload=row.get("changes", {}),
                )
            )
            continue

        ext_cid = row["external_customer_id"]
        cust = db.execute(select(Customer).where(Customer.external_customer_id == ext_cid)).scalar_one_or_none()
        if not cust:
            cust = Customer(
                external_customer_id=ext_cid,
                customer_name=row["customer_name"],
                mobile_number=row["mobile_number"],
                customer_category=row["customer_category"],
                gold_weight=Decimal(row["gold_weight"]),
                diamond_cts=Decimal(row["diamond_cts"]),
                silver_weight=Decimal(row["silver_weight"]),
            )
            db.add(cust)
            db.flush()
            applied_new += 1
            action_taken = "new"
        else:
            if conflict_strategy == "overwrite_with_audit" or classification != "conflicting":
                if row["customer_name"] and conflict_strategy == "overwrite_with_audit":
                    cust.customer_name = row["customer_name"]
                if row["mobile_number"]:
                    cust.mobile_number = row["mobile_number"]
                if row["customer_category"]:
                    cust.customer_category = row["customer_category"]
                cust.gold_weight = Decimal(row["gold_weight"])
                cust.diamond_cts = Decimal(row["diamond_cts"])
                cust.silver_weight = Decimal(row["silver_weight"])
            applied_updated += 1
            action_taken = "updated"

        # Invitation upsert (idempotent per event + customer)
        inv = db.execute(
            select(Invitation).where(Invitation.event_id == event.id, Invitation.customer_id == cust.id)
        ).scalar_one_or_none()

        matched_emp_id = row.get("matched_employee_id")
        matched_emp = db.get(Employee, matched_emp_id) if matched_emp_id else None
        match_status = row.get("employee_match_status", "unmatched")

        if not inv:
            inv = Invitation(
                event_id=event.id,
                customer_id=cust.id,
                source=row["source"],
                inviting_employee_id=matched_emp.id if matched_emp else None,
                original_inviter_name=row.get("original_inviter_name"),
                inviting_branch_id=matched_emp.current_branch_id if matched_emp else None,
                invitation_status=row.get("invitation_status", "No response"),
                match_status=match_status,
                is_personal_invitation=True,
                source_import_id=batch.id,
            )
            db.add(inv)
            db.flush()
        else:
            if row["source"]:
                inv.source = row["source"]
            if row.get("original_inviter_name"):
                inv.original_inviter_name = row["original_inviter_name"]
            # Preserve historical inviting_branch_id if already attributed; only fill if currently null
            if inv.inviting_employee_id is None and matched_emp is not None:
                inv.inviting_employee_id = matched_emp.id
                inv.inviting_branch_id = matched_emp.current_branch_id
                inv.match_status = "matched"
            if row.get("invitation_status") and row.get("invitation_status") != "No response":
                inv.invitation_status = row["invitation_status"]
            inv.source_import_id = batch.id

        # Separate attendance records for Feb 6 and Feb 7
        for ev_date, att_key, slot_key in [
            (d1, "feb6_attendance", "feb6_slot"),
            (d2, "feb7_attendance", "feb7_slot"),
        ]:
            att_status = row.get(att_key)
            slot_val = row.get(slot_key)
            if att_status:
                att_rec = db.execute(
                    select(EventAttendance).where(
                        EventAttendance.invitation_id == inv.id,
                        EventAttendance.event_date == ev_date,
                    )
                ).scalar_one_or_none()
                if not att_rec:
                    db.add(
                        EventAttendance(
                            invitation_id=inv.id,
                            event_date=ev_date,
                            attendance_status=att_status,
                            time_slot=slot_val,
                            recorded_by_user_id=user_id,
                        )
                    )
                else:
                    att_rec.attendance_status = att_status
                    att_rec.time_slot = slot_val
                    att_rec.recorded_by_user_id = user_id

        db.add(
            ImportChangeLog(
                import_batch_id=batch.id,
                row_number=row_num,
                entity_type="customer",
                entity_id=cust.id,
                action=action_taken,
                diff_payload=row.get("changes", {}),
            )
        )

    final_stats = dict(batch.summary_stats or {})
    final_stats.update({
        "applied_new": applied_new,
        "applied_updated": applied_updated,
        "skipped_unchanged": skipped_unchanged,
        "skipped_conflicts": skipped_conflicts,
        "rejected_count": rejected_count,
    })
    return final_stats


def confirm_import_batch(
    db: Session,
    *,
    batch_id: int,
    user_id: int,
    conflict_strategy: str = "skip_conflicts",
) -> ImportBatch:
    batch = db.get(ImportBatch, batch_id)
    if not batch:
        raise NotFoundException("ImportBatch", batch_id)
    if batch.status == "confirmed":
        raise BadRequestException("This import batch has already been confirmed")

    event = db.get(Event, batch.event_id)
    payload = batch.preview_payload or {}
    rows = payload.get("rows", [])

    d1 = event.start_date or date(2027, 2, 6)
    d2 = event.end_date or date(2027, 2, 7)

    try:
        final_stats = _apply_confirmed_import_rows(
            db,
            batch=batch,
            event=event,
            rows=rows,
            d1=d1,
            d2=d2,
            user_id=user_id,
            conflict_strategy=conflict_strategy,
        )
        batch.summary_stats = final_stats
        batch.status = "confirmed"
        batch.confirmed_at = datetime.now(timezone.utc)

        log_audit(
            db,
            user_id=user_id,
            action="excel_import_confirmed",
            module="imports",
            entity_type="import_batch",
            entity_id=batch.id,
            details=final_stats,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException("Import aborted cleanly due to a conflicting duplicate record in the database.") from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(batch)
    return batch


def generate_template_workbook(include_demo_rows: bool = False) -> bytes:
    """Generate a clean PSM HNI Invite Tracker formatted Excel workbook (synthetic demo rows optional)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Guest Tracker"

    ws["B2"] = "Pothys Swarna Mahal HNI Invite Tracker"
    ws.merge_cells("B2:G2")
    ws["B3"] = "Customers Tracker"
    ws["B5"] = "Invite progress by source"

    sec_a_headers = ["Source", "Invite target", "Personal Invitation", "Confirmed Cust", "Gold -  Weight", "Diamond - Cts"]
    for idx, h in enumerate(sec_a_headers, start=2):
        ws.cell(6, idx, h)

    sec_a_rows = [
        ("Chromepet", 300), ("Padi", 300), ("PNM", 100), ("KPM", 50), ("Pondy", 30),
        ("TPJ", 10), ("SLM", 10), ("CBE", 10), ("TVL", 10), ("NGL", 10), ("TVM", 10), ("VLY", 10),
        ("Other marketing", 150),
    ]
    for idx, (src, tgt) in enumerate(sec_a_rows, start=7):
        ws.cell(idx, 2, src)
        ws.cell(idx, 3, tgt)
        ws.cell(idx, 4, 0)
        ws.cell(idx, 5, 0)
        ws.cell(idx, 6, 0)
        ws.cell(idx, 7, 0)

    ws.cell(20, 2, "Total")
    ws.cell(20, 3, 1000)
    ws.cell(20, 4, "=SUM(D7:D19)")
    ws.cell(20, 5, "=SUM(E7:E19)")
    ws.cell(20, 6, "=SUM(F7:F19)")
    ws.cell(20, 7, "=SUM(G7:G19)")

    ws["B22"] = "Customers list"
    headers = [
        "Cust ID", "Customers Name", "Mobile number", "Cust Category", "Source",
        "Cust Invite person", "Gold -  Weight", "Diamond - Cts", "Silver - Weight",
        "Feb 6th ", "M/A/E (Morning/Afternoon/Evening)", "Feb 7th ", "M/A/E (Morning/Afternoon/Evening)",
    ]
    for idx, h in enumerate(headers, start=2):
        ws.cell(23, idx, h)

    dv_cat = DataValidation(type="list", formula1='"New HNI,Existing Swarna Mahal customer,Pothys textile HNI,Top vendor,Other"', allow_blank=False)
    dv_src = DataValidation(type="list", formula1='"Chromepet,Padi,PNM,KPM,Pondy,TPJ,SLM,CBE,TVL,NGL,TVM,VLY,Other marketing"', allow_blank=False)
    dv_att = DataValidation(type="list", formula1='"Attended,No-show,Not applicable"', allow_blank=True)
    ws.add_data_validation(dv_cat)
    ws.add_data_validation(dv_src)
    ws.add_data_validation(dv_att)
    dv_cat.add("E24:E1023")
    dv_src.add("F24:F1023")
    dv_att.add("K24:K1023")
    dv_att.add("M24:M1023")

    if include_demo_rows:
        sample_rows = [
            ("SYN-XLS-201", "Kalyani Natarajan (Test)", "9842001101", "New HNI", "Chromepet", "Arjun Nair", 110.5, 2.4, 150, "Attended", "Morning", "Not applicable", None),
            ("SYN-XLS-202", "Prakash Rajagopal (Test)", "9842001102", "Existing Swarna Mahal customer", "Padi", "Karthik S", 85.0, 1.1, 0, "Not applicable", None, "Attended", "Evening"),
            ("SYN-XLS-203", "Deepa Srinivasan (Test)", "9842001103", "Top vendor", "PNM", "Unknown Inviter", 210.0, 5.2, 300, "Attended", "Afternoon", "Attended", "Afternoon"),
        ]
        for r_idx, row_vals in enumerate(sample_rows, start=24):
            for c_offset, v in enumerate(row_vals):
                ws.cell(r_idx, 2 + c_offset, v)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
