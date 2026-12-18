"""Unit economics. Every number is computed from inputs, nothing guessed.

Two views of the same order:
  • gross_* : price − landed cost − referral fee. The simple view, kept for reference.
  • contribution : what is left after ALL of it: referral fee, other platform fees,
    creator commission, seller discounts and refunds (see contribution.py).

Every decision uses contribution: the margin gate, break-even ROAS, max CAC, and the
kill/scale rules. A product can look fine at the gross view and still lose money on
every order once commission and refunds are counted. That gap is what this fixes.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

from .contribution import (
    DEFAULT_FEES,
    ESTIMATE,
    YOURS,
    FeeAssumptions,
    UnitEconomics,
    unit_economics,
)

FEE_RATE = DEFAULT_FEES.referral_rate  # TikTok Shop US referral fee, most categories (6%)
MARGIN_FLOOR = 0.45    # contribution margin below this disqualifies the product
MARGIN_TARGET = 0.60   # aim here or better


@dataclass
class Economics:
    sell_price: float
    supplier_cost: float
    ship_cost: float
    fee_rate: float
    landed_cost: float          # supplier + shipping
    fee: float                  # referral fee in $ (fee_rate × price)
    gross_profit: float         # price − landed − referral fee (the simple view)
    gross_margin: float         # gross_profit / price
    breakeven_roas: float       # net price ÷ contribution: what ads must return to not lose
    max_cac: float              # = contribution; pay more per order and you lose money
    return_rate: Optional[float] = None
    profit_after_returns: Optional[float] = None  # = contribution (kept for old callers)
    landed_known: bool = True   # False = no real supplier cost on file → refuse to score
    contribution: float = 0.0           # expected $ per order before ads, full stack
    contribution_margin: float = 0.0    # contribution / net price
    unit: Optional[UnitEconomics] = None

    @property
    def meets_floor(self) -> bool:
        return self.landed_known and self.contribution_margin >= MARGIN_FLOOR

    @property
    def summary(self) -> str:
        if not self.landed_known:
            return (f"${self.sell_price:.2f} sell · landed cost UNKNOWN — economics not "
                    f"scored (add a real supplier cost: `add-supplier`)")
        be = ("never" if self.breakeven_roas == float("inf")
              else f"{self.breakeven_roas:.2f}")
        s = (
            f"${self.sell_price:.2f} sell · ${self.landed_cost:.2f} landed · "
            f"{self.contribution_margin*100:.0f}% contribution margin · "
            f"${self.contribution:.2f} contribution/order · "
            f"break-even ROAS {be} · max CAC ${self.max_cac:.2f}"
        )
        if self.return_rate is not None:
            s += f" · returns {self.return_rate*100:.0f}%"
        return s


def unknown_economics(sell_price: float, return_rate: Optional[float] = None) -> Economics:
    """No real landed cost on file. Every derived number is zeroed rather than guessed —
    the scorer refuses to score Economics and the margin gate fails as unverifiable."""
    return Economics(
        sell_price=sell_price, supplier_cost=0.0, ship_cost=0.0, fee_rate=FEE_RATE,
        landed_cost=0.0, fee=0.0, gross_profit=0.0, gross_margin=0.0,
        breakeven_roas=float("inf"), max_cac=0.0, return_rate=return_rate,
        profit_after_returns=None, landed_known=False,
    )


def compute_economics(
    sell_price: float,
    supplier_cost: float,
    ship_cost: float = 0.0,
    fee_rate: float = FEE_RATE,
    return_rate: Optional[float] = None,
    fees: Optional[FeeAssumptions] = None,
    refund_source: str = ESTIMATE,
    landed_source: str = YOURS,
    price_source: str = YOURS,
) -> Economics:
    """`fees` is your saved fee stack (economics.contribution.load_fees); without it the
    published referral fee plus the planning defaults apply. `return_rate` is the share
    of orders refunded; None means unknown and a 6% planning estimate is used for the
    contribution math (the `return_rate` field stays None so callers can tell)."""
    if fees is None:
        fees = DEFAULT_FEES if fee_rate == DEFAULT_FEES.referral_rate else \
            DEFAULT_FEES.with_values(referral_rate=fee_rate)
    rate = fees.referral_rate
    landed_cost = supplier_cost + ship_cost
    fee = sell_price * rate
    gross_profit = sell_price - landed_cost - fee
    gross_margin = gross_profit / sell_price if sell_price else 0.0

    unit = unit_economics(sell_price, supplier_cost, ship_cost, fees, return_rate,
                          refund_source=refund_source, landed_source=landed_source,
                          price_source=price_source)
    return Economics(
        sell_price=sell_price, supplier_cost=supplier_cost, ship_cost=ship_cost,
        fee_rate=rate, landed_cost=landed_cost, fee=fee, gross_profit=gross_profit,
        gross_margin=gross_margin, breakeven_roas=unit.breakeven_roas,
        max_cac=max(unit.contribution, 0.0), return_rate=return_rate,
        profit_after_returns=unit.contribution, contribution=unit.contribution,
        contribution_margin=unit.contribution_margin, unit=unit,
    )


def add_profit(econ: Economics, extra: float) -> Economics:
    """Fold a fixed extra profit per order (e.g. an expected upsell) into both views."""
    contribution = econ.contribution + extra
    net = econ.unit.net_price if econ.unit else econ.sell_price
    gross = econ.gross_profit + extra
    return replace(
        econ,
        gross_profit=gross,
        gross_margin=gross / econ.sell_price if econ.sell_price else 0.0,
        contribution=contribution,
        contribution_margin=contribution / net if net else 0.0,
        breakeven_roas=net / contribution if contribution > 0 else float("inf"),
        max_cac=max(contribution, 0.0),
        profit_after_returns=contribution,
    )
