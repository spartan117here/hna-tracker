import gc
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import unquote

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.exceptions import BadRequestException
from app.database.base import Base
from app.database.session import get_db
from app.main import _run_reconcile_cycle, create_app
from app.models.customers import Customer, EventAttendance, Invitation
from app.models.events import Event
from app.models.organization import Branch, Employee
from app.models.sync import SheetSnapshot, SheetSnapshotCell, SheetSyncRun, SheetSyncSource
from app.services import google_sheets_client as gs_mod
from app.services.google_sheets_client import GoogleSheetsClient, set_google_sheets_client_override
from app.services.google_sheets_sync_service import (
    _build_full_snapshot_artifacts,
    _source_sync_guard,
    process_webhook_changes,
    reconcile_source,
)
from app.services.seed_service import seed_initial_data
from tests.conftest import auth_headers


def _make_large_guest_grid(num_guests: int = 1000, invited_bump: int = 0) -> Dict[str, List[List[Any]]]:
    unformatted: List[List[Any]] = [[] for _ in range(22)]
    formulas: List[List[Any]] = [[] for _ in range(22)]

    unformatted[4] = ["", "Invite progress by source"]
    unformatted[5] = ["", "Source", "Invite target", "Personal Invitation", "Confirmed Cust", "Gold -  Weight", "Diamond - Cts"]
    unformatted[6] = ["", "Chromepet", 300, num_guests + invited_bump, num_guests // 2, 12500.5, 180.25]
    unformatted[7] = ["", "Padi", 300, 0, 0, 0, 0]
    unformatted[19] = ["", "Total", 600, num_guests + invited_bump, num_guests // 2, 12500.5, 180.25]

    formulas[19] = ["", "Total", 600, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"]

    # Section B header row 23 (index 22)
    unformatted.append([
        None,
        "Cust ID",
        "Customers Name",
        "Mobile number",
        "Cust Category",
        "Source",
        "Cust Invite person",
        "Gold -  Weight",
        "Diamond - Cts",
        "Silver - Weight",
        "Feb 6th",
        "M/A/E",
        "Feb 7th",
        "M/A/E",
    ])
    for idx in range(1, num_guests + 1):
        att6 = "Attended" if idx % 2 == 0 else None
        slot6 = "Morning" if idx % 2 == 0 else None
        unformatted.append([
            None,
            f"MEM-{idx:04d}",
            f"Guest Customer {idx:04d}",
            f"98400{idx:05d}",
            "New HNI",
            "Chromepet",
            "Staff Advisor",
            f"{10 + (idx % 50)}.25",
            f"{(idx % 5) + 0.5}",
            "5.0",
            att6,
            slot6,
            None,
            None,
        ])
    return {"unformatted": unformatted, "formulas": formulas}


class _MockHttpResponse:
    def __init__(self, status_code: int, payload: Any, reason: str = "OK") -> None:
        self.status_code = status_code
        self.reason = reason
        self._payload = payload
        self.content = json.dumps(payload).encode("utf-8") if not isinstance(payload, (bytes, str)) else (
            payload if isinstance(payload, bytes) else payload.encode("utf-8")
        )

    def json(self) -> Any:
        return self._payload


def _install_mock_authorized_session(
    monkeypatch,
    *,
    spreadsheet_id: str,
    worksheet_name: str,
    grid_state: Dict[str, Any],
    scripted_failures: List[tuple[int, str, str]] | None = None,
):
    dummy_sa = json.dumps({
        "type": "service_account",
        "client_email": "hna-test@example.iam.gserviceaccount.com",
        "private_key_id": "test-key-1",
        "private_key": "-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----\n",
    })
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", dummy_sa)
    monkeypatch.setenv("GOOGLE_SHEETS_SYNC_ENABLED", "true")
    get_settings.cache_clear()

    stats = {"session_creations": 0, "refresh_calls": 0, "requests": [], "closed": 0}
    failures_queue = list(scripted_failures or [])

    class _DummyCreds:
        def __init__(self):
            self.valid = True

        def refresh(self, _req):
            stats["refresh_calls"] += 1
            self.valid = True

    class _DummySession:
        def __init__(self, creds):
            stats["session_creations"] += 1
            self.creds = creds

        def mount(self, _prefix, _adapter):
            pass

        def close(self):
            stats["closed"] += 1

        def get(self, url: str, params: Dict[str, Any] | None = None, timeout=None):
            stats["requests"].append({"url": url, "params": dict(params or {}), "timeout": timeout})
            if failures_queue:
                code, msg, api_status = failures_queue.pop(0)
                return _MockHttpResponse(
                    code,
                    {"error": {"code": code, "message": msg, "status": api_status}},
                    reason=api_status,
                )

            if "/values/" not in url:
                return _MockHttpResponse(
                    200,
                    {
                        "spreadsheetId": spreadsheet_id,
                        "properties": {"title": "PSM HNI Invite Tracker"},
                        "sheets": [
                            {
                                "properties": {
                                    "sheetId": 1293369854,
                                    "title": worksheet_name,
                                    "gridProperties": {
                                        "rowCount": grid_state.get("grid_rows", 50000),
                                        "columnCount": grid_state.get("grid_cols", 100),
                                    },
                                }
                            }
                        ],
                    },
                )

            render = (params or {}).get("valueRenderOption", "UNFORMATTED_VALUE")
            req_range = unquote(url.split("/values/", 1)[1])
            vals = (
                grid_state["formulas"]
                if render == "FORMULA"
                else grid_state["unformatted"]
            )
            return _MockHttpResponse(
                200,
                {
                    "range": req_range if "!" in req_range else f"'{worksheet_name}'!A1:Z{len(vals)}",
                    "values": vals,
                },
            )

    monkeypatch.setattr(
        gs_mod.service_account.Credentials,
        "from_service_account_info",
        classmethod(lambda cls, info, scopes=None: _DummyCreds()),
    )
    monkeypatch.setattr(gs_mod, "AuthorizedSession", _DummySession)
    return stats


def test_ten_consecutive_snapshots_stable_memory_and_bounded_range(monkeypatch):
    sid = "mem-snap-sheet-1000"
    ws = "Guest Tracker"
    grids = _make_large_guest_grid(1000)
    grid_state = {"unformatted": grids["unformatted"], "formulas": grids["formulas"], "grid_rows": 50000, "grid_cols": 100}
    stats = _install_mock_authorized_session(monkeypatch, spreadsheet_id=sid, worksheet_name=ws, grid_state=grid_state)

    client = GoogleSheetsClient(max_retries=3)
    try:
        gc.collect()
        tracemalloc.start()
        baseline_cur = None
        for i in range(10):
            snap = client.get_sheet_snapshot(sid, ws)
            assert len(snap["unformatted_values"]) == 1023
            del snap
            cur, _peak = tracemalloc.get_traced_memory()
            if i == 1:
                baseline_cur = cur
            elif i >= 2 and baseline_cur is not None:
                # Zero ~88 MB/call Discovery cyclic buildup across repeated calls
                assert (cur - baseline_cur) < 2 * 1024 * 1024
        tracemalloc.stop()

        # Single cached AuthorizedSession reused across all 10 snapshot operations (40 HTTP calls)
        assert stats["session_creations"] == 1
        assert len(stats["requests"]) == 40

        # Secondary render requests (FORMATTED_VALUE / FORMULA) used bounded range instead of 50000x100 grid
        formula_reqs = [r for r in stats["requests"] if r["params"].get("valueRenderOption") == "FORMULA"]
        assert len(formula_reqs) == 10
        assert "A1%3AZ1048" in formula_reqs[0]["url"]

        # Verify streaming content_hash equals legacy full-payload SHA-256 byte-for-byte
        snap_once = client.get_sheet_snapshot(sid, ws)
        src = SheetSyncSource(
            id=1,
            name="Hash Parity",
            spreadsheet_id=sid,
            worksheet_name=ws,
            entity_type="guest_tracker",
            header_row_index=23,
            data_start_row=24,
            column_mapping={},
        )
        artifacts = _build_full_snapshot_artifacts(src, snap_once)
        hash_rows = [
            [c["row_number"], c["col_index"], c["evaluated_value"], c["display_value"], c["formula"], c["value_type"]]
            for c in artifacts["cells_data"]
        ]
        legacy_payload = {
            "row_count": artifacts["row_count"],
            "column_count": artifacts["column_count"],
            "section_a": artifacts["section_a_payload"],
            "section_b_meta": artifacts["section_b_meta"],
            "cells": hash_rows,
        }
        expected_hash = hashlib.sha256(
            json.dumps(legacy_payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        assert artifacts["content_hash"] == expected_hash
    finally:
        client.close()
        get_settings.cache_clear()


def test_six_scheduled_reconciliation_cycles_1000_guests_and_paginated_apis(client, db_session, monkeypatch):
    monkeypatch.setenv("GOOGLE_SHEETS_WEBHOOK_SECRET", "mem-webhook-secret-123")
    sid = "mem-reconcile-sheet-1000"
    ws = "Guest Tracker"
    grids = _make_large_guest_grid(1000)
    grid_state = {"unformatted": grids["unformatted"], "formulas": grids["formulas"], "grid_rows": 1200, "grid_cols": 26}
    stats = _install_mock_authorized_session(monkeypatch, spreadsheet_id=sid, worksheet_name=ws, grid_state=grid_state)

    gs_client = GoogleSheetsClient(max_retries=3)
    set_google_sheets_client_override(gs_client)
    try:
        hdrs = auth_headers(client)
        ops_hdrs = {**hdrs, "X-HNA-Webhook-Secret": "mem-webhook-secret-123"}
        event = db_session.execute(select(Event)).scalar_one()
        chr_branch = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()

        # Clear demo customers so exact 1,000 synced guests can be asserted cleanly
        db_session.query(EventAttendance).delete()
        db_session.query(Invitation).delete()
        db_session.query(Customer).delete()
        db_session.add(
            Employee(
                employee_code="EMP-MEM-01",
                employee_name="Staff Advisor",
                normalized_name="staff advisor",
                current_branch_id=chr_branch.id,
                is_active=True,
            )
        )
        db_session.commit()

        insp = client.post(
            "/api/v1/sheets-sync/inspect",
            headers=ops_hdrs,
            json={"spreadsheet_id": sid, "worksheet_name": ws, "entity_type": "guest_tracker"},
        )
        assert insp.status_code == 200, insp.text
        src_resp = client.post(
            "/api/v1/sheets-sync/sources",
            headers=ops_hdrs,
            json={
                "name": "Mem Test Source",
                "event_id": event.id,
                "spreadsheet_id": sid,
                "worksheet_name": ws,
                "entity_type": "guest_tracker",
                "header_row_index": 23,
                "data_start_row": 24,
                "column_mapping": insp.json()["suggested_mapping"],
                "sync_enabled": True,
                "conflict_policy": "sheet_wins",
                "deletion_policy": "soft_deactivate",
            },
        )
        assert src_resp.status_code == 201, src_resp.text
        source_id = src_resp.json()["id"]
        assert client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-preview", headers=ops_hdrs).status_code == 200
        assert client.post(f"/api/v1/sheets-sync/sources/{source_id}/initial-approve", headers=ops_hdrs).status_code == 200

        sf = sessionmaker(bind=db_session.get_bind(), autocommit=False, autoflush=False)
        gc.collect()
        tracemalloc.start()
        cycle_mems = []
        for cycle in range(1, 7):
            # Vary sheet slightly on cycles 2 and 4 to exercise both snapshot-unchanged & snapshot-changed paths
            if cycle in {2, 4}:
                next_grids = _make_large_guest_grid(1000, invited_bump=cycle)
                grid_state["unformatted"] = next_grids["unformatted"]
                grid_state["formulas"] = next_grids["formulas"]
            res = _run_reconcile_cycle(sf, sheets_client=gs_client)
            assert res["succeeded"] == [source_id]
            assert res["failed"] == {}
            gc.collect()
            cur, _ = tracemalloc.get_traced_memory()
            cycle_mems.append(cur)
        tracemalloc.stop()

        assert (cycle_mems[-1] - cycle_mems[1]) < 4 * 1024 * 1024
        assert stats["session_creations"] == 1

        db_session.expire_all()
        assert db_session.execute(select(func.count(Customer.id))).scalar_one() == 1000
        assert db_session.execute(select(func.count(Invitation.id))).scalar_one() == 1000
        assert db_session.execute(select(func.count(EventAttendance.id))).scalar_one() == 500
        assert db_session.execute(select(func.count(SheetSnapshot.id))).scalar_one() == 3

        # Verify SQL-level pagination, dashboard & CSV/XLSX streaming exports over 1,000 rows
        cust_p1 = client.get("/api/v1/customers?page=1&page_size=25", headers=hdrs).json()
        assert cust_p1["total"] == 1000
        assert cust_p1["total_pages"] == 40
        assert len(cust_p1["items"]) == 25

        cust_p40 = client.get("/api/v1/customers?page=40&page_size=25", headers=hdrs).json()
        assert len(cust_p40["items"]) == 25

        inv_p1 = client.get("/api/v1/invitations?page=1&page_size=25", headers=hdrs).json()
        assert inv_p1["total"] == 1000
        assert len(inv_p1["items"]) == 25

        att_limited = client.get("/api/v1/attendance?limit=50&offset=0", headers=hdrs).json()
        assert len(att_limited) == 50

        dash = client.get("/api/v1/reports/dashboard", headers=hdrs).json()
        assert dash["kpis"]["total_customers"] == 1000
        assert dash["kpis"]["total_invited"] == 1000
        assert dash["kpis"]["day1_attended"] == 500

        csv_resp = client.get("/api/v1/reports/invitations?export=csv", headers=hdrs)
        assert csv_resp.status_code == 200
        assert len(csv_resp.text.strip().splitlines()) == 1001

        xlsx_resp = client.get("/api/v1/reports/invitations?export=xlsx", headers=hdrs)
        assert xlsx_resp.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
        assert wb["Report"].max_row == 1001
    finally:
        set_google_sheets_client_override(None)
        gs_client.close()
        get_settings.cache_clear()


def test_concurrent_webhook_and_scheduled_reconciliation_serialized_and_advisory_lock(tmp_path, monkeypatch):
    db_file = tmp_path / "concurrent_sync.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    sid = "conc-sheet-1"
    ws = "Guest Tracker"
    with SessionLocal() as db:
        seed_initial_data(db)
        event_obj = db.execute(select(Event)).scalar_one()
        chr_branch = db.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
        db.add(Employee(employee_code="EMP-C1", employee_name="Staff Advisor", normalized_name="staff advisor", current_branch_id=chr_branch.id, is_active=True))
        src = SheetSyncSource(
            name="Concurrent Source",
            event_id=event_obj.id,
            spreadsheet_id=sid,
            worksheet_name=ws,
            entity_type="guest_tracker",
            header_row_index=23,
            data_start_row=24,
            column_mapping={
                "external_customer_id": "B::Cust ID",
                "customer_name": "C::Customers Name",
                "mobile_number": "D::Mobile number",
                "customer_category": "E::Cust Category",
                "source": "F::Source",
                "inviter_name": "G::Cust Invite person",
                "gold_weight": "H::Gold -  Weight",
                "diamond_cts": "I::Diamond - Cts",
                "silver_weight": "J::Silver - Weight",
                "feb6_attendance": "K::Feb 6th",
                "feb6_slot": "L::M/A/E",
                "feb7_attendance": "M::Feb 7th",
                "feb7_slot": "N::M/A/E",
            },
            sync_enabled=True,
            initial_sync_approved=True,
            conflict_policy="sheet_wins",
            deletion_policy="soft_deactivate",
        )
        db.add(src)
        db.commit()
        source_id = src.id

    grids = _make_large_guest_grid(50)
    counter_lock = threading.Lock()
    state = {"active": 0, "max_active": 0, "calls": 0}

    class _OverlapDetectingClient:
        def is_configured(self) -> bool:
            return True

        def get_configuration_status(self) -> Dict[str, Any]:
            return {"service_account_configured": True}

        def get_spreadsheet_metadata(self, _sid: str) -> Dict[str, Any]:
            return {"spreadsheet_id": sid, "title": "Concurrent", "worksheets": [{"sheet_id": 1, "title": ws, "row_count": 100, "column_count": 14}]}

        def get_sheet_values(self, _sid: str, _ws: str, value_range=None):
            return grids["unformatted"]

        def get_sheet_snapshot(self, _sid: str, _ws: str, value_range=None) -> Dict[str, Any]:
            with counter_lock:
                state["calls"] += 1
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
            try:
                time.sleep(0.05)
                return {
                    "spreadsheet_id": sid,
                    "spreadsheet_title": "Concurrent",
                    "worksheet_name": ws,
                    "used_range": f"'{ws}'!A1:N73",
                    "unformatted_values": grids["unformatted"],
                    "formatted_values": grids["unformatted"],
                    "formula_values": grids["formulas"],
                }
            finally:
                with counter_lock:
                    state["active"] -= 1

    fake_client = _OverlapDetectingClient()

    def _run_sched():
        with SessionLocal() as db:
            return reconcile_source(db, source_id=source_id, trigger_source="scheduler", client=fake_client).id

    def _run_webhook(deliv: str):
        with SessionLocal() as db:
            return process_webhook_changes(
                db,
                spreadsheet_id=sid,
                worksheet_name=ws,
                trigger_type="sheet_edit",
                delivery_id=deliv,
                edited_rows=[],
                reconcile_recommended=True,
                client=fake_client,
            )

    def _check_readable():
        with SessionLocal() as read_db:
            return read_db.execute(select(SheetSyncSource.id)).scalar()

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_sched = pool.submit(_run_sched)
            f_wh1 = pool.submit(_run_webhook, "same-delivery-key")
            f_wh2 = pool.submit(_run_webhook, "same-delivery-key")
            f_man = pool.submit(_check_readable)
            _ = f_sched.result()
            r1 = f_wh1.result()
            r2 = f_wh2.result()
            assert f_man.result() == source_id

        # Per-source lock serialized all snapshot fetches so zero overlapped
        assert state["max_active"] == 1
        # Duplicate concurrent delivery_id did not double-fetch inside lock
        assert state["calls"] == 2
        assert sorted([r1["duplicate"], r2["duplicate"]]) == [False, True]

        with SessionLocal() as db:
            mem_custs = db.execute(select(Customer).where(Customer.external_customer_id.like("MEM-%"))).scalars().all()
            assert len(mem_custs) == 50
            runs = db.execute(select(SheetSyncRun)).scalars().all()
            assert all(r.status == "completed" for r in runs)

        # Also verify PostgreSQL advisory lock acquisition/commit/unlock path does not keep tx open
        pg_ops: List[str] = []

        class _MockPgConn:
            def execute(self, stmt, _params=None):
                sql = str(stmt)
                pg_ops.append(sql)
                return type("_R", (), {"scalar": lambda self: True})()

            def commit(self):
                pg_ops.append("COMMIT")

            def close(self):
                pg_ops.append("CLOSE")

        class _MockPgEngine:
            dialect = type("_D", (), {"name": "postgresql"})()

            def connect(self):
                return _MockPgConn()

        class _MockDb:
            def get_bind(self):
                return _MockPgEngine()

        with pytest.raises(RuntimeError, match="boom"):
            with _source_sync_guard(_MockDb(), 42):  # type: ignore[arg-type]
                assert any("pg_try_advisory_lock" in s for s in pg_ops)
                assert "COMMIT" in pg_ops
                raise RuntimeError("boom")

        assert any("pg_advisory_unlock" in s for s in pg_ops)
        assert pg_ops[-1] == "CLOSE"
    finally:
        engine.dispose()


def test_failed_google_api_requests_retry_recovery_and_no_partial_commits(client, db_session, monkeypatch):
    monkeypatch.setattr(gs_mod.time, "sleep", lambda _s: None)
    sid = "retry-sheet-1"
    ws = "Guest Tracker"
    grids = _make_large_guest_grid(5)
    grid_state = {"unformatted": grids["unformatted"], "formulas": grids["formulas"], "grid_rows": 50, "grid_cols": 14}

    # Fail twice with transient 503 & 401 token expiry before recovering cleanly on 3rd attempt
    stats = _install_mock_authorized_session(
        monkeypatch,
        spreadsheet_id=sid,
        worksheet_name=ws,
        grid_state=grid_state,
        scripted_failures=[
            (503, "Backend Error", "UNAVAILABLE"),
            (401, "Invalid Credentials", "UNAUTHENTICATED"),
        ],
    )
    gs_client = GoogleSheetsClient(max_retries=3)
    try:
        meta = gs_client.get_spreadsheet_metadata(sid)
        assert meta["title"] == "PSM HNI Invite Tracker"
        assert stats["refresh_calls"] >= 1
        assert len(stats["requests"]) == 3
    finally:
        gs_client.close()

    # Permanent/exhausted failure during reconcile must leave zero partial rows and release lock cleanly
    monkeypatch.setenv("GOOGLE_SHEETS_WEBHOOK_SECRET", "retry-secret-1")
    hdrs = auth_headers(client)
    ops_hdrs = {**hdrs, "X-HNA-Webhook-Secret": "retry-secret-1"}
    event = db_session.execute(select(Event)).scalar_one()

    _install_mock_authorized_session(
        monkeypatch,
        spreadsheet_id=sid,
        worksheet_name=ws,
        grid_state=grid_state,
        scripted_failures=[
            (503, "Transient 1", "UNAVAILABLE"),
            (503, "Transient 2", "UNAVAILABLE"),
            (503, "Transient 3", "UNAVAILABLE"),
        ],
    )
    fail_client = GoogleSheetsClient(max_retries=3)
    set_google_sheets_client_override(fail_client)
    try:
        # Clear existing demo rows & configure explicit column_mapping
        db_session.query(EventAttendance).delete()
        db_session.query(Invitation).delete()
        db_session.query(Customer).delete()
        chr_branch = db_session.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
        db_session.add(
            Employee(
                employee_code="EMP-RETRY-1",
                employee_name="Staff Advisor",
                normalized_name="staff advisor",
                current_branch_id=chr_branch.id,
                is_active=True,
            )
        )
        src = SheetSyncSource(
            name="Fail Source",
            event_id=event.id,
            spreadsheet_id=sid,
            worksheet_name=ws,
            entity_type="guest_tracker",
            header_row_index=23,
            data_start_row=24,
            column_mapping={
                "external_customer_id": "B::Cust ID",
                "customer_name": "C::Customers Name",
                "mobile_number": "D::Mobile number",
                "customer_category": "E::Cust Category",
                "source": "F::Source",
                "inviter_name": "G::Cust Invite person",
                "gold_weight": "H::Gold -  Weight",
                "diamond_cts": "I::Diamond - Cts",
                "silver_weight": "J::Silver - Weight",
                "feb6_attendance": "K::Feb 6th",
                "feb6_slot": "L::M/A/E",
            },
            sync_enabled=True,
            initial_sync_approved=True,
            conflict_policy="sheet_wins",
            deletion_policy="soft_deactivate",
        )
        db_session.add(src)
        db_session.commit()
        source_id = src.id

        with pytest.raises(BadRequestException):
            reconcile_source(db_session, source_id=source_id, trigger_source="scheduler", client=fail_client)
        db_session.rollback()

        assert db_session.execute(select(func.count(Customer.id))).scalar_one() == 0
        assert db_session.execute(select(func.count(SheetSnapshot.id))).scalar_one() == 0

        # Lock MUST be released after exception so immediate recovery call succeeds cleanly
        _install_mock_authorized_session(monkeypatch, spreadsheet_id=sid, worksheet_name=ws, grid_state=grid_state)
        ok_client = GoogleSheetsClient(max_retries=3)
        try:
            run = reconcile_source(db_session, source_id=source_id, trigger_source="scheduler", client=ok_client)
            assert run.status == "completed"
            assert run.rows_inserted == 5
            assert db_session.execute(select(func.count(Customer.id))).scalar_one() == 5
        finally:
            ok_client.close()
    finally:
        set_google_sheets_client_override(None)
        fail_client.close()
        get_settings.cache_clear()


def test_isolated_subprocess_1000_row_memory_benchmark_under_150mb():
    backend_dir = Path(__file__).resolve().parents[1]
    script = """
import gc, json, os, subprocess
from unittest.mock import patch
from urllib.parse import unquote
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.database.base import Base
from app.main import _run_reconcile_cycle, app as fastapi_app
from app.models.events import Event
from app.models.organization import Branch, Employee
from app.models.sync import SheetSyncSource
from app.services import google_sheets_client as gs_mod
from app.services.google_sheets_client import GoogleSheetsClient
from app.services.seed_service import seed_initial_data

class _MockResp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.reason = "OK"
        self._payload = payload
        self.content = json.dumps(payload).encode("utf-8")
    def json(self):
        return self._payload

def _make_grid(n=1000):
    unformatted = [[] for _ in range(22)]
    formulas = [[] for _ in range(22)]
    unformatted[4] = ["", "Invite progress by source"]
    unformatted[5] = ["", "Source", "Invite target", "Personal Invitation", "Confirmed Cust", "Gold -  Weight", "Diamond - Cts"]
    unformatted[6] = ["", "Chromepet", 300, n, n // 2, 12500.5, 180.25]
    unformatted[19] = ["", "Total", 300, n, n // 2, 12500.5, 180.25]
    formulas[19] = ["", "Total", 300, "=SUM(D7:D19)", "=SUM(E7:E19)", "=SUM(F7:F19)", "=SUM(G7:G19)"]
    unformatted.append([None, "Cust ID", "Customers Name", "Mobile number", "Cust Category", "Source", "Cust Invite person", "Gold -  Weight", "Diamond - Cts", "Silver - Weight", "Feb 6th", "M/A/E", "Feb 7th", "M/A/E"])
    for idx in range(1, n + 1):
        unformatted.append([None, f"MEM-{idx:04d}", f"Guest Customer {idx:04d}", f"98400{idx:05d}", "New HNI", "Chromepet", "Staff Advisor", "25.5", "1.5", "5.0", "Attended" if idx % 2 == 0 else None, "Morning" if idx % 2 == 0 else None, None, None])
    return unformatted, formulas

def rss_mb():
    if os.name == "nt":
        out = subprocess.check_output(["tasklist", "/FI", f"PID eq {os.getpid()}", "/FO", "CSV", "/NH"], text=True).strip()
        mem_k = out.split('","')[-1].replace('"', '').replace(' K', '').replace(',', '').strip()
        return float(mem_k) / 1024.0
    import resource
    return float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) / 1024.0

assert fastapi_app is not None
os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"] = json.dumps({
    "type": "service_account",
    "client_email": "bench@example.iam.gserviceaccount.com",
    "private_key_id": "k1",
    "private_key": "-----BEGIN PRIVATE KEY-----\\nBENCH\\n-----END PRIVATE KEY-----\\n",
})
get_settings.cache_clear()

unformatted_grid, formulas_grid = _make_grid(1000)
sid = "iso-bench-1000"
ws = "Guest Tracker"

class _BenchCreds:
    valid = True
    def refresh(self, _r): pass

class _BenchSession:
    def __init__(self, _c): pass
    def mount(self, _p, _a): pass
    def close(self): pass
    def get(self, url, params=None, timeout=None):
        if "/values/" not in url:
            return _MockResp(200, {"spreadsheetId": sid, "properties": {"title": "Bench"}, "sheets": [{"properties": {"sheetId": 1, "title": ws, "gridProperties": {"rowCount": 1200, "columnCount": 14}}}]})
        render = (params or {}).get("valueRenderOption", "UNFORMATTED_VALUE")
        req_range = unquote(url.split("/values/", 1)[1])
        return _MockResp(200, {"range": req_range, "values": formulas_grid if render == "FORMULA" else unformatted_grid})

engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(bind=engine)
SF = sessionmaker(bind=engine, autocommit=False, autoflush=False)
with SF() as db:
    seed_initial_data(db)
    ev = db.execute(select(Event)).scalar_one()
    br = db.execute(select(Branch).where(Branch.branch_code == "CHR")).scalar_one()
    db.add(Employee(employee_code="EMP-B1", employee_name="Staff Advisor", normalized_name="staff advisor", current_branch_id=br.id, is_active=True))
    db.add(SheetSyncSource(name="Bench", event_id=ev.id, spreadsheet_id=sid, worksheet_name=ws, entity_type="guest_tracker", header_row_index=23, data_start_row=24, column_mapping={
        "external_customer_id": "B::Cust ID", "customer_name": "C::Customers Name", "mobile_number": "D::Mobile number",
        "customer_category": "E::Cust Category", "source": "F::Source", "inviter_name": "G::Cust Invite person",
        "gold_weight": "H::Gold -  Weight", "diamond_cts": "I::Diamond - Cts", "silver_weight": "J::Silver - Weight",
        "feb6_attendance": "K::Feb 6th", "feb6_slot": "L::M/A/E",
    }, sync_enabled=True, initial_sync_approved=True, conflict_policy="sheet_wins", deletion_policy="soft_deactivate"))
    db.commit()

with patch.object(gs_mod.service_account.Credentials, "from_service_account_info", classmethod(lambda cls, i, scopes=None: _BenchCreds())), patch.object(gs_mod, "AuthorizedSession", _BenchSession):
    client = GoogleSheetsClient()
    rss_samples = []
    for _ in range(10):
        _ = client.get_sheet_snapshot(sid, ws)
        rss_samples.append(rss_mb())
    for _ in range(6):
        res = _run_reconcile_cycle(SF, sheets_client=client)
        assert not res["failed"]
        rss_samples.append(rss_mb())
    client.close()
gc.collect()
print(json.dumps({"peak_rss_mb": round(max(rss_samples), 2), "final_rss_mb": round(rss_mb(), 2), "samples": [round(x, 2) for x in rss_samples]}))
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(backend_dir)
    env["ENVIRONMENT"] = "test"
    env["DATABASE_URL"] = "postgresql+psycopg2://test:test@localhost:5432/hna_test"
    env.pop("TEST_DATABASE_URL", None)
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    metrics = json.loads(proc.stdout.strip().splitlines()[-1])
    assert metrics["peak_rss_mb"] < 150.0, f"Peak RSS exceeded 150 MB target: {metrics}"
