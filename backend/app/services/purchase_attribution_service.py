from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.models.customers import Customer, Invitation
from app.models.events import Event
from app.models.organization import Branch
from app.models.sales import (
    Incentive,
    IncentiveApproval,
    IncentivePolicy,
    Purchase,
    PurchaseAdjustment,
    PurchaseAttribution,
    PurchaseItem,
    PurchaseReconciliationQueue,
)
from app.schemas.sales import PurchaseAdjustmentCreate, PurchaseCreate
from app.services.audit_service import log_audit
from app.services.excel_import_service import normalize_mobile
from app.services.incentive_engine_service import (
    calculate_incentive_amount,
    is_policy_calculation_active,
)


def is_date_within_event(invoice_date, event: Optional[Event]) -> bool:
    """Strictly evaluate purchase eligibility using transaction invoice_date, never upload date."""
    if not event or not event.start_date or not event.end_date:
        return False
    return event.start_date <= invoice_date <= event.end_date


def _match_customer_for_purchase(
    db: Session,
    external_customer_id: Optional[str],
    mobile_number_raw: Optional[str],
) -> Tuple[Optional[Customer], str, List[int]]:
    """
    Match a purchase to a known Customer confidently.
    Returns (customer_or_none, reason_if_unmatched, candidate_ids).
    """
    if external_customer_id and external_customer_id.strip():
        cust = db.execute(
            select(Customer).where(Customer.external_customer_id == external_customer_id.strip())
        ).scalar_one_or_none()
        if cust:
            return cust, "matched", [cust.id]

    norm_mob, _ = normalize_mobile(mobile_number_raw)
    if norm_mob:
        matches = list(db.execute(select(Customer).where(Customer.mobile_number == norm_mob)).scalars().all())
        if len(matches) == 1:
            return matches[0], "matched", [matches[0].id]
        if len(matches) > 1:
            return None, "ambiguous_mobile_match", [c.id for c in matches]

    if external_customer_id and external_customer_id.strip():
        return None, "unmatched_external_customer_id", []
    return None, "unmatched_customer", []


def apply_purchase_attribution(
    db: Session,
    *,
    purchase: Purchase,
    customer: Customer,
    event: Event,
    user_id: int,
) -> Optional[PurchaseAttribution]:
    """
    Attribute an eligible purchase to the original inviting salesperson and original inviting branch,
    even if the customer purchased at a different participating branch or the employee later transferred.
    """
    existing_attr = db.execute(
        select(PurchaseAttribution).where(PurchaseAttribution.purchase_id == purchase.id)
    ).scalar_one_or_none()
    if existing_attr:
        return existing_attr  # Prevent duplicate purchase attribution!

    inv = db.execute(
        select(Invitation).where(
            Invitation.event_id == event.id,
            Invitation.customer_id == customer.id,
        )
    ).scalar_one_or_none()
    if not inv:
        purchase.reconciliation_status = "no_event_invitation"
        return None
    if inv.inviting_employee_id is None or inv.inviting_branch_id is None:
        purchase.reconciliation_status = "pending_inviter_resolution"
        return None

    is_cross = inv.inviting_branch_id != purchase.purchasing_branch_id
    if not purchase.is_event_date_eligible:
        attr_status = "ineligible_outside_dates"
        notes = f"Invoice date {purchase.invoice_date} is outside event dates ({event.start_date} to {event.end_date})."
    else:
        attr_status = "eligible_pending_policy"
        notes = (
            "Cross-branch attribution: credited to original inviting salesperson/branch."
            if is_cross
            else "Same-branch attribution on eligible event date."
        )

    attr = PurchaseAttribution(
        purchase_id=purchase.id,
        invitation_id=inv.id,
        original_inviting_employee_id=inv.inviting_employee_id,
        original_inviting_branch_id=inv.inviting_branch_id,
        purchasing_branch_id=purchase.purchasing_branch_id,
        is_cross_branch=is_cross,
        attribution_status=attr_status,
        attribution_notes=notes,
    )
    db.add(attr)
    db.flush()

    if purchase.is_event_date_eligible:
        policy = db.execute(
            select(IncentivePolicy).where(IncentivePolicy.event_id == event.id)
        ).scalar_one_or_none()
        policy_active = is_policy_calculation_active(policy)
        computed_incentive = (
            calculate_incentive_amount(eligible_amount=purchase.net_amount, policy=policy)
            if policy_active
            else None
        )
        db.add(
            Incentive(
                event_id=event.id,
                policy_id=policy.id if policy else None,
                purchase_attribution_id=attr.id,
                employee_id=inv.inviting_employee_id,
                branch_id=inv.inviting_branch_id,
                eligible_amount=purchase.net_amount,
                calculated_incentive_amount=computed_incentive,
                status="pending_approval" if policy_active else "policy_pending",
            )
        )

    log_audit(
        db,
        user_id=user_id,
        action="purchase_attributed",
        module="purchases",
        entity_type="purchase_attribution",
        entity_id=attr.id,
        details={
            "purchase_id": purchase.id,
            "original_inviting_employee_id": inv.inviting_employee_id,
            "original_inviting_branch_id": inv.inviting_branch_id,
            "purchasing_branch_id": purchase.purchasing_branch_id,
            "is_cross_branch": is_cross,
            "attribution_status": attr_status,
        },
    )
    return attr


