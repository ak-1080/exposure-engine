"""
Shared primitives for the exposure engine.

Every exposure module (interest-rate, and later CPI/inflation, weather, FX, ...)
returns the same kind of object: a final dollar number PLUS the full reasoning
chain that produced it. This file defines that shared contract so the engine
stays consistent and auditable as new exposure types are added.

Design goals:
  * Deterministic. No randomness, no LLM calls, no network. Same inputs -> same
    output, every time. This is a financial tool; numbers must be reproducible.
  * Traceable. The answer is never a bare float. It always travels with the
    step-by-step arithmetic that derived it, so a human can audit it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List


# --------------------------------------------------------------------------- #
# Small, dependency-free formatting / conversion helpers.
# Centralised here so every module formats money and rates identically.
# --------------------------------------------------------------------------- #

def bps_to_decimal(bps: float) -> float:
    """Convert basis points to a decimal rate.

    1 basis point (bp) = 0.01% = 0.0001 in decimal.
    So 250 bps = 2.50% = 0.0250, and 100 bps = 1.00% = 0.0100.

    This is the universal market convention for quoting rate spreads and moves
    (e.g. "SOFR + 250bps", "the Fed hiked 75bps").
    """
    return bps / 10_000.0


def decimal_to_pct_str(rate: float) -> str:
    """Render a decimal rate as a human percentage string (0.025 -> '2.500%')."""
    return f"{rate * 100:.3f}%"


def clamp(value: float, floor: float | None = None, cap: float | None = None) -> float:
    """Clamp `value` to the inclusive band [floor, cap].

    A `None` bound means "no bound on that side". Used to apply interest-rate
    caps and floors to an index level:
        clamp(index, floor, cap) = min(max(index, floor), cap)
    """
    if floor is not None and value < floor:
        value = floor
    if cap is not None and value > cap:
        value = cap
    return value


def round_cents(amount: float) -> float:
    """Round a dollar amount to the nearest cent.

    Money is denominated in whole cents, so every dollar figure the engine
    reports is rounded to 2 decimals. This also removes IEEE-754 floating-point
    noise (e.g. 16000.000000000015 -> 16000.0) so outputs are exact and
    reproducible — important for a financial tool whose numbers must reconcile.
    """
    return round(amount, 2)


def format_usd(amount: float) -> str:
    """Render a dollar amount with thousands separators and 2 decimals."""
    return f"${amount:,.2f}"


# --------------------------------------------------------------------------- #
# The reasoning chain: an ordered list of human-readable steps. Each step is a
# label, the arithmetic, and the resulting value, so the final number can be
# defended line by line.
# --------------------------------------------------------------------------- #

@dataclass
class ReasoningStep:
    """One auditable line of the derivation."""
    label: str          # what this step computes, e.g. "Annual interest impact"
    expression: str     # the arithmetic shown explicitly, e.g. "$5,000,000 x 1.000%"
    value: str          # the result of this step, formatted, e.g. "$50,000.00"

    def render(self) -> str:
        return f"{self.label}: {self.expression} = {self.value}"


@dataclass
class ExposureResult:
    """The standard return type for every exposure calculation.

    Attributes:
        exposure_type: which module produced this (e.g. "interest_rate").
        headline_dollar_impact: the single number a user would quote.
        inputs: echo of the inputs used, for the audit trail.
        steps: the ordered reasoning chain that derived the headline number.
        notes: any caveats / methodology notes attached to this result.
    """
    exposure_type: str
    headline_dollar_impact: float
    inputs: dict = field(default_factory=dict)
    steps: List[ReasoningStep] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def add_step(self, label: str, expression: str, value: str) -> None:
        self.steps.append(ReasoningStep(label=label, expression=expression, value=value))

    def render(self) -> str:
        """Produce the full, human-auditable explanation as a printable string."""
        lines: List[str] = []
        lines.append(f"=== {self.exposure_type} exposure ===")
        if self.inputs:
            lines.append("Inputs:")
            for k, v in self.inputs.items():
                lines.append(f"  - {k}: {v}")
        lines.append("Derivation (show the work):")
        for i, step in enumerate(self.steps, start=1):
            lines.append(f"  {i}. {step.render()}")
        lines.append(f"ANSWER -> {format_usd(self.headline_dollar_impact)}")
        if self.notes:
            lines.append("Notes:")
            for note in self.notes:
                lines.append(f"  * {note}")
        return "\n".join(lines)

    def print_report(self) -> None:
        print(self.render())
