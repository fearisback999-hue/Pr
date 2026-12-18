"""Profit optimizer: creator-commission scenarios, an honest offer sweep, and a leak
check against your actual test logs.

The scorer already uses the full contribution stack (referral fee, other platform fees,
discounts, refunds). What it does not know is how many of your orders will come through
creators. This module shows the same product when every order pays a creator
commission, so you can see whether creator-driven sales still make money.

What the offer sweep does NOT do: pretend to know demand elasticity. Nobody knows how
conversion changes at $34.99 vs $39.99 until you test it. The sweep shows the exact
profit/break-even math at each price and bundle inside your constraints (impulse band,
margin floor) and ranks by profit-per-order — the decision stays yours, informed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from ..db import models
from .calculator import MARGIN_FLOOR, Economics, compute_economics
from .contribution import DEFAULT_FEES, FeeAssumptions, unit_economics

# The "other platform fees" planning buffer (see contribution.py): covers a separate
# payment-processing line or the reported-but-unconfirmed 8% referral rate. Replace it
# with your effective rate once a settlement statement shows it (`fees --set`).
DEFAULT_PAYMENT_RATE = DEFAULT_FEES.other_fee_rate
IMPULSE_LO, IMPULSE_HI = 15.0, 50.0   # matches the scorer's impulse price band


@dataclass
class TrueEconomics:
    base: Economics                  # own-ads view: the full stack, no creator commission
    payment_rate: float
    affiliate_rate: float
    true_fee: float                  # referral + other fees + commission, $ per order
    true_profit: float               # contribution per order when a creator drove it
    true_margin: float
    true_breakeven_roas: float
    true_max_cac: float

    @property
    def summary(self) -> str:
        b = self.base
        be = ("never" if b.breakeven_roas == float("inf") else f"{b.breakeven_roas:.2f}")
        tbe = ("never" if self.true_breakeven_roas == float("inf")
               else f"{self.true_breakeven_roas:.2f}")
        return (
            f"Own-ads order (no commission): {b.contribution_margin*100:.0f}% contribution "
            f"margin · break-even {be}\n"
            f"Creator-driven order ({b.fee_rate*100:.0f}% referral + "
            f"{self.payment_rate*100:.1f}% other fees + {self.affiliate_rate*100:.0f}% "
            f"commission, refunds included): {self.true_margin*100:.0f}% margin"
            f" · contribution ${self.true_profit:.2f}/order · break-even {tbe}"
            f" · max CAC ${self.true_max_cac:.2f}"
        )


def true_economics(
    sell_price: float,
    supplier_cost: float,
    ship_cost: float = 0.0,
    payment_rate: float = DEFAULT_PAYMENT_RATE,
    affiliate_rate: float = 0.0,
    return_rate: Optional[float] = None,
    fees: Optional[FeeAssumptions] = None,
) -> TrueEconomics:
    """The order when a creator drove it (every order pays `affiliate_rate`), next to
    the own-ads view. affiliate_rate 0 makes the two identical."""
    stack = (fees or DEFAULT_FEES).with_values(other_fee_rate=payment_rate)
    base = compute_economics(sell_price, supplier_cost, ship_cost,
                             return_rate=return_rate,
                             fees=stack.with_values(affiliate_share=0.0))
    unit = unit_economics(sell_price, supplier_cost, ship_cost,
                          stack.with_values(affiliate_rate=affiliate_rate,
                                            affiliate_share=1.0 if affiliate_rate else 0.0),
                          return_rate)
    true_fee = unit.referral_fee + unit.other_fees + unit.affiliate_cost
    return TrueEconomics(
        base=base, payment_rate=payment_rate, affiliate_rate=affiliate_rate,
        true_fee=round(true_fee, 2), true_profit=round(unit.contribution, 2),
        true_margin=round(unit.contribution_margin, 4),
        true_breakeven_roas=(round(unit.breakeven_roas, 2)
                             if unit.breakeven_roas != float("inf") else float("inf")),
        true_max_cac=round(max(unit.contribution, 0.0), 2),
    )


@dataclass
class OfferOption:
    label: str
    order_price: float               # what the buyer pays per order
    units: int
    true_margin: float
    true_profit_per_order: float
    true_breakeven_roas: float
    in_impulse_band: bool
    above_floor: bool

    @property
    def viable(self) -> bool:
        return self.above_floor and self.true_profit_per_order > 0

    @property
    def line(self) -> str:
        flags = []
        if not self.above_floor:
            flags.append(f"below {MARGIN_FLOOR*100:.0f}% floor")
        if not self.in_impulse_band:
            flags.append("outside $15–50 impulse band")
        tail = ("  ⚠ " + ", ".join(flags)) if flags else ""
        return (f"{self.label:<28} ${self.order_price:>7.2f}/order · "
                f"margin {self.true_margin*100:>3.0f}% · profit ${self.true_profit_per_order:>6.2f} · "
                f"break-even {self.true_breakeven_roas:.2f}{tail}")


@dataclass
class OptimizerReport:
    product_id: str
    current: TrueEconomics
    options: list[OfferOption] = field(default_factory=list)
    recommendation: Optional[OfferOption] = None
    leaks: list[str] = field(default_factory=list)

    def render(self) -> str:
        lines = [
            f"# Profit optimizer — {self.product_id}",
            "",
            "## Own ads vs creator-driven orders (full fee stack, refunds included)",
            "",
            self.current.summary,
            "",
            "## Offer sweep (math per option — demand elasticity is NOT modeled;",
            "## you learn conversion by testing, this shows what each test must beat)",
            "",
            *[f"  {'★ ' if o is self.recommendation else '  '}{o.line}" for o in self.options],
            "",
        ]
        if self.recommendation:
            r = self.recommendation
            lines += [
                f"**Recommended structure: {r.label}** — highest profit/order that stays "
                f"inside the impulse band and above the margin floor with creator "
                f"commission paid. Ads must beat ROAS {r.true_breakeven_roas:.2f} on this "
                "structure to make money.",
                "",
            ]
        else:
            lines += ["**No offer structure clears the margin floor once creator "
                      "commission and refunds are paid.** Renegotiate the supplier cost "
                      "or drop the product — don't launch into guaranteed negative "
                      "margin.", ""]
        if self.leaks:
            lines += ["## Profit leaks & reality checks", ""]
            lines += [f"- {leak}" for leak in self.leaks]
        return "\n".join(lines) + "\n"


def optimize_offer(
    product_id: str,
    sell_price: float,
    supplier_cost: float,
    ship_cost: float = 0.0,
    payment_rate: float = DEFAULT_PAYMENT_RATE,
    affiliate_rate: float = 0.15,
    return_rate: Optional[float] = None,
    tests: Sequence[models.Test] = (),
) -> OptimizerReport:
    """Sweep single-unit price points and bundle structures with creator commission
    and refunds paid.
    Bundles reuse the researched pattern: 2-pack ≈ 1.7–1.8× unit price, 3-pack ≈ 2.4×."""
    current = true_economics(sell_price, supplier_cost, ship_cost,
                             payment_rate, affiliate_rate, return_rate)

    options: list[OfferOption] = []
    # Single-unit price grid: −20% … +30% of current price.
    for mult in (0.8, 0.9, 1.0, 1.1, 1.2, 1.3):
        price = round(sell_price * mult, 2)
        te = true_economics(price, supplier_cost, ship_cost,
                            payment_rate, affiliate_rate, return_rate)
        options.append(OfferOption(
            label=f"single @ {mult:.0%} price", order_price=price, units=1,
            true_margin=te.true_margin, true_profit_per_order=te.true_profit,
            true_breakeven_roas=te.true_breakeven_roas,
            in_impulse_band=IMPULSE_LO <= price <= IMPULSE_HI,
            above_floor=te.true_margin >= MARGIN_FLOOR,
        ))
    # Bundles at the current unit price.
    for qty, mult, label in ((2, 1.75, "2-pack @ 1.75× unit"),
                             (3, 2.40, "3-pack @ 2.40× unit")):
        price = round(sell_price * mult, 2)
        te = true_economics(price, supplier_cost * qty, ship_cost * qty,
                            payment_rate, affiliate_rate, return_rate)
        options.append(OfferOption(
            label=label, order_price=price, units=qty,
            true_margin=te.true_margin, true_profit_per_order=te.true_profit,
            true_breakeven_roas=te.true_breakeven_roas,
            in_impulse_band=IMPULSE_LO <= price <= IMPULSE_HI,
            above_floor=te.true_margin >= MARGIN_FLOOR,
        ))

    viable_in_band = [o for o in options if o.viable and o.in_impulse_band]
    rec = max(viable_in_band, key=lambda o: o.true_profit_per_order) if viable_in_band else None

    leaks: list[str] = []
    if current.base.contribution_margin >= MARGIN_FLOOR > current.true_margin:
        leaks.append(
            f"THE BIG ONE: this product clears the {MARGIN_FLOOR*100:.0f}% floor on your "
            f"own ads ({current.base.contribution_margin*100:.0f}%) but NOT on "
            f"creator-driven orders ({current.true_margin*100:.0f}%) — at this price a "
            f"{current.affiliate_rate*100:.0f}% commission eats the margin")
    base_be = current.base.breakeven_roas
    fee_delta = current.true_breakeven_roas - base_be
    if fee_delta > 0 and current.true_breakeven_roas != float("inf") and base_be != float("inf"):
        leaks.append(
            f"creator-driven orders need ROAS {current.true_breakeven_roas:.2f}, not "
            f"{base_be:.2f} — judge any ad running on a creator's video against the "
            f"higher bar (+{fee_delta:.2f})")
    if tests:
        priced = [t for t in tests if t.roas is not None and t.spend > 0]
        if priced:
            spend = sum(t.spend for t in priced)
            revenue = sum(t.spend * t.roas for t in priced)
            actual = revenue / spend if spend else 0.0
            verdict = ("ABOVE" if actual >= current.true_breakeven_roas else "BELOW")
            leaks.append(
                f"actuals: blended ROAS {actual:.2f} over ${spend:.0f} logged spend — "
                f"{verdict} the true break-even {current.true_breakeven_roas:.2f}"
                + ("" if verdict == "ABOVE" else " — you are currently paying to sell"))
    if return_rate:
        unit = current.base.unit
        drag = unit.refund_cost if unit else 0.0
        leaks.append(
            f"refunds at {return_rate*100:.0f}% cost ~${drag:.2f} per order placed "
            "(lost revenue + admin fee + stock you don't get back) — already inside "
            "the numbers above")
    leaks.append(f"other platform fees are a {payment_rate*100:.1f}% planning buffer — "
                 "replace it with the effective rate from your settlement statement "
                 "once you have one (override: --payment)")

    return OptimizerReport(product_id=product_id, current=current,
                           options=options, recommendation=rec, leaks=leaks)
