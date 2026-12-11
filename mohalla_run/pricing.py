"""Delivery pricing using the LABELLED SAMPLE RULE in sample_data/shop.json.

Rule (illustrative, not a real tariff):
  private trip          = private_trip_fee_pkr per household
  shared run cost       = shared_run_base_pkr + shared_per_stop_pkr x households
  shared fee/household  = run cost / households, rounded UP to round_up_to_pkr,
                          and never more than the private fee
"""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from .reference import PricingRule


def round_rupees(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def shared_run_cost(rule: PricingRule, households: int) -> int:
    return rule.shared_run_base_pkr + rule.shared_per_stop_pkr * max(households, 1)


def shared_fee_per_household(rule: PricingRule, households: int) -> int:
    n = max(households, 1)
    step = max(rule.round_up_to_pkr, 1)
    fee = math.ceil(shared_run_cost(rule, n) / n / step) * step
    return min(fee, rule.private_trip_fee_pkr)


def compare(rule: PricingRule, households: int) -> dict:
    """Separate-trip total vs shared run for `households` homes in one zone + slot."""
    n = max(households, 1)
    fee = shared_fee_per_household(rule, n)
    separate_total = rule.private_trip_fee_pkr * n
    shared_total = fee * n
    return {
        "households": n,
        "private_fee_per_household_pkr": rule.private_trip_fee_pkr,
        "separate_total_pkr": separate_total,
        "run_cost_pkr": shared_run_cost(rule, n),
        "fee_per_household_pkr": fee,
        "shared_total_pkr": shared_total,
        "savings_pkr": separate_total - shared_total,
        "rule": rule.as_dict(),
        "rule_label": rule.label,
        "explanation": (
            f"Separate trips: {n} x Rs {rule.private_trip_fee_pkr} = Rs {separate_total}. "
            f"Shared run: Rs {rule.shared_run_base_pkr} + Rs {rule.shared_per_stop_pkr} x {n} stops = "
            f"Rs {shared_run_cost(rule, n)}, split = Rs {fee} per household."
        ),
    }
