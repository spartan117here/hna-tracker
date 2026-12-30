import csv
import hashlib
import hmac
import io
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.deps import (
    ROLE_ADMIN,
    ROLE_AGM_AGS,
    ROLE_BRANCH_MANAGER,
    ROLE_SALESPERSON,
    ROLE_SUPER_ADMIN,
    CurrentUserContext,
    require_roles,
)
from app.core.exceptions import NotFoundException
from app.database.session import get_db
from app.models.sync import SheetSyncRun, SheetSyncSource
from app.schemas.sync import (
    AppsScriptWebhookPayload,
    LiveSyncRevisionOut,
    SheetInspectRequest,
    SheetSyncRunOut,
    SheetSyncSourceCreate,
    SheetSyncSourceOut,
    SheetSyncSourceUpdate,
    WorksheetSectionBOut,
    WorksheetSnapshotOut,
)
from app.services.audit_service import log_audit
from app.services.google_sheets_client import get_google_sheets_client
from app.services.google_sheets_sync_service import (
    approve_and_execute_initial_sync,
    create_sync_source,
    get_live_sync_revision,
    get_published_section_b_rows,
    get_published_worksheet_snapshot,
    inspect_spreadsheet,
    preview_initial_sync,
    process_webhook_changes,
    reconcile_source,
    retry_failed_rows,
)

router = APIRouter(prefix="/sheets-sync", tags=["Google Sheets Sync"])


def _etag_matches(if_none_match: Optional[str], current_etag: str) -> bool:
    if not if_none_match:
        return False
    target_norm = current_etag.strip().removeprefix("W/").strip().strip('"')
    for candidate in if_none_match.split(","):
        cleaned = candidate.strip()
        if cleaned == "*":
            return True
        if cleaned.removeprefix("W/").strip().strip('"') == target_norm:
            return True
    return False


def _verify_webhook_auth(
    raw_body: bytes,
    x_hna_webhook_secret: Optional[str],
    x_hna_webhook_signature: Optional[str],
) -> None:
    expected = (get_settings().GOOGLE_SHEETS_WEBHOOK_SECRET or "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GOOGLE_SHEETS_WEBHOOK_SECRET is not configured on the backend.",
        )
    if x_hna_webhook_secret and hmac.compare_digest(x_hna_webhook_secret.strip(), expected):
        return
    if x_hna_webhook_signature:
        computed = hmac.new(expected.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        sig_clean = x_hna_webhook_signature.strip().removeprefix("sha256=")
        if hmac.compare_digest(sig_clean, computed):
            return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid Google Sheets webhook secret or signature.",
    )


def _has_valid_operator_secret(
    raw_body: bytes,
    x_hna_webhook_secret: Optional[str],
    x_hna_webhook_signature: Optional[str],
) -> bool:
    expected = (get_settings().GOOGLE_SHEETS_WEBHOOK_SECRET or "").strip()
    if not expected:
        return False
    if x_hna_webhook_secret and hmac.compare_digest(x_hna_webhook_secret.strip(), expected):
        return True
    if x_hna_webhook_signature:
        computed = hmac.new(expected.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        sig_clean = x_hna_webhook_signature.strip().removeprefix("sha256=")
        if hmac.compare_digest(sig_clean, computed):
            return True
    return False


async def _require_backend_sync_operator(
    request: Request,
    x_hna_webhook_secret: Optional[str] = Header(None),
    x_hna_webhook_signature: Optional[str] = Header(None),
) -> None:
    """
    Spreadsheet configuration and manual sync controls are managed exclusively by backend
    configuration/ops triggers and must not be accessible to ordinary frontend users.
    """
    raw_body = await request.body()
    if not _has_valid_operator_secret(raw_body, x_hna_webhook_secret, x_hna_webhook_signature):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Google Sheets configuration is managed strictly by the backend and cannot be modified by frontend users.",
        )


