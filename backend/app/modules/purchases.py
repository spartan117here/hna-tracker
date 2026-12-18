from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import (
    ROLE_ADMIN,
    ROLE_AGM_AGS,
    ROLE_BRANCH_MANAGER,
    ROLE_SALESPERSON,
    ROLE_SUPER_ADMIN,
    CurrentUserContext,
    require_roles,
)
from app.core.exceptions import ForbiddenException
from app.database.session import get_db
from app.models.sales import Purchase, PurchaseAttribution, PurchaseReconciliationQueue
from app.schemas.sales import (
    PurchaseAdjustmentCreate,
    PurchaseAdjustmentOut,
    PurchaseAttributionOut,
    PurchaseCreate,
    PurchaseItemOut,
    PurchaseOut,
    ReconciliationResolveRequest,
)
from app.services.google_sheets_sync_service import mark_entity_manually_protected
from app.services.purchase_attribution_service import (
    create_purchase_record,
    record_purchase_adjustment,
    resolve_reconciliation_item,
)

router = APIRouter(tags=["Purchases & Attributions"])


def _to_attr_out(attr: PurchaseAttribution) -> PurchaseAttributionOut:
    return PurchaseAttributionOut(
        id=attr.id,
        purchase_id=attr.purchase_id,
        invoice_number=attr.purchase.invoice_number if attr.purchase else None,
        invoice_date=attr.purchase.invoice_date if attr.purchase else None,
        customer_name=attr.purchase.customer.customer_name if attr.purchase and attr.purchase.customer else (
            attr.purchase.customer_name_raw if attr.purchase else None
        ),
        external_customer_id=attr.purchase.external_customer_id if attr.purchase else None,
        total_amount=attr.purchase.total_amount if attr.purchase else None,
        net_amount=attr.purchase.net_amount if attr.purchase else None,
        invitation_id=attr.invitation_id,
        original_inviting_employee_id=attr.original_inviting_employee_id,
        original_inviting_employee_name=attr.original_inviting_employee.employee_name if attr.original_inviting_employee else None,
        original_inviting_branch_id=attr.original_inviting_branch_id,
        original_inviting_branch_name=attr.original_inviting_branch.branch_name if attr.original_inviting_branch else None,
        purchasing_branch_id=attr.purchasing_branch_id,
        purchasing_branch_name=attr.purchasing_branch.branch_name if attr.purchasing_branch else None,
        is_cross_branch=attr.is_cross_branch,
        attribution_status=attr.attribution_status,
        attribution_notes=attr.attribution_notes,
        created_at=attr.created_at,
    )


def _to_purchase_out(p: Purchase) -> PurchaseOut:
    return PurchaseOut(
        id=p.id,
        event_id=p.event_id,
        invoice_number=p.invoice_number,
        invoice_date=p.invoice_date,
        purchasing_branch_id=p.purchasing_branch_id,
        purchasing_branch_name=p.purchasing_branch.branch_name if p.purchasing_branch else None,
        customer_id=p.customer_id,
        customer_name=p.customer.customer_name if p.customer else p.customer_name_raw,
        external_customer_id=p.external_customer_id,
        customer_name_raw=p.customer_name_raw,
        mobile_number_raw=p.mobile_number_raw,
        total_amount=p.total_amount,
        net_amount=p.net_amount,
        gold_weight=p.gold_weight,
        diamond_cts=p.diamond_cts,
        silver_weight=p.silver_weight,
        is_event_date_eligible=p.is_event_date_eligible,
        reconciliation_status=p.reconciliation_status,
        items=[PurchaseItemOut.model_validate(i) for i in p.items],
        attribution=_to_attr_out(p.attribution) if p.attribution else None,
        adjustments=[PurchaseAdjustmentOut.model_validate(a) for a in p.adjustments],
        created_at=p.created_at,
    )


