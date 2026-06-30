"""
Verification suite for the interest-rate exposure calculator.

These tests are the most important part of the module: they pin the math against
numbers we already trust. If a test fails, the rule is to fix the MATH, not the
test.

Each test prints what it checked and whether the math held, so the suite doubles
as a human-readable audit report. Run either way:

    pytest -s tests/test_interest_rate.py
    python  tests/test_interest_rate.py
"""

from __future__ import annotations

import os
import sys

# Allow running directly (python tests/test_interest_rate.py) as well as via pytest.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from exposure_engine import (  # noqa: E402
    DebtPosition,
    RateScenario,
    calculate_interest_rate_exposure,
)

# Collect a short summary line per check so we can print a clean report at the end.
_SUMMARY: list[tuple[str, str, str]] = []  # (name, what-was-checked, PASS/FAIL detail)


def _record(name: str, checked: str, detail: str) -> None:
    _SUMMARY.append((name, checked, detail))


# --------------------------------------------------------------------------- #
# TEST 1 (the anchor): clean direct case.
#   $5,000,000 floating loan, +1 percentage point -> exactly $50,000.
#   5,000,000 x 0.01 = 50,000. If this isn't exact, the engine is broken.
# --------------------------------------------------------------------------- #

def test_clean_5m_floating_plus_1pp_is_exactly_50000():
    position = DebtPosition(
        principal=5_000_000,
        rate_type="floating",
        all_in_rate=0.075,            # 7.5% all-in today (level doesn't affect the move)
        months_to_next_reset=0,       # resets now -> full annualized impact applies
    )
    scenario = RateScenario(rate_shift_bps=100, label="+1.00 percentage point")

    result = calculate_interest_rate_exposure(position, scenario)
    result.print_report()

    assert result.headline_dollar_impact == 50_000.0, (
        f"Expected exactly $50,000, got {result.headline_dollar_impact}"
    )
    _record(
        "clean_5M_floating_+1pp",
        "$5M floating, +1pp must equal exactly $50,000 (5,000,000 x 1.0%)",
        f"PASS -> ${result.headline_dollar_impact:,.2f}",
    )


# --------------------------------------------------------------------------- #
# TEST 2: fixed-rate debt of any size -> exposure must be $0.
# --------------------------------------------------------------------------- #

def test_fixed_rate_debt_has_zero_exposure():
    for principal in (250_000, 5_000_000, 42_000_000):
        position = DebtPosition(
            principal=principal,
            rate_type="fixed",
            all_in_rate=0.061,
        )
        scenario = RateScenario(rate_shift_bps=300, label="+3.00 percentage points")
        result = calculate_interest_rate_exposure(position, scenario)

        assert result.headline_dollar_impact == 0.0, (
            f"Fixed-rate ${principal:,} should have $0 exposure, "
            f"got {result.headline_dollar_impact}"
        )
    # Print one representative report.
    result.print_report()
    _record(
        "fixed_rate_zero_exposure",
        "Fixed-rate debt of any size must have $0 rate exposure (locked rate)",
        "PASS -> $0.00 for $250K, $5M, $42M at a +3pp move",
    )


# --------------------------------------------------------------------------- #
# TEST 3: partial-horizon. A reset 6 months out means the new rate is in effect
#   for only half of the first 12 months.
#   Headline (run-rate) stays full; first-year horizon impact = half.
#   $10M x +2pp = $200,000 run-rate; reset in 6 months -> $100,000 first year.
# --------------------------------------------------------------------------- #

def test_partial_horizon_halves_first_year_impact():
    position = DebtPosition(
        principal=10_000_000,
        rate_type="floating",
        index_rate=0.053,             # SOFR ~5.30%
        spread_bps=250,               # + 250bps -> 7.80% all-in
        reset_frequency_months=3,
        months_to_next_reset=6,
    )
    scenario = RateScenario(rate_shift_bps=200, label="+2.00 percentage points")
    result = calculate_interest_rate_exposure(position, scenario)
    result.print_report()

    # Headline is the full annualized run-rate.
    assert result.headline_dollar_impact == 200_000.0, (
        f"Expected $200,000 run-rate, got {result.headline_dollar_impact}"
    )
    # Horizon-adjusted (first-year) impact is half, surfaced in inputs.
    assert result.inputs["horizon_adjusted_impact"] == "$100,000.00", (
        f"Expected $100,000.00 first-year, got {result.inputs['horizon_adjusted_impact']}"
    )
    _record(
        "partial_horizon_6mo",
        "$10M floating, +2pp, reset 6mo out: $200K run-rate, $100K first-year",
        f"PASS -> run-rate ${result.headline_dollar_impact:,.2f}, "
        f"first-year {result.inputs['horizon_adjusted_impact']}",
    )


