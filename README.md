# exposure-engine

A deterministic, auditable engine for quantifying a business's exposure to
market moves. No LLM calls in the calculation path — plain, traceable Python so
every number is defensible.

## Modules

- **`exposure_engine/interest_rate.py`** — interest-rate exposure: the dollar
  impact of a rate move on a business's annual interest cost. Handles
  floating-rate (fully exposed), fixed-rate (locked, $0 exposure),
  partial-horizon (pending reset), and **rate caps / floors** (collars on the
  index, e.g. a SOFR cap or floor) cases.
- **`exposure_engine/base.py`** — shared contract every exposure type returns:
  an `ExposureResult` carrying the headline dollar number **plus the full
  reasoning chain** that derived it.

The structure is built so additional exposure types (inflation/CPI, weather, …)
drop in as their own modules using the same `ExposureResult` contract.

## The finance (so it's verifiable against a reference)

For floating-rate debt, the change in one year's cash interest from a parallel
rate shift ΔR is:

```
ΔInterest_annual = Principal × ΔR
```

The contractual spread is fixed and the index moves 1:1, so a +1pp move changes
the all-in rate by exactly 1pp. This is the *cash interest expense* sensitivity
(what a CFO feels on the P&L), distinct from the PV/DV01 of a floating-rate note
(~0, since an FRN reprices to par at reset). Fixed-rate debt has zero exposure
until maturity/refinancing. A pending reset is reflected by pro-rating the first
year: the new rate only applies for `(12 − months_to_reset)` months. Full
derivation and citations are in the module docstring.

**Rate caps / floors.** When a loan has a cap or floor on the index (e.g. a
SOFR cap struck at 4.00%, or a SOFR floor of 1.00%), only the change in the
*clamped* index passes through to interest cost:

```
effective_ΔR = clamp(index + ΔR, floor, cap) − clamp(index, floor, cap)
ΔInterest    = Principal × effective_ΔR
```

A cap absorbs part or all of an upward move once the strike is reached; a floor
limits the saving on a rate cut. Because whether a strike binds depends on where
the index sits today, the current index level (`index_rate`) is **required**
when a cap/floor is supplied — the engine raises rather than guess. All dollar
outputs are rounded to the nearest cent for exact, reconcilable figures.

## Quick start

```python
from exposure_engine import DebtPosition, RateScenario, calculate_interest_rate_exposure

position = DebtPosition(principal=5_000_000, rate_type="floating",
                        index_rate=0.053, spread_bps=250)   # SOFR + 250bps
scenario = RateScenario(rate_shift_bps=100, label="+1.00 percentage point")

result = calculate_interest_rate_exposure(position, scenario)
result.print_report()        # prints the full, step-by-step derivation
print(result.headline_dollar_impact)   # 50000.0
```

## Verification

```
python tests/test_interest_rate.py      # human-readable summary report
pytest -s tests/test_interest_rate.py   # same checks under pytest
```

Anchored cases: `$5M` floating `+1pp` → **exactly $50,000**; fixed-rate of any
size → **$0**; `$10M` `+2pp` with reset 6 months out → `$200K` run-rate /
`$100K` first year; plus an order-of-magnitude cross-check against a prior
demand-elasticity model (a deliberately *separate* quantity — sanity check, not
an equality).