def create_purchase_record(db: Session, *, payload: PurchaseCreate, user_id: int) -> Purchase:
    inv_no = payload.invoice_number.strip().upper()
    if db.execute(select(Purchase).where(Purchase.invoice_number == inv_no)).scalar_one_or_none():
        raise ConflictException(f"Duplicate invoice number '{inv_no}': ERP invoice already recorded")

    event = db.get(Event, payload.event_id)
    if not event:
        raise NotFoundException("Event", payload.event_id)
    branch = db.get(Branch, payload.purchasing_branch_id)
    if not branch:
        raise NotFoundException("Branch", payload.purchasing_branch_id)

    date_eligible = is_date_within_event(payload.invoice_date, event)
    if payload.customer_id is not None:
        customer = db.get(Customer, payload.customer_id)
        if not customer:
            raise NotFoundException("Customer", payload.customer_id)
        match_reason, candidates = "matched", [customer.id]
    else:
        customer, match_reason, candidates = _match_customer_for_purchase(
            db, payload.external_customer_id, payload.mobile_number_raw
        )

    if customer is None:
        recon_status = "needs_reconciliation"
    elif not date_eligible:
        recon_status = "ineligible_date"
    else:
        recon_status = "matched"

    purchase = Purchase(
        event_id=event.id,
        invoice_number=inv_no,
        invoice_date=payload.invoice_date,
        purchasing_branch_id=branch.id,
        customer_id=customer.id if customer else None,
        external_customer_id=(
            payload.external_customer_id.strip()
            if payload.external_customer_id
            else (customer.external_customer_id if customer else None)
        ),
        customer_name_raw=(
            payload.customer_name_raw.strip()
            if payload.customer_name_raw
            else (customer.customer_name if customer else None)
        ),
        mobile_number_raw=(
            payload.mobile_number_raw.strip()
            if payload.mobile_number_raw
            else (customer.mobile_number if customer else None)
        ),
        total_amount=payload.total_amount,
        net_amount=payload.total_amount,
        gold_weight=payload.gold_weight,
        diamond_cts=payload.diamond_cts,
        silver_weight=payload.silver_weight,
        is_event_date_eligible=date_eligible,
        reconciliation_status=recon_status,
    )
    db.add(purchase)
    try:
        db.flush()
        for item in payload.items:
            db.add(
                PurchaseItem(
                    purchase_id=purchase.id,
                    item_description=item.item_description.strip(),
                    category=item.category,
                    quantity=item.quantity,
                    gross_weight=item.gross_weight,
                    net_weight=item.net_weight,
                    diamond_cts=item.diamond_cts,
                    item_amount=item.item_amount,
                    metadata_json=item.metadata_json,
                )
            )

        if customer is None:
            db.add(
                PurchaseReconciliationQueue(
                    purchase_id=purchase.id,
                    reason=match_reason,
                    candidate_customer_ids=candidates,
                    status="pending",
                )
            )
        else:
            apply_purchase_attribution(
                db, purchase=purchase, customer=customer, event=event, user_id=user_id
            )

        log_audit(
            db,
            user_id=user_id,
            action="purchase_recorded",
            module="purchases",
            entity_type="purchase",
            entity_id=purchase.id,
            details={
                "invoice_number": purchase.invoice_number,
                "invoice_date": str(purchase.invoice_date),
                "is_event_date_eligible": date_eligible,
                "reconciliation_status": purchase.reconciliation_status,
            },
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException(f"Duplicate invoice number '{inv_no}': ERP invoice already recorded") from exc
    db.refresh(purchase)
    return purchase


def resolve_reconciliation_item(
    db: Session,
    *,
    recon_id: int,
    customer_id: int,
    notes: Optional[str],
    user_id: int,
) -> PurchaseReconciliationQueue:
    item = db.execute(
        select(PurchaseReconciliationQueue)
        .where(PurchaseReconciliationQueue.id == recon_id)
        .with_for_update()
    ).scalar_one_or_none()
    if not item:
        raise NotFoundException("PurchaseReconciliationQueue", recon_id)
    if item.status == "resolved":
        raise ConflictException("Reconciliation item is already resolved")

    customer = db.get(Customer, customer_id)
    if not customer:
        raise NotFoundException("Customer", customer_id)

    purchase = db.execute(
        select(Purchase).where(Purchase.id == item.purchase_id).with_for_update()
    ).scalar_one_or_none()
    if not purchase:
        raise NotFoundException("Purchase", item.purchase_id)
    event = db.get(Event, purchase.event_id) if purchase.event_id else None

    item.status = "resolved"
    item.resolved_customer_id = customer.id
    item.resolved_by_user_id = user_id
    item.resolved_at = datetime.now(timezone.utc)
    item.notes = notes

    purchase.customer_id = customer.id
    purchase.reconciliation_status = "matched" if purchase.is_event_date_eligible else "ineligible_date"

    if event:
        apply_purchase_attribution(db, purchase=purchase, customer=customer, event=event, user_id=user_id)

    log_audit(
        db,
        user_id=user_id,
        action="purchase_reconciliation_resolved",
        module="purchases",
        entity_type="purchase",
        entity_id=purchase.id,
        details={"customer_id": customer.id, "notes": notes},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictException("Reconciliation item was already resolved concurrently") from exc
    db.refresh(item)
    return item


def record_purchase_adjustment(
    db: Session,
    *,
    purchase_id: int,
    payload: PurchaseAdjustmentCreate,
    user_id: int,
) -> PurchaseAdjustment:
    purchase = db.execute(
        select(Purchase).where(Purchase.id == purchase_id).with_for_update()
    ).scalar_one_or_none()
    if not purchase:
        raise NotFoundException("Purchase", purchase_id)

    if purchase.net_amount <= Decimal("0.00"):
        raise BadRequestException("Purchase net amount is already 0.00; no further adjustments can be applied")
    if payload.adjustment_amount > purchase.net_amount:
        raise BadRequestException(
            f"Adjustment amount ({payload.adjustment_amount}) exceeds remaining net purchase amount ({purchase.net_amount})"
        )

    adj = PurchaseAdjustment(
        purchase_id=purchase.id,
        adjustment_type=payload.adjustment_type,
        adjustment_date=payload.adjustment_date,
        adjustment_amount=payload.adjustment_amount,
        reason=payload.reason.strip(),
        reference_credit_note=payload.reference_credit_note.strip() if payload.reference_credit_note else None,
        created_by_user_id=user_id,
    )
    db.add(adj)

    new_net = max(Decimal("0.00"), purchase.net_amount - payload.adjustment_amount)
    purchase.net_amount = new_net
    if new_net == Decimal("0.00") or payload.adjustment_type == "cancellation":
        purchase.reconciliation_status = "adjusted"

    incentive_audit = None
    attr = db.execute(
        select(PurchaseAttribution)
        .where(PurchaseAttribution.purchase_id == purchase.id)
        .with_for_update()
    ).scalar_one_or_none()
    if attr:
        if new_net == Decimal("0.00") or payload.adjustment_type == "cancellation":
            attr.attribution_status = "reversed"
            attr.attribution_notes = (
                f"{attr.attribution_notes or ''} | Reversed via {payload.adjustment_type}: {payload.reason}".strip(" |")
            )
        inc = db.execute(
            select(Incentive)
            .where(Incentive.purchase_attribution_id == attr.id)
            .with_for_update()
        ).scalar_one_or_none()
        if inc:
            prev_status = inc.status
            prev_eligible = inc.eligible_amount
            prev_calc = inc.calculated_incentive_amount
            inc.eligible_amount = new_net
            policy = db.get(IncentivePolicy, inc.policy_id) if inc.policy_id else None
            policy_active = is_policy_calculation_active(policy)
            if new_net == Decimal("0.00") or payload.adjustment_type == "cancellation":
                inc.status = "cancelled"
                if policy_active:
                    inc.calculated_incentive_amount = Decimal("0.00")
            else:
                inc.status = "adjusted"
                if policy_active:
                    inc.calculated_incentive_amount = calculate_incentive_amount(
                        eligible_amount=new_net,
                        policy=policy,
                    )

            db.add(
                IncentiveApproval(
                    incentive_id=inc.id,
                    action=f"adjustment_{payload.adjustment_type}",
                    approved_by_user_id=user_id,
                    remarks=(
                        f"Status '{prev_status}' -> '{inc.status}'; eligible {prev_eligible} -> {inc.eligible_amount}; "
                        f"incentive {prev_calc} -> {inc.calculated_incentive_amount}; reason: {payload.reason.strip()}"
                    ),
                )
            )
            incentive_audit = {
                "incentive_id": inc.id,
                "previous_status": prev_status,
                "new_status": inc.status,
                "previous_eligible_amount": str(prev_eligible),
                "new_eligible_amount": str(inc.eligible_amount),
                "previous_calculated_amount": str(prev_calc) if prev_calc is not None else None,
                "new_calculated_amount": (
                    str(inc.calculated_incentive_amount) if inc.calculated_incentive_amount is not None else None
                ),
            }

    db.flush()
    audit_details = {
        "purchase_id": purchase.id,
        "adjustment_type": payload.adjustment_type,
        "adjustment_amount": str(payload.adjustment_amount),
        "remaining_net_amount": str(new_net),
    }
    if incentive_audit:
        audit_details["incentive_adjustment"] = incentive_audit

    log_audit(
        db,
        user_id=user_id,
        action="purchase_adjustment_created",
        module="purchases",
        entity_type="purchase_adjustment",
        entity_id=adj.id,
        details=audit_details,
    )
    db.commit()
    db.refresh(adj)
    return adj