# --------------------------------------------------------------------------- #
# TEST 4: order-of-magnitude cross-check against the prior demand-elasticity
#   model. THIS IS A SANITY CHECK, NOT AN EQUALITY.
#
#   The prior model was a DEMAND-ELASTICITY model: for a mortgage broker /
#   developer with ~$1.2M revenue, a +1.5pp rate rise drove roughly an 8.4%
#   REVENUE impact -> ~$100,800. That measures lost revenue via demand, which is
#   a different quantity from this module's INTEREST-COST exposure.
#
#   What we cross-check: on a comparable ~$1.2M notional, our interest-cost
#   number for the same +1.5pp move should land in the same broad order of
#   magnitude (tens of thousands on a ~$1M business), not off by 100x. We assert
#   the ratio is within [0.1x, 10x] and print the comparison for the human.
# --------------------------------------------------------------------------- #

def test_order_of_magnitude_vs_elasticity_model():
    elasticity_revenue_impact = 1_200_000 * 0.084  # = $100,800 (separate model)

    position = DebtPosition(
        principal=1_200_000,
        rate_type="floating",
        all_in_rate=0.080,
        months_to_next_reset=0,
    )
    scenario = RateScenario(rate_shift_bps=150, label="+1.50 percentage points")
    result = calculate_interest_rate_exposure(position, scenario)
    result.print_report()

    interest_impact = result.headline_dollar_impact  # 1,200,000 x 1.5% = $18,000

    # Exact, deterministic anchor for our own number.
    assert interest_impact == 18_000.0, (
        f"Expected $18,000 interest impact, got {interest_impact}"
    )

    # Order-of-magnitude band: same ballpark, not the same number.
    ratio = interest_impact / elasticity_revenue_impact
    assert 0.1 <= ratio <= 10.0, (
        f"Interest-cost impact {interest_impact} is out of the same order of "
        f"magnitude as the elasticity revenue impact {elasticity_revenue_impact} "
        f"(ratio {ratio:.2f})"
    )
    _record(
        "cross_check_vs_elasticity",
        "Order-of-magnitude sanity vs prior elasticity model (NOT an equality)",
        f"PASS -> interest-cost ${interest_impact:,.0f} vs elasticity-revenue "
        f"${elasticity_revenue_impact:,.0f} (ratio {ratio:.2f}, within 0.1x-10x)",
    )


# --------------------------------------------------------------------------- #
# TEST 5: the move's direction and a negative (rate cut) case behave correctly,
#   and exposure is independent of the starting rate level (it only depends on ΔR).
# --------------------------------------------------------------------------- #

def test_rate_cut_and_level_independence():
    # A -1pp cut on $5M floating saves $50,000 (negative impact).
    cut = calculate_interest_rate_exposure(
        DebtPosition(principal=5_000_000, rate_type="floating", all_in_rate=0.09),
        RateScenario(rate_shift_bps=-100, label="-1.00 percentage point"),
    )
    assert cut.headline_dollar_impact == -50_000.0

    # Same move, very different starting level -> identical impact (depends on ΔR only).
    low = calculate_interest_rate_exposure(
        DebtPosition(principal=5_000_000, rate_type="floating", all_in_rate=0.02),
        RateScenario(rate_shift_bps=100),
    )
    high = calculate_interest_rate_exposure(
        DebtPosition(principal=5_000_000, rate_type="floating", all_in_rate=0.12),
        RateScenario(rate_shift_bps=100),
    )
    assert low.headline_dollar_impact == high.headline_dollar_impact == 50_000.0
    _record(
        "direction_and_level_independence",
        "Rate cut yields a saving; impact depends only on ΔR, not starting level",
        "PASS -> -1pp => -$50,000; +1pp => $50,000 at both 2% and 12% start",
    )


# --------------------------------------------------------------------------- #
# TEST 6: rate CAP partially absorbs an upward move.
#   $8M IO bridge, SOFR 5.30% + 300bps, +0.75pp move, SOFR cap struck at 5.50%.
#   Index would go 5.30% -> 6.05%, but the cap holds it at 5.50%, so only
#   0.20% of the 0.75% passes through. $8M x 0.20% = $16,000 (vs $60,000 uncapped).
# --------------------------------------------------------------------------- #

def test_rate_cap_partially_absorbs_upward_move():
    pos = DebtPosition(
        principal=8_000_000, rate_type="floating",
        index_rate=0.053, spread_bps=300,
        index_cap=0.055,                 # SOFR cap, strike 5.50%
        months_to_next_reset=0,
    )
    result = calculate_interest_rate_exposure(
        pos, RateScenario(rate_shift_bps=75, label="+0.75 percentage point")
    )
    result.print_report()

    # Cross-check against the uncapped exposure on the identical position.
    uncapped = calculate_interest_rate_exposure(
        DebtPosition(principal=8_000_000, rate_type="floating",
                     index_rate=0.053, spread_bps=300, months_to_next_reset=0),
        RateScenario(rate_shift_bps=75),
    ).headline_dollar_impact
    assert uncapped == 60_000.0

    assert result.headline_dollar_impact == 16_000.0, (
        f"Expected $16,000 with cap, got {result.headline_dollar_impact}"
    )
    _record(
        "rate_cap_partial_absorb",
        "$8M IO bridge, +0.75pp, SOFR cap 5.50%: cap absorbs 0.55%, $16K not $60K",
        f"PASS -> capped ${result.headline_dollar_impact:,.0f} vs uncapped "
        f"${uncapped:,.0f}",
    )


