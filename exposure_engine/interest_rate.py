"""
Interest-rate exposure calculator.

Given a business's debt position (floating or fixed) and a rate-move scenario,
compute the dollar impact on their ANNUAL interest cost, and expose every
intermediate step so a human can audit exactly how the number was derived.

--------------------------------------------------------------------------------
THE FINANCE (state the formula and why it is correct)
--------------------------------------------------------------------------------

1) Interest cost over a period (simple-interest / money-market convention):

       Interest = Principal x Rate x YearFraction

   This is the standard accrual formula for floating-rate commercial debt
   (term loans, revolvers, SOFR-based facilities). Rate is the annual rate;
   YearFraction is the accrual period as a fraction of a year under the loan's
   day-count convention (e.g. ACT/360 for SOFR loans). For a full year,
   YearFraction = 1.

   Reference: standard money-market day-count conventions; see Hull,
   "Options, Futures, and Other Derivatives" (interest-rate accrual), and the
   ISDA day-count fraction definitions (ACT/360, 30/360).

2) Sensitivity of annual interest cost to a parallel rate shift ΔR:

       ΔInterest_annual = Principal x ΔR        (for FLOATING debt, full year)

   Why this is correct: a floating-rate borrower pays (Index + Spread) on the
   outstanding balance. The spread is contractually fixed; the index moves. A
   parallel shift ΔR in the index changes the all-in rate by exactly ΔR, so the
   change in one year's cash interest is Principal x ΔR. (Note: this is the
   *cash interest expense* sensitivity, which is what a CFO feels on the P&L.
   It is distinct from the *price/PV* sensitivity (DV01) of a floating-rate
   note, which is ~0 because an FRN reprices to par at each reset. We are
   measuring cash cost, not market value.)

3) Fixed-rate debt:

       ΔInterest_annual = 0

   The contractual rate is locked for the term, so cash interest does not change
   when market rates move. The borrower has no rate exposure on that debt until
   it matures or is refinanced (refinancing risk is a separate exposure, out of
   scope for this module).

4) Reset timing (partial-horizon situations):

   A floating loan's rate is fixed until its next reset date. A shock today only
   flows into cash interest AFTER the next reset. So over the next 12 months:

       fraction_of_year_at_new_rate = 1 - (months_to_next_reset / 12)   (clamped to [0, 1])
       horizon_adjusted_impact = Principal x ΔR x fraction_of_year_at_new_rate

   The headline number we report is the full annualized run-rate
   (Principal x ΔR) — the steady-state extra cost once the new rate is in
   effect — because that is the figure a business uses for hedging decisions.
   The horizon-adjusted number is reported alongside it to reflect that, in the
   first year, the higher rate only applies for part of the year if a reset is
   still pending.

5) Rate caps and floors (interest-rate collars):

   Many floating loans embed a floor on the index (e.g. "SOFR floor 1.00%")
   and/or the borrower holds a rate cap (e.g. a purchased "SOFR cap, strike
   4.00%", often required by the lender on CRE bridge loans). The rate that
   actually accrues uses the CLAMPED index:

       effective_index = clamp(index, floor, cap) = min(max(index, floor), cap)

   So the interest impact of a move ΔR is driven by the change in the clamped
   index, not the raw move:

       effective_ΔR = clamp(index + ΔR, floor, cap) - clamp(index, floor, cap)
       ΔInterest    = Principal x effective_ΔR

   This one expression captures every case correctly:
     * cap absorbs part of an upward move once the strike is reached;
     * cap fully neutralises the move if the index is already at/above strike;
     * floor absorbs part/all of a rate CUT (limits the saving);
     * no cap/floor -> clamp is a no-op and effective_ΔR == ΔR (full pass-through).

   IMPORTANT: caps/floors are LEVEL-DEPENDENT. Whether a strike binds depends on
   where the current index sits relative to it, so the exposure is no longer
   independent of the starting level. When a cap or floor is supplied, the
   current INDEX LEVEL (index_rate) is therefore required.

   Reference: an interest-rate cap is a strip of caplets, each a call option on
   the index struck at the cap rate; a floor is the analogous strip of puts.
   See Hull, "Options, Futures, and Other Derivatives" (caps, floors, collars).
   This module values only the realised cash-flow effect of the strike on
   interest cost (intrinsic pass-through), not the option's time value/premium.

--------------------------------------------------------------------------------
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .base import (
    ExposureResult,
    bps_to_decimal,
    clamp,
    decimal_to_pct_str,
    format_usd,
    round_cents,
)

FLOATING = "floating"
FIXED = "fixed"


@dataclass
class DebtPosition:
    """A business's debt position.

    The current all-in rate can be supplied two ways:
      (a) directly via `all_in_rate` (decimal, e.g. 0.075 for 7.5%), or
      (b) as an index + spread, e.g. SOFR (index_rate) + 250bps (spread_bps).

    Either is fine; the all-in rate is only used for context/reporting — the
    exposure to a rate MOVE does not depend on the starting level (see the
    finance note: ΔInterest = Principal x ΔR).

    Attributes:
        principal: outstanding debt amount in dollars (e.g. 5_000_000).
        rate_type: "floating" or "fixed".
        all_in_rate: current all-in annual rate as a decimal (optional).
        index_rate: current index level as a decimal, e.g. SOFR = 0.053 (optional).
        spread_bps: contractual spread over the index, in basis points (optional).
        reset_frequency_months: how often a floating rate resets (e.g. 3 = quarterly).
        months_to_next_reset: months until the next reset (0 = resets today).
        index_floor: floor on the INDEX as a decimal (e.g. SOFR floor 1.00% -> 0.01).
            Optional. Requires index_rate to be supplied.
        index_cap: cap strike on the INDEX as a decimal (e.g. SOFR cap 4.00% -> 0.04).
            Optional. Requires index_rate to be supplied.
    """
    principal: float
    rate_type: str
    all_in_rate: Optional[float] = None
    index_rate: Optional[float] = None
    spread_bps: Optional[float] = None
    reset_frequency_months: Optional[float] = None
    months_to_next_reset: float = 0.0
    index_floor: Optional[float] = None
    index_cap: Optional[float] = None

    def __post_init__(self) -> None:
        rt = self.rate_type.strip().lower()
        if rt not in (FLOATING, FIXED):
            raise ValueError(
                f"rate_type must be '{FLOATING}' or '{FIXED}', got {self.rate_type!r}"
            )
        self.rate_type = rt
        if self.principal < 0:
            raise ValueError(f"principal must be non-negative, got {self.principal}")
        if self.months_to_next_reset < 0:
            raise ValueError(
                f"months_to_next_reset must be non-negative, got {self.months_to_next_reset}"
            )
        # Caps/floors are level-dependent, so we cannot evaluate them without
        # knowing where the index sits today. Fail loudly rather than guess.
        if (self.index_floor is not None or self.index_cap is not None) and self.index_rate is None:
            raise ValueError(
                "index_floor/index_cap require the current index level (index_rate) "
                "to be supplied, because whether a strike binds depends on the level."
            )
        if (
            self.index_floor is not None
            and self.index_cap is not None
            and self.index_floor > self.index_cap
        ):
            raise ValueError(
                f"index_floor ({self.index_floor}) cannot exceed index_cap ({self.index_cap})"
            )

    def resolved_all_in_rate(self) -> Optional[float]:
        """Return the current all-in rate as a decimal, from either input style."""
        if self.all_in_rate is not None:
            return self.all_in_rate
        if self.index_rate is not None and self.spread_bps is not None:
            return self.index_rate + bps_to_decimal(self.spread_bps)
        return None


@dataclass
class RateScenario:
    """A rate-move scenario, e.g. "+1 percentage point" -> rate_shift_bps=100.

    100 bps = 1.00 percentage point. A +1pp move is rate_shift_bps=+100.
    Negative values model rate declines.
    """
    rate_shift_bps: float
    label: str = ""

    @property
    def shift_decimal(self) -> float:
        return bps_to_decimal(self.rate_shift_bps)

    def describe(self) -> str:
        if self.label:
            return self.label
        sign = "+" if self.rate_shift_bps >= 0 else ""
        return f"{sign}{self.rate_shift_bps:g}bps ({sign}{self.rate_shift_bps / 100:g}pp)"


def calculate_interest_rate_exposure(
    position: DebtPosition,
    scenario: RateScenario,
) -> ExposureResult:
    """Compute the dollar impact of a rate move on annual interest cost.

    Returns an ExposureResult carrying:
      * headline_dollar_impact: the annualized run-rate change in interest cost.
      * a full reasoning chain (every intermediate step shown).
      * a horizon-adjusted figure stored in inputs/notes for partial-year cases.

    The math is deterministic and follows the formulas documented at the top of
    this module.
    """
    result = ExposureResult(exposure_type="interest_rate", headline_dollar_impact=0.0)

    # --- Echo inputs for the audit trail ------------------------------------ #
    current_rate = position.resolved_all_in_rate()
    result.inputs["principal"] = format_usd(position.principal)
    result.inputs["rate_type"] = position.rate_type
    if current_rate is not None:
        # Show how the all-in rate was assembled, if index+spread was used.
        if position.all_in_rate is None and position.index_rate is not None:
            result.inputs["current_all_in_rate"] = (
                f"{decimal_to_pct_str(position.index_rate)} index "
                f"+ {position.spread_bps:g}bps spread "
                f"= {decimal_to_pct_str(current_rate)}"
            )
        else:
            result.inputs["current_all_in_rate"] = decimal_to_pct_str(current_rate)
    result.inputs["scenario"] = scenario.describe()
    result.inputs["months_to_next_reset"] = f"{position.months_to_next_reset:g}"

    shift = scenario.shift_decimal

    # --- Step 1: identify the rate type and its exposure principle ---------- #
    if position.rate_type == FIXED:
        # Fixed rate is contractually locked: cash interest does not move.
        result.add_step(
            label="Rate type check",
            expression="fixed-rate debt -> contractual rate is locked for the term",
            value="exposure = $0 (no cash-interest sensitivity to rate moves)",
        )
        result.headline_dollar_impact = 0.0
        result.notes.append(
            "Fixed-rate debt has zero interest-rate exposure on cash interest "
            "cost until maturity/refinancing. Refinancing risk is a separate "
            "exposure, not modelled here."
        )
        result.inputs["horizon_adjusted_impact"] = format_usd(0.0)
        return result

    # Floating from here on.
    result.add_step(
        label="Rate type check",
        expression="floating-rate debt -> all-in rate moves 1:1 with the index",
        value="fully exposed to the rate move",
    )

    # --- Step 2: effective pass-through after any cap/floor ----------------- #
    # Without a cap/floor, the full move passes through (effective_shift == shift)
    # and exposure is independent of the starting level. With a cap and/or floor
    # on the index, only the change in the CLAMPED index passes through, so the
    # starting index level matters (validation guarantees index_rate is present).
    has_collar = position.index_floor is not None or position.index_cap is not None

    if has_collar:
        s0 = position.index_rate
        eff_now = clamp(s0, position.index_floor, position.index_cap)
        eff_new = clamp(s0 + shift, position.index_floor, position.index_cap)
        effective_shift = eff_new - eff_now

        collar_desc = []
        if position.index_floor is not None:
            collar_desc.append(f"floor {decimal_to_pct_str(position.index_floor)}")
        if position.index_cap is not None:
            collar_desc.append(f"cap {decimal_to_pct_str(position.index_cap)}")
        result.add_step(
            label="Effective index after collar",
            expression=(
                f"index {decimal_to_pct_str(s0)} -> {decimal_to_pct_str(s0 + shift)} "
                f"(raw move), clamped to [{', '.join(collar_desc)}]"
            ),
            value=(
                f"{decimal_to_pct_str(eff_now)} -> {decimal_to_pct_str(eff_new)}"
            ),
        )
        absorbed = shift - effective_shift
        result.add_step(
            label="Effective rate pass-through",
            expression=(
                f"clamped change = {decimal_to_pct_str(eff_new)} - {decimal_to_pct_str(eff_now)}; "
                f"collar absorbed {decimal_to_pct_str(absorbed)} of the "
                f"{decimal_to_pct_str(shift)} move"
            ),
            value=decimal_to_pct_str(effective_shift),
        )
        if abs(effective_shift) < 1e-12 and abs(shift) > 0:
            result.notes.append(
                "The cap/floor fully neutralises this move: the strike is already "
                "binding, so the rate the borrower pays does not change."
            )
        elif abs(absorbed) > 1e-12:
            result.notes.append(
                f"Collar absorbs {decimal_to_pct_str(absorbed)} of the "
                f"{decimal_to_pct_str(shift)} move; only "
                f"{decimal_to_pct_str(effective_shift)} reaches the borrower's rate."
            )
    else:
        effective_shift = shift

    # --- Step 3: annualized run-rate impact = Principal x effective_ΔR ------ #
    annual_impact = round_cents(position.principal * effective_shift)
    result.add_step(
        label="Annual interest impact (run-rate)",
        expression=(
            f"{format_usd(position.principal)} x {decimal_to_pct_str(effective_shift)} "
            f"(effective rate move)"
        ),
        value=format_usd(annual_impact),
    )
    result.headline_dollar_impact = annual_impact

    # --- Step 4: horizon adjustment for a pending reset --------------------- #
    # The shock only applies after the next reset. Within the first 12 months,
    # the higher rate is in effect for (12 - months_to_next_reset) months.
    months_at_new_rate = max(0.0, 12.0 - position.months_to_next_reset)
    fraction_at_new_rate = min(1.0, months_at_new_rate / 12.0)
    horizon_impact = round_cents(annual_impact * fraction_at_new_rate)

    if position.months_to_next_reset > 0:
        result.add_step(
            label="Reset-timing adjustment",
            expression=(
                f"new rate applies for {months_at_new_rate:g} of 12 months "
                f"(reset is {position.months_to_next_reset:g} months out); "
                f"{format_usd(annual_impact)} x {fraction_at_new_rate:.4f}"
            ),
            value=format_usd(horizon_impact),
        )
        result.notes.append(
            "Headline figure is the full annualized run-rate (steady-state). "
            f"First-year impact is {format_usd(horizon_impact)} because the rate "
            f"only resets in {position.months_to_next_reset:g} months."
        )
    else:
        result.notes.append(
            "Reset is due now (months_to_next_reset = 0), so the full annualized "
            "impact applies immediately; no horizon adjustment needed."
        )

    result.inputs["horizon_adjusted_impact"] = format_usd(horizon_impact)
    return result
