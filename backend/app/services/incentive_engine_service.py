"""
Configurable incentive calculation engine for HNA events.

IMPORTANT GOVERNANCE RULE:
- Never hardcode or invent incentive rates, percentages, or slabs.
- Calculations remain strictly disabled (returning None) unless an active
  IncentivePolicy has `is_calculation_enabled = True` AND a validated
  `formula_config` with `formula_defined = True`.
"""

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from app.core.exceptions import BadRequestException
from app.models.sales import IncentivePolicy

TWO_DP = Decimal("0.01")


def _to_decimal(val: Any) -> Decimal:
    return Decimal(str(val))


def validate_formula_config(formula_config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Validate an explicitly supplied management-approved incentive formula configuration.
    Does not supply default rates; raises BadRequestException if incomplete.
    """
    cfg = dict(formula_config or {})
    if not cfg.get("formula_defined"):
        raise BadRequestException(
            "Cannot enable incentive calculation without an approved formula definition (formula_defined=true)"
        )

    formula_type = (cfg.get("formula_type") or "").strip().lower()
    if formula_type not in {"percentage_of_eligible_amount", "tiered_slabs"}:
        raise BadRequestException(
            "Approved formula_config must specify formula_type as 'percentage_of_eligible_amount' or 'tiered_slabs'"
        )

    if formula_type == "percentage_of_eligible_amount":
        if cfg.get("rate_percent") is None:
            raise BadRequestException("percentage_of_eligible_amount requires 'rate_percent'")
        rate = _to_decimal(cfg["rate_percent"])
        if rate < Decimal("0") or rate > Decimal("100"):
            raise BadRequestException("rate_percent must be between 0 and 100")

    elif formula_type == "tiered_slabs":
        slabs = cfg.get("slabs")
        if not isinstance(slabs, list) or len(slabs) == 0:
            raise BadRequestException("tiered_slabs requires a non-empty 'slabs' list")
        slab_mode = (cfg.get("slab_mode") or "bracket").strip().lower()
        if slab_mode not in {"bracket", "progressive"}:
            raise BadRequestException("slab_mode must be 'bracket' or 'progressive'")

        prev_min: Optional[Decimal] = None
        for idx, slab in enumerate(slabs):
            if not isinstance(slab, dict) or slab.get("min_amount") is None:
                raise BadRequestException(f"Slab #{idx + 1} must define 'min_amount'")
            min_amt = _to_decimal(slab["min_amount"])
            if min_amt < Decimal("0"):
                raise BadRequestException(f"Slab #{idx + 1} min_amount cannot be negative")
            if prev_min is not None and min_amt < prev_min:
                raise BadRequestException("Slabs must be ordered by ascending min_amount")
            prev_min = min_amt

            max_amt = _to_decimal(slab["max_amount"]) if slab.get("max_amount") is not None else None
            if max_amt is not None and max_amt < min_amt:
                raise BadRequestException(f"Slab #{idx + 1} max_amount cannot be less than min_amount")

            has_pct = slab.get("rate_percent") is not None
            has_flat = slab.get("flat_amount") is not None
            if not (has_pct or has_flat):
                raise BadRequestException(f"Slab #{idx + 1} must specify 'rate_percent' or 'flat_amount'")
            if has_pct:
                rp = _to_decimal(slab["rate_percent"])
                if rp < Decimal("0") or rp > Decimal("100"):
                    raise BadRequestException(f"Slab #{idx + 1} rate_percent must be between 0 and 100")
            if has_flat and _to_decimal(slab["flat_amount"]) < Decimal("0"):
                raise BadRequestException(f"Slab #{idx + 1} flat_amount cannot be negative")

    return cfg


def is_policy_calculation_active(policy: Optional[IncentivePolicy]) -> bool:
    """Return True strictly when management has activated and validated calculation."""
    if not policy or not policy.is_calculation_enabled or policy.status != "active":
        return False
    cfg = policy.formula_config or {}
    return bool(cfg.get("formula_defined"))


def calculate_incentive_amount(
    *,
    eligible_amount: Decimal,
    policy: Optional[IncentivePolicy],
) -> Optional[Decimal]:
    """
    Calculate incentive amount using only management-approved policy configuration.
    Returns None when policy calculation is disabled/unapproved.
    """
    if not is_policy_calculation_active(policy):
        return None

    amount = _to_decimal(eligible_amount)
    if amount <= Decimal("0"):
        return Decimal("0.00")

    cfg = validate_formula_config(policy.formula_config)
    formula_type = (cfg.get("formula_type") or "").strip().lower()

    if formula_type == "percentage_of_eligible_amount":
        rate = _to_decimal(cfg["rate_percent"])
        return ((amount * rate) / Decimal("100")).quantize(TWO_DP, rounding=ROUND_HALF_UP)

    if formula_type == "tiered_slabs":
        slabs: List[Dict[str, Any]] = cfg["slabs"]
        slab_mode = (cfg.get("slab_mode") or "bracket").strip().lower()

        if slab_mode == "bracket":
            matched = None
            for slab in slabs:
                min_a = _to_decimal(slab["min_amount"])
                max_a = _to_decimal(slab["max_amount"]) if slab.get("max_amount") is not None else None
                if amount >= min_a and (max_a is None or amount <= max_a):
                    matched = slab
            if not matched:
                return Decimal("0.00")
            if matched.get("flat_amount") is not None:
                return _to_decimal(matched["flat_amount"]).quantize(TWO_DP, rounding=ROUND_HALF_UP)
            rate = _to_decimal(matched["rate_percent"])
            return ((amount * rate) / Decimal("100")).quantize(TWO_DP, rounding=ROUND_HALF_UP)

        # Progressive slab mode applies each slab's rate across the portion falling inside that band
        total = Decimal("0.00")
        for slab in slabs:
            min_a = _to_decimal(slab["min_amount"])
            max_a = _to_decimal(slab["max_amount"]) if slab.get("max_amount") is not None else None
            if amount <= min_a:
                continue
            upper = amount if max_a is None else min(amount, max_a)
            slice_amt = max(Decimal("0.00"), upper - min_a)
            if slice_amt <= Decimal("0.00"):
                continue
            if slab.get("flat_amount") is not None:
                total += _to_decimal(slab["flat_amount"])
            else:
                rate = _to_decimal(slab["rate_percent"])
                total += (slice_amt * rate) / Decimal("100")
        return total.quantize(TWO_DP, rounding=ROUND_HALF_UP)

    return None
