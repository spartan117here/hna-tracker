import csv
import io
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import ROLE_ADMIN, ROLE_AGM_AGS, ROLE_SUPER_ADMIN, CurrentUserContext, require_roles
from app.core.exceptions import NotFoundException
from app.database.session import get_db
from app.models.imports import ImportBatch, ImportChangeLog, ImportRowError
from app.schemas.imports import (
    ConfirmImportRequest,
    ImportBatchOut,
    ImportPreviewResponse,
    RemapRequest,
)
from app.services.excel_import_service import (
    confirm_import_batch,
    generate_template_workbook,
    preview_excel_import,
    remap_preview_batch,
)

router = APIRouter(prefix="/imports", tags=["Excel Imports"])


def _batch_to_preview(batch: ImportBatch) -> ImportPreviewResponse:
    payload = batch.preview_payload or {}
    return ImportPreviewResponse(
        batch_id=batch.id,
        event_id=batch.event_id,
        file_name=batch.file_name,
        file_hash=batch.file_hash,
        detected_sheets=payload.get("detected_sheets", [batch.sheet_name]),
        selected_sheet=batch.sheet_name,
        header_row=payload.get("header_row", 23),
        detected_columns=payload.get("detected_columns", []),
        column_mapping=batch.column_mapping or {},
        validation_anomalies=batch.validation_anomalies or [],
        section_a_targets=payload.get("section_a_targets", []),
        summary=batch.summary_stats or {},
        rows=payload.get("rows", []),
        status=batch.status,
    )


@router.get("", response_model=List[ImportBatchOut])
def list_import_batches(
    event_id: Optional[int] = Query(None),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS)),
    db: Session = Depends(get_db),
):
    stmt = select(ImportBatch)
    if event_id is not None:
        stmt = stmt.where(ImportBatch.event_id == event_id)
    rows = db.execute(stmt.order_by(ImportBatch.created_at.desc())).scalars().all()
    return [
        ImportBatchOut(
            id=b.id,
            event_id=b.event_id,
            import_type=b.import_type,
            file_name=b.file_name,
            file_hash=b.file_hash,
            sheet_name=b.sheet_name,
            status=b.status,
            validation_anomalies=b.validation_anomalies or [],
            summary_stats=b.summary_stats or {},
            created_at=b.created_at,
            confirmed_at=b.confirmed_at,
        )
        for b in rows
    ]


@router.get("/template/download")
def download_excel_template(
    include_demo_rows: bool = Query(False),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
):
    content = generate_template_workbook(include_demo_rows=include_demo_rows)
    fname = "PSM_HNI_Tracker_Demo_Sample.xlsx" if include_demo_rows else "PSM_HNI_Tracker_Template.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/preview", response_model=ImportPreviewResponse)
async def upload_and_preview_excel(
    event_id: int = Form(...),
    sheet_name: Optional[str] = Form(None),
    header_row: Optional[int] = Form(None),
    file: UploadFile = File(...),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    content = await file.read()
    batch = preview_excel_import(
        db,
        event_id=event_id,
        file_name=file.filename or "uploaded.xlsx",
        content=content,
        user_id=current.id,
        sheet_name=sheet_name,
        header_row=header_row,
    )
    return _batch_to_preview(batch)


@router.get("/{batch_id}", response_model=ImportPreviewResponse)
def get_import_batch_detail(
    batch_id: int,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS)),
    db: Session = Depends(get_db),
):
    batch = db.get(ImportBatch, batch_id)
    if not batch:
        raise NotFoundException("ImportBatch", batch_id)
    return _batch_to_preview(batch)


@router.post("/{batch_id}/remap", response_model=ImportPreviewResponse)
def remap_import_columns(
    batch_id: int,
    payload: RemapRequest,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    batch = remap_preview_batch(
        db,
        batch_id=batch_id,
        column_mapping=payload.column_mapping,
        user_id=current.id,
    )
    return _batch_to_preview(batch)


@router.post("/{batch_id}/confirm", response_model=ImportPreviewResponse)
def confirm_import(
    batch_id: int,
    payload: ConfirmImportRequest = ConfirmImportRequest(),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    batch = confirm_import_batch(
        db,
        batch_id=batch_id,
        user_id=current.id,
        conflict_strategy=payload.conflict_strategy,
    )
    return _batch_to_preview(batch)


@router.get("/{batch_id}/errors")
def list_batch_errors(
    batch_id: int,
    export: Optional[str] = Query(None, pattern="^csv$"),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS)),
    db: Session = Depends(get_db),
):
    batch = db.get(ImportBatch, batch_id)
    if not batch:
        raise NotFoundException("ImportBatch", batch_id)
    errs = db.execute(
        select(ImportRowError).where(ImportRowError.import_batch_id == batch_id).order_by(ImportRowError.row_number)
    ).scalars().all()
    logs = db.execute(
        select(ImportChangeLog).where(ImportChangeLog.import_batch_id == batch_id).order_by(ImportChangeLog.row_number)
    ).scalars().all()
    error_rows = [
        {
            "id": e.id,
            "row_number": e.row_number,
            "severity": e.severity,
            "field_name": e.field_name,
            "error_code": e.error_code,
            "message": e.message,
            "resolution_status": e.resolution_status,
            "raw_row_data": e.raw_row_data,
        }
        for e in errs
    ]
    if export == "csv":
        if error_rows:
            csv_rows = [
                {
                    "row_number": r["row_number"],
                    "severity": r["severity"],
                    "field_name": r["field_name"] or "",
                    "error_code": r["error_code"],
                    "message": r["message"],
                }
                for r in error_rows
            ]
        else:
            # Also export preview-time errors/warnings if batch has not been confirmed yet
            csv_rows = []
            for pr in (batch.preview_payload or {}).get("rows", []):
                for issue_sev, items in [("error", pr.get("errors", [])), ("warning", pr.get("warnings", []))]:
                    for item in items:
                        csv_rows.append({
                            "row_number": pr.get("row_number"),
                            "severity": issue_sev,
                            "field_name": item.get("field", ""),
                            "error_code": item.get("code", ""),
                            "message": item.get("message", ""),
                        })
        sio = io.StringIO()
        cols = ["row_number", "severity", "field_name", "error_code", "message"]
        writer = csv.writer(sio, lineterminator="\n")
        writer.writerow(cols)
        for cr in csv_rows:
            writer.writerow(["" if cr.get(c) is None else cr.get(c) for c in cols])
        return Response(
            content=sio.getvalue().encode("utf-8"),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="hna_import_issues_batch_{batch_id}.csv"'},
        )
    return {
        "errors": error_rows,
        "change_logs": [
            {
                "id": l.id,
                "row_number": l.row_number,
                "entity_type": l.entity_type,
                "entity_id": l.entity_id,
                "action": l.action,
                "diff_payload": l.diff_payload,
            }
            for l in logs
        ],
    }