@router.get("/purchases", response_model=List[PurchaseOut])
def list_purchases(
    event_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
    reconciliation_status: Optional[str] = Query(None),
    cross_branch_only: bool = Query(False),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    if current.is_branch_scoped and branch_id is not None and branch_id != current.branch_id:
        raise ForbiddenException("Cannot view another branch's purchases")

    stmt = select(Purchase).options(
        joinedload(Purchase.purchasing_branch),
        joinedload(Purchase.customer),
        joinedload(Purchase.items),
        joinedload(Purchase.adjustments),
        joinedload(Purchase.attribution).joinedload(PurchaseAttribution.original_inviting_employee),
        joinedload(Purchase.attribution).joinedload(PurchaseAttribution.original_inviting_branch),
        joinedload(Purchase.attribution).joinedload(PurchaseAttribution.purchasing_branch),
    )

    if event_id is not None:
        stmt = stmt.where(Purchase.event_id == event_id)
    if reconciliation_status:
        stmt = stmt.where(Purchase.reconciliation_status == reconciliation_status)

    purchases = list(db.execute(stmt.order_by(Purchase.invoice_date.desc(), Purchase.id.desc())).unique().scalars().all())

    filtered = []
    for p in purchases:
        if current.is_branch_scoped:
            allowed = p.purchasing_branch_id == current.branch_id or (
                p.attribution and p.attribution.original_inviting_branch_id == current.branch_id
            )
            if not allowed:
                continue
        elif current.is_salesperson_scoped:
            if not p.attribution or p.attribution.original_inviting_employee_id != current.employee_id:
                continue
        elif branch_id is not None:
            if p.purchasing_branch_id != branch_id and not (
                p.attribution and p.attribution.original_inviting_branch_id == branch_id
            ):
                continue

        if cross_branch_only and not (p.attribution and p.attribution.is_cross_branch):
            continue
        filtered.append(p)

    return [_to_purchase_out(p) for p in filtered]


@router.post("/purchases", response_model=PurchaseOut, status_code=201)
def create_purchase(
    payload: PurchaseCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    p = create_purchase_record(db, payload=payload, user_id=current.id)
    refreshed = (
        db.execute(
            select(Purchase)
            .options(
                joinedload(Purchase.purchasing_branch),
                joinedload(Purchase.customer),
                joinedload(Purchase.items),
                joinedload(Purchase.adjustments),
                joinedload(Purchase.attribution).joinedload(PurchaseAttribution.original_inviting_employee),
                joinedload(Purchase.attribution).joinedload(PurchaseAttribution.original_inviting_branch),
                joinedload(Purchase.attribution).joinedload(PurchaseAttribution.purchasing_branch),
            )
            .where(Purchase.id == p.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_purchase_out(refreshed)


@router.post("/purchases/{purchase_id}/adjustments", response_model=PurchaseAdjustmentOut, status_code=201)
def add_purchase_adjustment(
    purchase_id: int,
    payload: PurchaseAdjustmentCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    adj = record_purchase_adjustment(db, purchase_id=purchase_id, payload=payload, user_id=current.id)
    return PurchaseAdjustmentOut.model_validate(adj)


@router.get("/purchases/reconciliation")
def list_reconciliation_queue(
    status: str = Query("pending"),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS)),
    db: Session = Depends(get_db),
):
    stmt = (
        select(PurchaseReconciliationQueue)
        .options(joinedload(PurchaseReconciliationQueue.purchase).joinedload(Purchase.purchasing_branch))
        .where(PurchaseReconciliationQueue.status == status)
        .order_by(PurchaseReconciliationQueue.created_at.desc())
    )
    rows = db.execute(stmt).unique().scalars().all()
    return [
        {
            "id": r.id,
            "purchase_id": r.purchase_id,
            "invoice_number": r.purchase.invoice_number if r.purchase else None,
            "invoice_date": r.purchase.invoice_date if r.purchase else None,
            "purchasing_branch_name": r.purchase.purchasing_branch.branch_name if r.purchase and r.purchase.purchasing_branch else None,
            "customer_name_raw": r.purchase.customer_name_raw if r.purchase else None,
            "external_customer_id": r.purchase.external_customer_id if r.purchase else None,
            "mobile_number_raw": r.purchase.mobile_number_raw if r.purchase else None,
            "total_amount": r.purchase.total_amount if r.purchase else None,
            "reason": r.reason,
            "candidate_customer_ids": r.candidate_customer_ids,
            "status": r.status,
            "resolved_customer_id": r.resolved_customer_id,
            "notes": r.notes,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/purchases/reconciliation/{recon_id}/resolve")
def resolve_reconciliation(
    recon_id: int,
    payload: ReconciliationResolveRequest,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    item = resolve_reconciliation_item(
        db,
        recon_id=recon_id,
        customer_id=payload.customer_id,
        notes=payload.notes,
        user_id=current.id,
    )
    mark_entity_manually_protected(db, "purchases", item.purchase_id)
    db.commit()
    return {"id": item.id, "status": item.status, "resolved_customer_id": item.resolved_customer_id}


@router.get("/attributions", response_model=List[PurchaseAttributionOut])
def list_attributions(
    event_id: Optional[int] = Query(None),
    cross_branch_only: bool = Query(False),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    stmt = (
        select(PurchaseAttribution)
        .join(PurchaseAttribution.purchase)
        .options(
            joinedload(PurchaseAttribution.purchase).joinedload(Purchase.customer),
            joinedload(PurchaseAttribution.original_inviting_employee),
            joinedload(PurchaseAttribution.original_inviting_branch),
            joinedload(PurchaseAttribution.purchasing_branch),
        )
    )
    if event_id is not None:
        stmt = stmt.where(Purchase.event_id == event_id)
    if cross_branch_only:
        stmt = stmt.where(PurchaseAttribution.is_cross_branch.is_(True))
    if current.is_branch_scoped:
        stmt = stmt.where(
            or_(
                PurchaseAttribution.original_inviting_branch_id == current.branch_id,
                PurchaseAttribution.purchasing_branch_id == current.branch_id,
            )
        )
    elif current.is_salesperson_scoped:
        stmt = stmt.where(PurchaseAttribution.original_inviting_employee_id == current.employee_id)

    rows = db.execute(stmt.order_by(PurchaseAttribution.id.desc())).unique().scalars().all()
    return [_to_attr_out(a) for a in rows]
