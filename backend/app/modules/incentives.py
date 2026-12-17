from datetime import datetime, timezone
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
    enforce_branch_access,
    enforce_employee_access,
    require_roles,
)
from app.core.exceptions import BadRequestException, NotFoundException
from app.database.session import get_db
from app.models.sales import Incentive, IncentiveApproval, IncentivePolicy, PurchaseAttribution
from app.schemas.sales import (
    IncentiveApprovalRequest,
    IncentiveOut,
    IncentivePolicyOut,
    IncentivePolicyUpdate,
)
from app.services.audit_service import log_audit
from app.services.incentive_engine_service import (
    calculate_incentive_amount,
    is_policy_calculation_active,
    validate_formula_config,
)

router = APIRouter(prefix="/incentives", tags=["Incentives"])


def _to_incentive_out(inc: Incentive) -> IncentiveOut:
    attr = inc.purchase_attribution
    purchase = attr.purchase if attr else None
    return IncentiveOut(
        id=inc.id,
        event_id=inc.event_id,
        policy_id=inc.policy_id,
        purchase_attribution_id=inc.purchase_attribution_id,
        invoice_number=purchase.invoice_number if purchase else None,
        customer_name=purchase.customer.customer_name if purchase and purchase.customer else None,
        employee_id=inc.employee_id,
        employee_name=inc.employee.employee_name if inc.employee else None,
        branch_id=inc.branch_id,
        branch_name=inc.branch.branch_name if inc.branch else None,
        purchasing_branch_name=attr.purchasing_branch.branch_name if attr and attr.purchasing_branch else None,
        is_cross_branch=attr.is_cross_branch if attr else False,
        eligible_amount=inc.eligible_amount,
        calculated_incentive_amount=inc.calculated_incentive_amount,
        status=inc.status,
        approvals=[
            {
                "id": ap.id,
                "action": ap.action,
                "approved_by_user_id": ap.approved_by_user_id,
                "remarks": ap.remarks,
                "created_at": ap.created_at,
            }
            for ap in inc.approvals
        ],
        created_at=inc.created_at,
    )


@router.get("/policies", response_model=List[IncentivePolicyOut])
def list_incentive_policies(
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    rows = db.execute(select(IncentivePolicy).order_by(IncentivePolicy.id.desc())).scalars().all()
    return [IncentivePolicyOut.model_validate(r) for r in rows]


@router.patch("/policies/{policy_id}", response_model=IncentivePolicyOut)
def update_incentive_policy(
    policy_id: int,
    payload: IncentivePolicyUpdate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN)),
    db: Session = Depends(get_db),
):
    policy = db.get(IncentivePolicy, policy_id)
    if not policy:
        raise NotFoundException("IncentivePolicy", policy_id)

    if payload.is_calculation_enabled is True:
        cfg = payload.formula_config if payload.formula_config is not None else policy.formula_config
        validate_formula_config(cfg)
        effective_status = payload.status if payload.status is not None else policy.status
        if effective_status != "active":
            raise BadRequestException("Policy status must be 'active' to enable incentive calculation")
    elif payload.formula_config is not None and payload.formula_config.get("formula_defined"):
        validate_formula_config(payload.formula_config)

    if payload.policy_name is not None:
        policy.policy_name = payload.policy_name.strip()
    if payload.status is not None:
        policy.status = payload.status
        if payload.status == "active":
            policy.approved_by_user_id = current.id
            policy.approved_at = datetime.now(timezone.utc)
    if payload.is_calculation_enabled is not None:
        policy.is_calculation_enabled = payload.is_calculation_enabled
    if payload.formula_config is not None:
        policy.formula_config = payload.formula_config
    if payload.notes is not None:
        policy.notes = payload.notes

    log_audit(
        db,
        user_id=current.id,
        action="incentive_policy_updated",
        module="incentives",
        entity_type="incentive_policy",
        entity_id=policy.id,
        details=payload.model_dump(exclude_none=True),
    )
    db.commit()
    db.refresh(policy)
    return IncentivePolicyOut.model_validate(policy)


