from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.deps import ROLE_ADMIN, ROLE_SUPER_ADMIN, CurrentUserContext, get_current_user, require_roles
from app.core.exceptions import BadRequestException, ConflictException, NotFoundException
from app.database.session import get_db
from app.models.events import Event, EventSourceTarget
from app.models.organization import Branch
from app.schemas.events import EventCreate, EventOut, EventSourceTargetItem, EventUpdate
from app.services.audit_service import log_audit

router = APIRouter(prefix="/events", tags=["Events"])


def _to_event_out(event: Event) -> EventOut:
    targets = [
        EventSourceTargetItem(
            id=t.id,
            source_name=t.source_name,
            branch_id=t.branch_id,
            branch_name=t.branch.branch_name if t.branch else None,
            invite_target=t.invite_target,
            display_order=t.display_order,
        )
        for t in event.source_targets
    ]
    return EventOut(
        id=event.id,
        event_code=event.event_code,
        event_name=event.event_name,
        start_date=event.start_date,
        end_date=event.end_date,
        event_year=event.event_year,
        is_year_confirmed=event.is_year_confirmed,
        status=event.status,
        description=event.description,
        total_target=sum(t.invite_target for t in targets),
        source_targets=targets,
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


@router.get("", response_model=List[EventOut])
def list_events(
    current: CurrentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    events = (
        db.execute(
            select(Event)
            .options(joinedload(Event.source_targets).joinedload(EventSourceTarget.branch))
            .order_by(Event.id.desc())
        )
        .unique()
        .scalars()
        .all()
    )
    return [_to_event_out(e) for e in events]


@router.get("/{event_id}", response_model=EventOut)
def get_event(
    event_id: int,
    current: CurrentUserContext = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    event = (
        db.execute(
            select(Event)
            .options(joinedload(Event.source_targets).joinedload(EventSourceTarget.branch))
            .where(Event.id == event_id)
        )
        .unique()
        .scalar_one_or_none()
    )
    if not event:
        raise NotFoundException("Event", event_id)
    return _to_event_out(event)


@router.post("", response_model=EventOut, status_code=201)
def create_event(
    payload: EventCreate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    code = payload.event_code.strip().upper()
    if db.execute(select(Event).where(Event.event_code == code)).scalar_one_or_none():
        raise ConflictException(f"Event code '{code}' already exists")
    if payload.start_date and payload.end_date and payload.end_date < payload.start_date:
        raise BadRequestException("Event end_date cannot be before start_date")

    event = Event(
        event_code=code,
        event_name=payload.event_name.strip(),
        start_date=payload.start_date,
        end_date=payload.end_date,
        event_year=payload.event_year,
        is_year_confirmed=payload.is_year_confirmed,
        status=payload.status,
        description=payload.description,
    )
    db.add(event)
    db.flush()

    for idx, t in enumerate(payload.source_targets, start=1):
        if t.branch_id is not None and not db.get(Branch, t.branch_id):
            raise BadRequestException(f"Branch {t.branch_id} not found for source {t.source_name}")
        db.add(
            EventSourceTarget(
                event_id=event.id,
                source_name=t.source_name.strip(),
                branch_id=t.branch_id,
                invite_target=t.invite_target,
                display_order=t.display_order or idx,
            )
        )

    log_audit(
        db,
        user_id=current.id,
        action="event_created",
        module="events",
        entity_type="event",
        entity_id=event.id,
        details={"event_code": event.event_code, "event_year": event.event_year},
    )
    db.commit()

    refreshed = (
        db.execute(
            select(Event)
            .options(joinedload(Event.source_targets).joinedload(EventSourceTarget.branch))
            .where(Event.id == event.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_event_out(refreshed)


@router.patch("/{event_id}", response_model=EventOut)
def update_event(
    event_id: int,
    payload: EventUpdate,
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    event = db.get(Event, event_id)
    if not event:
        raise NotFoundException("Event", event_id)

    start_d = payload.start_date if payload.start_date is not None else event.start_date
    end_d = payload.end_date if payload.end_date is not None else event.end_date
    if start_d and end_d and end_d < start_d:
        raise BadRequestException("Event end_date cannot be before start_date")

    for field in ("event_name", "start_date", "end_date", "event_year", "is_year_confirmed", "status", "description"):
        val = getattr(payload, field)
        if val is not None:
            setattr(event, field, val.strip() if isinstance(val, str) else val)

    log_audit(
        db,
        user_id=current.id,
        action="event_updated",
        module="events",
        entity_type="event",
        entity_id=event.id,
        details=payload.model_dump(exclude_none=True, mode="json"),
    )
    db.commit()

    refreshed = (
        db.execute(
            select(Event)
            .options(joinedload(Event.source_targets).joinedload(EventSourceTarget.branch))
            .where(Event.id == event.id)
        )
        .unique()
        .scalar_one()
    )
    return _to_event_out(refreshed)


@router.put("/{event_id}/source-targets", response_model=EventOut)
def update_event_source_targets(
    event_id: int,
    targets: List[EventSourceTargetItem],
    current: CurrentUserContext = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    event = db.get(Event, event_id)
    if not event:
        raise NotFoundException("Event", event_id)

    existing = db.execute(select(EventSourceTarget).where(EventSourceTarget.event_id == event_id)).scalars().all()
    for item in existing:
        db.delete(item)
    db.flush()

    for idx, t in enumerate(targets, start=1):
        if t.branch_id is not None and not db.get(Branch, t.branch_id):
            raise BadRequestException(f"Branch {t.branch_id} not found for source {t.source_name}")
        db.add(
            EventSourceTarget(
                event_id=event_id,
                source_name=t.source_name.strip(),
                branch_id=t.branch_id,
                invite_target=t.invite_target,
                display_order=t.display_order or idx,
            )
        )

    log_audit(
        db,
        user_id=current.id,
        action="event_targets_updated",
        module="events",
        entity_type="event",
        entity_id=event_id,
        details={"source_count": len(targets), "total_target": sum(t.invite_target for t in targets)},
    )
    db.commit()

    refreshed = (
        db.execute(
            select(Event)
            .options(joinedload(Event.source_targets).joinedload(EventSourceTarget.branch))
            .where(Event.id == event_id)
        )
        .unique()
        .scalar_one()
    )
    return _to_event_out(refreshed)
