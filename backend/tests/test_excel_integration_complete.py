import io
import openpyxl
from sqlalchemy.exc import IntegrityError

from tests.conftest import auth_headers


def _make_workbook_bytes(sheets: dict[str, list[tuple]]) -> bytes:
    wb = openpyxl.Workbook()
    first = True
    for sheet_name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(sheet_name)
        first = False
        ws.title = sheet_name
        headers = [
            "Cust ID",
            "Customers Name",
            "Mobile number",
            "Cust Category",
            "Source",
            "Cust Invite person",
            "Gold -  Weight",
            "Diamond - Cts",
            "Silver - Weight",
            "Feb 6th ",
            "M/A/E (Morning/Afternoon/Evening)",
            "Feb 7th ",
            "M/A/E (Morning/Afternoon/Evening)",
        ]
        for idx, h in enumerate(headers, start=2):
            ws.cell(23, idx, h)
        for r_offset, row in enumerate(rows):
            for c_offset, val in enumerate(row):
                ws.cell(24 + r_offset, 2 + c_offset, val)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_excel_normalization_duplicate_warnings_csv_export_and_live_dashboard_sync(client, monkeypatch):
    hdrs = auth_headers(client)
    event_id = client.get("/api/v1/events", headers=hdrs).json()[0]["id"]

    wb_bytes = _make_workbook_bytes({
        "Guest Tracker": [
            # Numeric float Cust ID, space/case source ("  chromepet "), comma numeric decimal, valid match ("Arjun Nair")
            (10045.0, "Radhika Venkat", "9840555001", "New HNI", "  chromepet ", "  arjun nair ", "1,250.50", "2.5", "0", "Attended", "Morning", None, None),
            # Duplicate mobile number in same workbook + unmatched employee -> warning
            ("XLS-10046", "Suresh Venkat", "9840555001", "Other", "padi", "No Such Staff", "50", "0", "0", None, None, "Attended", "Evening"),
            # Invalid Cust ID -> rejected row
            ("BAD ID!", "Broken Row", "123", "Other", "Chromepet", "Arjun Nair", "10", "0", "0", None, None, None, None),
        ],
        "Notes": [("Internal note",)],
    })

    prev_resp = client.post(
        "/api/v1/imports/preview",
        headers=hdrs,
        data={"event_id": str(event_id), "sheet_name": "Guest Tracker", "header_row": "23"},
        files={"file": ("multi_sheet.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert prev_resp.status_code == 200, prev_resp.text
    prev = prev_resp.json()
    batch_id = prev["batch_id"]
    assert prev["detected_sheets"] == ["Guest Tracker", "Notes"]
    assert prev["summary"]["new_count"] == 2
    assert prev["summary"]["rejected_count"] == 1

    rows_by_id = {r["external_customer_id"]: r for r in prev["rows"]}
    assert "10045" in rows_by_id
    assert rows_by_id["10045"]["source"] == "Chromepet"
    assert rows_by_id["10045"]["customer_name"] == "Radhika Venkat"

    dup_mob_codes = [w["code"] for w in rows_by_id["XLS-10046"]["warnings"]]
    assert "DUPLICATE_MOBILE_IN_FILE" in dup_mob_codes
    assert "UNMATCHED_EMPLOYEE" in dup_mob_codes
    assert rows_by_id["XLS-10046"]["source"] == "Padi"

    # CSV error report works even before confirming batch
    pre_csv = client.get(f"/api/v1/imports/{batch_id}/errors?export=csv", headers=hdrs)
    assert pre_csv.status_code == 200
    assert "text/csv" in pre_csv.headers["content-type"]
    assert "INVALID_CUST_ID" in pre_csv.text
    assert "DUPLICATE_MOBILE_IN_FILE" in pre_csv.text

    # Confirm import persists valid rows + logs errors
    conf_resp = client.post(
        f"/api/v1/imports/{batch_id}/confirm",
        headers=hdrs,
        json={"conflict_strategy": "skip_conflicts"},
    )
    assert conf_resp.status_code == 200, conf_resp.text
    conf = conf_resp.json()
    assert conf["status"] == "confirmed"
    assert conf["summary"]["applied_new"] == 2
    assert conf["summary"]["rejected_count"] == 1

    # Persisted ImportRowError CSV download after confirmation
    post_csv = client.get(f"/api/v1/imports/{batch_id}/errors?export=csv", headers=hdrs)
    assert post_csv.status_code == 200
    assert "INVALID_CUST_ID" in post_csv.text

    # Batch history lists confirmed import
    batches = client.get("/api/v1/imports", headers=hdrs).json()
    assert any(b["id"] == batch_id and b["status"] == "confirmed" for b in batches)

    # Dashboard reflects live DB totals including total_customers & total_employees
    dash = client.get("/api/v1/reports/dashboard", headers=hdrs).json()
    assert dash["kpis"]["total_customers"] >= 2
    assert dash["kpis"]["total_employees"] >= 1
    radhika_rows = [c for c in client.get("/api/v1/customers?search=Radhika", headers=hdrs).json()["items"] if c["customer_name"] == "Radhika Venkat"]
    assert len(radhika_rows) == 1
    assert radhika_rows[0]["gold_weight"] == "1250.500"

    # Repeated import of same file produces 0 duplicates
    second_prev = client.post(
        "/api/v1/imports/preview",
        headers=hdrs,
        data={"event_id": str(event_id)},
        files={"file": ("multi_sheet.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ).json()
    assert second_prev["summary"]["new_count"] == 0
    assert second_prev["summary"]["unchanged_count"] == 2

    # Rollback safety check if confirm encounters DB IntegrityError
    wb_single = _make_workbook_bytes({
        "Guest Tracker": [("UNIQUE-ROLLBACK-1", "Rollback Cust", "9840555999", "New HNI", "Chromepet", "Arjun Nair", "10", "0", "0", None, None, None, None)]
    })
    prev_rb = client.post(
        "/api/v1/imports/preview",
        headers=hdrs,
        data={"event_id": str(event_id)},
        files={"file": ("rb.xlsx", wb_single, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ).json()

    from app.services import excel_import_service
    orig_log = excel_import_service.log_audit

    def _fail_audit(*args, **kwargs):
        raise IntegrityError("INSERT INTO customers ...", {}, Exception("simulated unique violation"))

    monkeypatch.setattr(excel_import_service, "log_audit", _fail_audit)
    err_conf = client.post(f"/api/v1/imports/{prev_rb['batch_id']}/confirm", headers=hdrs, json={})
    monkeypatch.setattr(excel_import_service, "log_audit", orig_log)
    assert err_conf.status_code == 409
    assert client.get("/api/v1/customers?search=UNIQUE-ROLLBACK-1", headers=hdrs).json()["items"] == []
