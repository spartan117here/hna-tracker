import re
from dataclasses import dataclass
from typing import List, Optional
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.organization import Employee, EmployeeNameAlias


def normalize_employee_name(name: Optional[str]) -> str:
    """Normalize whitespace, punctuation, and case for consistent employee matching."""
    if not name:
        return ""
    cleaned = re.sub(r"[.\-_,/]+", " ", str(name).strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


@dataclass
class EmployeeMatchResult:
    status: str  # matched | ambiguous | unmatched
    employee: Optional[Employee]
    candidates: List[Employee]
    normalized_input: str
    reason: str


def match_employee_name(
    db: Session,
    raw_name: Optional[str],
    branch_hint_id: Optional[int] = None,
) -> EmployeeMatchResult:
    """
    Match an imported inviter name against Employee master and verified aliases.
    Never automatically attributes an invitation if multiple candidates match (ambiguous)
    or if no confident match exists (unmatched).
    """
    normalized = normalize_employee_name(raw_name)
    if not normalized:
        return EmployeeMatchResult(
            status="unmatched",
            employee=None,
            candidates=[],
            normalized_input="",
            reason="Inviter name is blank",
        )

    # 1. Check verified admin-resolved alias table first
    alias = db.execute(
        select(EmployeeNameAlias).where(EmployeeNameAlias.normalized_alias == normalized)
    ).scalar_one_or_none()
    if alias:
        emp = db.get(Employee, alias.employee_id)
        if emp and emp.is_active:
            return EmployeeMatchResult(
                status="matched",
                employee=emp,
                candidates=[emp],
                normalized_input=normalized,
                reason="Matched via verified admin alias",
            )

    # 2. Exact normalized name match across active employees
    exact_matches = list(
        db.execute(
            select(Employee).where(
                Employee.normalized_name == normalized,
                Employee.is_active.is_(True),
            )
        ).scalars().all()
    )
    if len(exact_matches) == 1:
        return EmployeeMatchResult(
            status="matched",
            employee=exact_matches[0],
            candidates=exact_matches,
            normalized_input=normalized,
            reason="Exact normalized employee name match",
        )
    if len(exact_matches) > 1:
        # If there are multiple employees with the exact same name, check if branch hint narrows cleanly?
        # Requirement says: "Detect ambiguous names. Never automatically attribute an invitation to an uncertain employee."
        # Flag as ambiguous so an admin explicitly confirms which employee!
        return EmployeeMatchResult(
            status="ambiguous",
            employee=None,
            candidates=exact_matches,
            normalized_input=normalized,
            reason=f"Multiple active employees share normalized name '{normalized}' ({len(exact_matches)} matches)",
        )

    # 3. Token/prefix partial ambiguity scan (e.g., first name only "Karthik")
    tokens = [t for t in normalized.split(" ") if len(t) >= 2]
    all_employees = list(
        db.execute(select(Employee).where(Employee.is_active.is_(True))).scalars().all()
    )
    partial_candidates: List[Employee] = []
    for emp in all_employees:
        emp_tokens = emp.normalized_name.split(" ")
        if normalized in emp.normalized_name or (tokens and all(t in emp_tokens for t in tokens)):
            partial_candidates.append(emp)

    if len(partial_candidates) == 1:
        # Even a single partial match (like first-name only) could be risky if another employee wasn't imported yet,
        # unless the tokens match all tokens of the employee or it's an exact single token match.
        # Flag partial matches as ambiguous so admin confirms, unless full tokens match cleanly.
        cand = partial_candidates[0]
        if set(tokens) == set(cand.normalized_name.split(" ")):
            return EmployeeMatchResult(
                status="matched",
                employee=cand,
                candidates=[cand],
                normalized_input=normalized,
                reason="Matched by reordered full-name tokens",
            )
        return EmployeeMatchResult(
            status="ambiguous",
            employee=None,
            candidates=partial_candidates,
            normalized_input=normalized,
            reason=f"Partial name match with '{cand.employee_name}' requires admin confirmation",
        )

    if len(partial_candidates) > 1:
        return EmployeeMatchResult(
            status="ambiguous",
            employee=None,
            candidates=partial_candidates,
            normalized_input=normalized,
            reason=f"Ambiguous partial match across {len(partial_candidates)} employees",
        )

    return EmployeeMatchResult(
        status="unmatched",
        employee=None,
        candidates=[],
        normalized_input=normalized,
        reason=f"No matching employee found for '{raw_name}'",
    )