# --------------------------------------------------------------------------- #
# TEST 7: a cap already at/below the current index fully neutralises the move.
#   SOFR 4.00%, cap strike 4.00%, +0.75pp -> both clamp to 4.00% -> $0 exposure.
# --------------------------------------------------------------------------- #

def test_cap_already_binding_zeroes_exposure():
    pos = DebtPosition(
        principal=8_000_000, rate_type="floating",
        index_rate=0.040, spread_bps=300,
        index_cap=0.040,                 # strike already at the current index
    )
    result = calculate_interest_rate_exposure(pos, RateScenario(rate_shift_bps=75))
    result.print_report()
    assert result.headline_dollar_impact == 0.0, (
        f"Cap already binding should give $0, got {result.headline_dollar_impact}"
    )
    _record(
        "cap_already_binding",
        "Cap strike already at the index: upward move fully neutralised -> $0",
        f"PASS -> ${result.headline_dollar_impact:,.2f}",
    )


# --------------------------------------------------------------------------- #
# TEST 8: a FLOOR limits the saving from a rate CUT.
#   SOFR 1.20%, floor 1.00%, -0.75pp cut. Index would fall to 0.45% but the floor
#   holds it at 1.00%, so the rate only drops 0.20%. $5M x -0.20% = -$10,000
#   saving (vs -$37,500 without the floor).
# --------------------------------------------------------------------------- #

def test_floor_limits_saving_on_rate_cut():
    pos = DebtPosition(
        principal=5_000_000, rate_type="floating",
        index_rate=0.012, spread_bps=300,
        index_floor=0.010,               # SOFR floor 1.00%
    )
    result = calculate_interest_rate_exposure(
        pos, RateScenario(rate_shift_bps=-75, label="-0.75 percentage point")
    )
    result.print_report()
    assert result.headline_dollar_impact == -10_000.0, (
        f"Expected -$10,000 saving with floor, got {result.headline_dollar_impact}"
    )
    _record(
        "floor_limits_rate_cut",
        "$5M, -0.75pp cut, SOFR floor 1.00%: floor caps the saving at -$10K not -$37.5K",
        f"PASS -> ${result.headline_dollar_impact:,.0f} saving (floor absorbed 0.55%)",
    )


# --------------------------------------------------------------------------- #
# TEST 9: supplying a cap/floor without the current index level is rejected.
#   Caps/floors are level-dependent, so the engine must refuse to guess.
# --------------------------------------------------------------------------- #

def test_cap_without_index_level_is_rejected():
    raised = False
    try:
        DebtPosition(principal=8_000_000, rate_type="floating",
                     all_in_rate=0.083, index_cap=0.055)  # no index_rate
    except ValueError:
        raised = True
    assert raised, "Expected ValueError when a cap is given without index_rate"
    _record(
        "cap_requires_index_level",
        "Cap/floor without a current index level must raise (no silent guessing)",
        "PASS -> ValueError raised as required",
    )


# --------------------------------------------------------------------------- #
# Script entry point: run every test, print a clean summary table.
# --------------------------------------------------------------------------- #

def _run_all() -> int:
    tests = [
        test_clean_5m_floating_plus_1pp_is_exactly_50000,
        test_fixed_rate_debt_has_zero_exposure,
        test_partial_horizon_halves_first_year_impact,
        test_order_of_magnitude_vs_elasticity_model,
        test_rate_cut_and_level_independence,
        test_rate_cap_partially_absorbs_upward_move,
        test_cap_already_binding_zeroes_exposure,
        test_floor_limits_saving_on_rate_cut,
        test_cap_without_index_level_is_rejected,
    ]
    failures = 0
    for t in tests:
        print("\n" + "#" * 78)
        print(f"# RUNNING: {t.__name__}")
        print("#" * 78)
        try:
            t()
        except AssertionError as e:
            failures += 1
            _record(t.__name__, "(see test)", f"FAIL -> {e}")

    print("\n" + "=" * 78)
    print("VERIFICATION SUMMARY  (what each test checked, and whether math held)")
    print("=" * 78)
    for name, checked, detail in _SUMMARY:
        print(f"\n[{name}]")
        print(f"   checked: {checked}")
        print(f"   result:  {detail}")

    print("\n" + "-" * 78)
    total = len(tests)
    passed = total - failures
    print(f"TOTAL: {passed}/{total} checks passed.")
    print("-" * 78)
    return failures


if __name__ == "__main__":
    sys.exit(1 if _run_all() else 0)