@router.get("/status")
def get_sync_status(
    request: Request,
    x_hna_webhook_secret: Optional[str] = Header(None),
    x_hna_webhook_signature: Optional[str] = Header(None),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    cfg = get_settings()
    client_status = get_google_sheets_client().get_configuration_status()
    rev = get_live_sync_revision(db)
    is_ops = _has_valid_operator_secret(b"", x_hna_webhook_secret, x_hna_webhook_signature)
    sources = (
        db.execute(select(SheetSyncSource).order_by(SheetSyncSource.id)).scalars().all()
        if is_ops
        else []
    )
    return {
        **client_status,
        **rev,
        "managed_spreadsheet_configured": bool((cfg.HNA_GOOGLE_SPREADSHEET_ID or "").strip()),
        "managed_worksheet": (cfg.HNA_GOOGLE_WORKSHEET or "").strip() or None,
        "managed_header_row": int(cfg.HNA_GOOGLE_HEADER_ROW or 23),
        "reconcile_interval_seconds": cfg.GOOGLE_SHEETS_RECONCILE_INTERVAL_SECONDS,
        "poll_interval_seconds": max(5, min(10, int(cfg.GOOGLE_SHEETS_SYNC_POLL_INTERVAL_SECONDS))),
        "sources": [SheetSyncSourceOut.model_validate(s) for s in sources],
    }


@router.get("/live-revision", response_model=LiveSyncRevisionOut)
def live_revision(
    response: Response,
    if_none_match: Optional[str] = Header(None),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    cfg = get_settings()
    rev = get_live_sync_revision(db)
    etag = f'"{rev["revision"]}"'
    cache_hdrs = {
        "ETag": etag,
        "Cache-Control": "no-cache, private, must-revalidate",
    }
    if _etag_matches(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=cache_hdrs)
    for hdr_k, hdr_v in cache_hdrs.items():
        response.headers[hdr_k] = hdr_v
    return LiveSyncRevisionOut(
        **rev,
        sync_enabled=bool(cfg.GOOGLE_SHEETS_SYNC_ENABLED),
        poll_interval_seconds=max(5, min(10, int(cfg.GOOGLE_SHEETS_SYNC_POLL_INTERVAL_SECONDS))),
    )


@router.get("/snapshot", response_model=WorksheetSnapshotOut)
def get_published_snapshot(
    source_id: Optional[int] = Query(None),
    include_cells: bool = Query(False),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    snap = get_published_worksheet_snapshot(db, source_id=source_id, include_cells=include_cells)
    return WorksheetSnapshotOut.model_validate(snap)


@router.get("/section-b", response_model=WorksheetSectionBOut)
def get_published_section_b(
    source_id: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    event_date: Optional[str] = Query(None),
    session: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    export: Optional[str] = Query(None, pattern="^(csv|xlsx)$"),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    if export:
        data = get_published_section_b_rows(
            db,
            source_id=source_id,
            search=search,
            source_filter=source,
            category_filter=category,
            event_date_filter=event_date,
            session_filter=session,
            page=1,
            page_size=page_size,
            unpaginated=True,
        )
        cols = data.get("columns") or []
        headers = [str(c.get("header") or "") for c in cols]
        col_letters = [str(c.get("column_letter") or "") for c in cols]
        items = data.get("items") or []
        if export == "csv":
            sio = io.StringIO()
            writer = csv.writer(sio, lineterminator="\n")
            writer.writerow(headers)
            for row in items:
                cells = row.get("cells") or {}
                writer.writerow([
                    (cells.get(ltr) or {}).get("display_value") or ""
                    for ltr in col_letters
                ])
            return Response(
                content=sio.getvalue().encode("utf-8"),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="guest-tracker-section-b.csv"'},
            )
        buf = io.BytesIO()
        wb = Workbook(write_only=True)
        ws = wb.create_sheet(title=str(data.get("worksheet_name") or "Guest Tracker")[:31])
        if headers:
            ws.append(headers)
        for row in items:
            cells = row.get("cells") or {}
            ws.append([
                (cells.get(ltr) or {}).get("display_value") or ""
                for ltr in col_letters
            ])
        wb.save(buf)
        return Response(
            content=buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="guest-tracker-section-b.xlsx"'},
        )

    data = get_published_section_b_rows(
        db,
        source_id=source_id,
        search=search,
        source_filter=source,
        category_filter=category,
        event_date_filter=event_date,
        session_filter=session,
        page=page,
        page_size=page_size,
        unpaginated=False,
    )
    return WorksheetSectionBOut.model_validate(data)


@router.post("/inspect")
def inspect_live_spreadsheet(
    payload: SheetInspectRequest,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
):
    return inspect_spreadsheet(
        spreadsheet_id=payload.spreadsheet_id,
        worksheet_name=payload.worksheet_name,
        entity_type=payload.entity_type,
        header_row_index=payload.header_row_index,
    )


@router.get("/sources", response_model=List[SheetSyncSourceOut])
def list_sync_sources(
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    rows = db.execute(select(SheetSyncSource).order_by(SheetSyncSource.id.desc())).scalars().all()
    return [SheetSyncSourceOut.model_validate(r) for r in rows]


@router.post("/sources", response_model=SheetSyncSourceOut, status_code=201)
def register_sync_source(
    payload: SheetSyncSourceCreate,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    src = create_sync_source(
        db,
        name=payload.name,
        event_id=payload.event_id,
        spreadsheet_id=payload.spreadsheet_id,
        worksheet_name=payload.worksheet_name,
        entity_type=payload.entity_type,
        header_row_index=payload.header_row_index,
        data_start_row=payload.data_start_row,
        column_mapping=payload.column_mapping,
        sync_enabled=payload.sync_enabled,
        conflict_policy=payload.conflict_policy,
        deletion_policy=payload.deletion_policy,
        user_id=current.id,
    )
    return SheetSyncSourceOut.model_validate(src)


@router.patch("/sources/{source_id}", response_model=SheetSyncSourceOut)
def update_sync_source(
    source_id: int,
    payload: SheetSyncSourceUpdate,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    src = db.get(SheetSyncSource, source_id)
    if not src:
        raise NotFoundException("SheetSyncSource", source_id)

    for field in (
        "name",
        "event_id",
        "header_row_index",
        "data_start_row",
        "sync_enabled",
        "conflict_policy",
        "deletion_policy",
    ):
        val = getattr(payload, field)
        if val is not None:
            setattr(src, field, val.strip() if isinstance(val, str) else val)
    if payload.column_mapping is not None:
        src.column_mapping = {k: v for k, v in payload.column_mapping.items() if v is not None}

    log_audit(
        db,
        user_id=current.id,
        action="sheet_sync_source_updated",
        module="sheets_sync",
        entity_type="sheet_sync_source",
        entity_id=src.id,
    )
    db.commit()
    db.refresh(src)
    return SheetSyncSourceOut.model_validate(src)


@router.post("/sources/{source_id}/initial-preview", response_model=SheetSyncRunOut)
def run_initial_preview(
    source_id: int,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    run = preview_initial_sync(db, source_id=source_id, user_id=current.id)
    return SheetSyncRunOut.model_validate(run)


@router.post("/sources/{source_id}/initial-approve", response_model=SheetSyncRunOut)
def approve_initial_sync(
    source_id: int,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    run = approve_and_execute_initial_sync(db, source_id=source_id, user_id=current.id)
    return SheetSyncRunOut.model_validate(run)


@router.post("/sources/{source_id}/reconcile", response_model=SheetSyncRunOut)
def manual_reconcile_source(
    source_id: int,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    run = reconcile_source(db, source_id=source_id, trigger_source="admin_ui", user_id=current.id)
    return SheetSyncRunOut.model_validate(run)


@router.post("/sources/{source_id}/retry-failed", response_model=SheetSyncRunOut)
def retry_source_failures(
    source_id: int,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    run = retry_failed_rows(db, source_id=source_id, user_id=current.id)
    return SheetSyncRunOut.model_validate(run)


@router.get("/sources/{source_id}/runs", response_model=List[SheetSyncRunOut])
def list_source_runs(
    source_id: int,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    runs = (
        db.execute(
            select(SheetSyncRun)
            .where(SheetSyncRun.sync_source_id == source_id)
            .order_by(SheetSyncRun.started_at.desc(), SheetSyncRun.id.desc())
            .limit(30)
        )
        .scalars()
        .all()
    )
    return [SheetSyncRunOut.model_validate(r) for r in runs]


@router.get("/runs/{run_id}", response_model=SheetSyncRunOut)
def get_sync_run(
    run_id: int,
    _ops: None = Depends(_require_backend_sync_operator),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    run = db.execute(
        select(SheetSyncRun).options(joinedload(SheetSyncRun.row_logs)).where(SheetSyncRun.id == run_id)
    ).unique().scalar_one_or_none()
    if not run:
        raise NotFoundException("SheetSyncRun", run_id)
    return SheetSyncRunOut.model_validate(run)


@router.post("/webhook")
async def apps_script_webhook(
    request: Request,
    x_hna_webhook_secret: Optional[str] = Header(None),
    x_hna_webhook_signature: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    _verify_webhook_auth(raw_body, x_hna_webhook_secret, x_hna_webhook_signature)
    payload = AppsScriptWebhookPayload.model_validate_json(raw_body)
    return process_webhook_changes(
        db,
        spreadsheet_id=payload.spreadsheet_id,
        worksheet_name=payload.worksheet_name,
        trigger_type=payload.trigger_type,
        delivery_id=payload.delivery_id,
        edited_rows=[r.model_dump() for r in payload.edited_rows],
        reconcile_recommended=payload.reconcile_recommended,
        edited_range=payload.edited_range,
    )


@router.post("/reconcile-scheduled")
async def scheduled_reconcile_webhook(
    request: Request,
    x_hna_webhook_secret: Optional[str] = Header(None),
    x_hna_webhook_signature: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    _verify_webhook_auth(raw_body, x_hna_webhook_secret, x_hna_webhook_signature)
    source_ids = list(
        db.execute(
            select(SheetSyncSource.id)
            .where(
                SheetSyncSource.sync_enabled.is_(True),
                SheetSyncSource.initial_sync_approved.is_(True),
            )
            .order_by(SheetSyncSource.id)
        )
        .scalars()
        .all()
    )
    if db.in_transaction() and not (db.new or db.dirty or db.deleted):
        db.commit()
    results = []
    for sid in source_ids:
        try:
            run = reconcile_source(db, source_id=sid, trigger_source="scheduler")
            results.append({"source_id": sid, "run_id": run.id, "status": run.status})
        except Exception as exc:
            db.rollback()
            err_msg = (getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__)[:2000]
            refetched = db.get(SheetSyncSource, sid)
            if refetched is not None:
                refetched.last_sync_status = "error"
                refetched.last_error_message = err_msg
                db.commit()
            results.append({"source_id": sid, "status": "error", "error": err_msg})
    return {"reconciled_sources": len(results), "results": results}