@router.get("", response_model=List[IncentiveOut])
def list_incentives(
    event_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
    employee_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    current: CurrentUserContext = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_AGM_AGS, ROLE_BRANCH_MANAGER, ROLE_SALESPERSON)
    ),
    db: Session = Depends(get_db),
):
    scoped_branch_id = enforce_branch_access(current, branch_id)
    scoped_emp_id = enforce_employee_access(current, employee_id)

    stmt = select(Incentive).options(
        joinedload(Incentive.employee),
        joinedload(Incentive.branch),
        joinedload(Incentive.approvals),
        joinedload(Incentive.purchase_attribution).joinedload(PurchaseAttribution.purchasing_branch),
        joinedload(Incentive.purchase_attribution).joinedload(PurchaseAttribution.purchase),
    )
    if event_id is not None:
        stmt = stmt.where(Incentive.event_id == event_id)
    if scoped_branch_id is not None:
        stmt = stmt.where(Incentive.branch_id == scoped_branch_id)
    if scoped_emp_id is not None:
        stmt = stmt.where(Incentive.employee_id == scoped_emp_id)
    if status:
        stmt = stmt.where(Incentive.status == status)

    rows = db.execute(stmt.order_by(Incentive.id.desc())).unique().scalars().all()
    return [_to_incentive_out(i) for i in rows]


@router.post("/{incentive_id}/approve", response_model=IncentiveOut)
def approve_or_reject_incentive(
    incentive_id: int,
    payload: IncentiveApprovalRequest,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    inc = db.execute(
        select(Incentive).options(joinedload(Incentive.policy)).where(Incentive.id == incentive_id)
    ).scalar_one_or_none()
    if not inc:
        raise NotFoundException("Incentive", incentive_id)

    if payload.action == "approved" and (not inc.policy or not inc.policy.is_calculation_enabled):
        raise BadRequestException(
            "Incentive approval is blocked while the official incentive policy formula is pending management approval"
        )

    inc.status = payload.action
    db.add(
        IncentiveApproval(
            incentive_id=inc.id,
            action=payload.action,
            approved_by_user_id=current.id,
            remarks=payload.remarks,
        )
    )
    log_audit(
        db,
        user_id=current.id,
        action=f"incentive_{payload.action}",
        module="incentives",
        entity_type="incentive",
        entity_id=inc.id,
        details={"remarks": payload.remarks},
    )
    db.commit()

    refreshed = (
        db.execute(
            select(Incentive)
            .options(
                joinedload(Incentive.employee),
                joinedload(Incentive.branch),
                joinedload(Incentive.approvals),
                joinedload(Incentive.purchase_attribution).joinedload(PurchaseAttribution.purchasing_branch),
                joinedload(Incentive.purchase_attribution).joinedload(PurchaseAttribution.purchase),
            )
            .where(Incentive.id == incentive_id)
        )
        .unique()
        .scalar_one()
    )
    return _to_incentive_out(refreshed)


@router.post("/recalculate")
def recalculate_event_incentives(
    event_id: Optional[int] = Query(None),
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    """
    Recompute eligible incentives strictly when management has activated and enabled an approved policy.
    Remains disabled and returns 400 while the incentive formula is pending approval.
    Never silently overwrites already-approved or cancelled incentives.
    """
    policy_stmt = select(IncentivePolicy).order_by(IncentivePolicy.event_id.is_(None), IncentivePolicy.id.desc())
    if event_id is not None:
        policy_stmt = policy_stmt.where(
            or_(IncentivePolicy.event_id == event_id, IncentivePolicy.event_id.is_(None))
        )
    policy = db.execute(policy_stmt).scalars().first()

    if not is_policy_calculation_active(policy):
        raise BadRequestException(
            "Incentive calculation is disabled until management approves and activates an official incentive formula"
        )

    assert policy is not None
    target_event_id = event_id if event_id is not None else policy.event_id
    inc_stmt = select(Incentive).where(Incentive.status.notin_(["cancelled", "approved"]))
    if target_event_id is not None:
        inc_stmt = inc_stmt.where(Incentive.event_id == target_event_id)

    rows = db.execute(inc_stmt).scalars().all()
    updated_count = 0
    for inc in rows:
        inc.policy_id = policy.id
        inc.calculated_incentive_amount = calculate_incentive_amount(
            eligible_amount=inc.eligible_amount,
            policy=policy,
        )
        if inc.status in ("policy_pending", "adjusted"):
            inc.status = "pending_approval"
        updated_count += 1

    log_audit(
        db,
        user_id=current.id,
        action="incentives_recalculated",
        module="incentives",
        entity_type="incentive_policy",
        entity_id=policy.id,
        details={"target_event_id": target_event_id, "updated_count": updated_count},
    )
    db.commit()
    return {"policy_id": policy.id, "updated_count": updated_count, "status": "calculated"}
