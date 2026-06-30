"""
exposure-engine: a deterministic, auditable engine for quantifying a business's
exposure to market moves and pricing hedges.

Each exposure type lives in its own module and returns the same standard
ExposureResult (a dollar number plus the full reasoning chain). Today:
  * interest_rate  -- exposure of debt interest cost to rate moves.

Planned, as separate modules sharing this same contract:
  * inflation/CPI  -- exposure of input costs to CPI moves.
  * weather        -- exposure of revenue/cost to weather (e.g. degree days).
"""

from .base import ExposureResult, ReasoningStep, bps_to_decimal, format_usd
from .interest_rate import (
    DebtPosition,
    RateScenario,
    calculate_interest_rate_exposure,
    FLOATING,
    FIXED,
)

__all__ = [
    "ExposureResult",
    "ReasoningStep",
    "bps_to_decimal",
    "format_usd",
    "DebtPosition",
    "RateScenario",
    "calculate_interest_rate_exposure",
    "FLOATING",
    "FIXED",
]
