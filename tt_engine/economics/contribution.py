"""Contribution profit per order: the number every decision in the engine uses.

Views, GMV and ROAS are not profit. A product is a winner only when an order still
leaves money after everything it cost:

      list price
    − seller-funded discount
    = net price                       (what the order brings in)
    − landed cost                     (supplier + shipping to the buyer)
    − TikTok referral fee             (returned on refunds, minus the admin fee)
    − other platform fees             (planning buffer until your statement says otherwise)
    − creator commission              (only on orders that came through a creator)
    − refunds                         (lost revenue, admin fee, return label, lost stock)
    = contribution before ads         → break-even ROAS = net price ÷ contribution
    − ad cost per order               (net price ÷ actual ROAS)
    = contribution profit per order

Every assumption carries its source, so a page can say which numbers are yours, which
are TikTok's published rates, and which are planning estimates to replace.

Fee facts (checked Dec 2026; reverify, because fee schedules change):
  • Referral fee: 6% for most US categories in TikTok's published category table.
    Some seller blogs report 8% from Aug 4, 2026; TikTok's table did not show it.
  • Refund administration fee: 20% of the referral fee on a refunded order, capped at
    $5 per SKU (effective May 15, 2025).
  • Payment processing: several 2026 guides say it is folded into the US referral fee;
    others list a separate line. The 2% buffer covers either case until your first
    settlement statement shows your effective rate.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from typing import Optional

# Where a number came from. Shown next to every figure.
PUBLISHED = "published"   # TikTok's published rate
YOURS = "yours"           # you entered it (supplier quote, your price, your statement)
MEASURED = "measured"     # computed from your own logged orders and refunds
ESTIMATE = "estimate"     # planning assumption: replace it with your own number

SOURCE_LABEL = {
    PUBLISHED: "TikTok published",
    YOURS: "your number",
    MEASURED: "measured",
    ESTIMATE: "estimate",
}

# Used when nothing better is known. Matches the pipeline's category-prior fallback.
DEFAULT_REFUND_RATE = 0.06
# How many orders' worth of weight the category prior carries before your own refund
# data takes over. At 20 orders your measured rate and the prior count equally.
REFUND_PRIOR_WEIGHT = 20


@dataclass(frozen=True)
class FeeSpec:
    key: str
    default: float
    source: str
    label: str
    note: str
    lo: float = 0.0
    hi: float = 0.95
    money: bool = False   # dollars rather than a share of price


FEE_SPECS: tuple[FeeSpec, ...] = (
    FeeSpec("referral_rate", 0.06, PUBLISHED, "TikTok referral fee",
            "6% for most US categories in TikTok's published table. Reports of 8% from "
            "Aug 2026 are unconfirmed. Your settlement statement is the real answer."),
    FeeSpec("other_fee_rate", 0.02, ESTIMATE, "Other platform fees (buffer)",
            "Covers the reported 8% rate or a separate payment-processing line. Set it "
            "to 0 once a statement shows your effective fee."),
    FeeSpec("affiliate_rate", 0.15, ESTIMATE, "Creator commission",
            "What you pay a creator on orders they drive. 2026 US averages run about "
            "10–15%. You choose it."),
    FeeSpec("affiliate_share", 0.0, ESTIMATE, "Orders that pay commission",
            "Share of orders that come through a creator. 0 until creators post for you. "
            "GMV Max can spend on authorized creator videos, and those orders pay it too.",
            hi=1.0),
    FeeSpec("discount_rate", 0.0, ESTIMATE, "Seller-funded discount",
            "Coupons or flash deals you fund, as a share of list price. "
            "Discounts TikTok funds don't cost you."),
    FeeSpec("refund_admin_share", 0.20, PUBLISHED, "Refund admin fee",
            "On a refund TikTok returns the referral fee minus 20% of it (since May 15, "
            "2025).", hi=1.0),
    FeeSpec("refund_admin_cap", 5.0, PUBLISHED, "Refund admin fee cap",
            "The admin fee is capped at $5 per SKU.", hi=1000.0, money=True),
    FeeSpec("refund_recovery", 0.0, ESTIMATE, "Stock recovered on a refund",
            "Share of the landed cost you get back when an order is refunded. 0 is the "
            "dropshipping worst case: the item rarely comes back resellable.", hi=1.0),
    FeeSpec("return_shipping", 0.0, ESTIMATE, "Return label per refund",
            "What you pay to get an item back. 0 if refunds are returnless.",
            hi=1000.0, money=True),
)
SPEC_BY_KEY = {s.key: s for s in FEE_SPECS}


@dataclass
class FeeAssumptions:
    referral_rate: float = 0.06
    other_fee_rate: float = 0.02
    affiliate_rate: float = 0.15
    affiliate_share: float = 0.0
    discount_rate: float = 0.0
    refund_admin_share: float = 0.20
    refund_admin_cap: float = 5.0
    refund_recovery: float = 0.0
    return_shipping: float = 0.0
    # key -> source; anything missing is the spec's default source.
    sources: dict = field(default_factory=dict, compare=False)

    def source(self, key: str) -> str:
        return self.sources.get(key, SPEC_BY_KEY[key].source)

    @property
    def platform_rate(self) -> float:
        """Referral plus the other-fees buffer: TikTok's cut before refunds."""
        return self.referral_rate + self.other_fee_rate

    def with_values(self, **values: float) -> "FeeAssumptions":
        return replace(self, **values, sources=dict(self.sources))

    def rows(self) -> list[tuple[str, str, str, str]]:
        """(key, label, shown value, source label) for display."""
        out = []
        for spec in FEE_SPECS:
            v = getattr(self, spec.key)
            shown = f"${v:.2f}" if spec.money else f"{v * 100:g}%"
            out.append((spec.key, spec.label, shown, SOURCE_LABEL[self.source(spec.key)]))
        return out

    @property
    def estimates(self) -> list[str]:
        """Labels of assumptions that are still planning estimates."""
        return [s.label for s in FEE_SPECS if self.source(s.key) == ESTIMATE]


DEFAULT_FEES = FeeAssumptions()
_FEE_KEYS = tuple(f.name for f in fields(FeeAssumptions) if f.name != "sources")


# ── persistence (store_settings) ───────────────────────────────────────────────
def load_fees(db) -> FeeAssumptions:
    """Your saved fee assumptions; defaults for anything you haven't set."""
    values: dict[str, float] = {}
    sources: dict[str, str] = {}
    for key in _FEE_KEYS:
        raw = db.get_setting(f"fee.{key}", "")
        if raw == "":
            continue
        try:
            values[key] = float(raw)
        except ValueError:
            continue
        sources[key] = db.get_setting(f"fee.{key}.source", YOURS) or YOURS
    return replace(DEFAULT_FEES, **values, sources=sources)


def save_fee(db, key: str, value: float, source: str = YOURS) -> FeeAssumptions:
    """Validate and store one assumption. Percent inputs above 1 are read as percents
    (6 → 6%), so `fees --set referral_rate=8` does what you'd expect."""
    spec = SPEC_BY_KEY.get(key)
    if spec is None:
        raise ValueError(f"unknown fee '{key}' — one of: {', '.join(_FEE_KEYS)}")
    if not spec.money and value > 1.0:
        value = value / 100.0
    if not spec.lo <= value <= spec.hi:
        shown = f"${spec.hi:g}" if spec.money else f"{spec.hi * 100:g}%"
        raise ValueError(f"{spec.label} must be between {spec.lo:g} and {shown}")
    if source not in SOURCE_LABEL:
        raise ValueError(f"unknown source '{source}'")
    db.set_setting(f"fee.{key}", repr(round(value, 6)))
    db.set_setting(f"fee.{key}.source", source)
    return load_fees(db)


def reset_fee(db, key: str) -> FeeAssumptions:
    if key not in SPEC_BY_KEY:
        raise ValueError(f"unknown fee '{key}'")
    db.conn.execute("DELETE FROM store_settings WHERE key IN (?, ?)",
                    (f"fee.{key}", f"fee.{key}.source"))
    db.conn.commit()
    return load_fees(db)


# ── the math ───────────────────────────────────────────────────────────────────
@dataclass
class UnitEconomics:
    """Expected money per order placed, before and after ads."""
    list_price: float
    supplier_cost: float
    ship_cost: float
    fees: FeeAssumptions
    refund_rate: float
    refund_source: str
    net_price: float
    discount: float
    landed: float
    referral_fee: float
    other_fees: float
    affiliate_cost: float
    refund_cost: float
    contribution: float
    contribution_margin: float
    breakeven_roas: float
    max_cpa: float
    landed_source: str = YOURS
    price_source: str = YOURS

    @property
    def profitable_before_ads(self) -> bool:
        return self.contribution > 0

    def profit_at_roas(self, roas: float) -> float:
        """Contribution per order once ads that returned `roas` paid for it."""
        if roas <= 0:
            return -float("inf")
        return self.contribution - self.net_price / roas

    def ad_cost_at_roas(self, roas: float) -> float:
        return self.net_price / roas if roas > 0 else float("inf")

    def target_roas(self, profit_share: float = 0.25) -> float:
        """The ROAS that keeps `profit_share` of contribution as profit after ads.
        At 25% you spend at most 75% of contribution on ads."""
        if self.contribution <= 0:
            return float("inf")
        spend_per_order = self.contribution * (1.0 - profit_share)
        return self.net_price / spend_per_order if spend_per_order > 0 else float("inf")

    def waterfall(self) -> list[tuple[str, float, str]]:
        """(line, $ per order, source label). Costs are negative."""
        f = self.fees
        price_label = ("List price" if self.price_source == YOURS
                       else "List price (market price until you set yours)")
        rows: list[tuple[str, float, str]] = [
            (price_label, self.list_price, SOURCE_LABEL[self.price_source])]
        if self.discount:
            rows.append(("Seller discount", -self.discount, SOURCE_LABEL[f.source("discount_rate")]))
        rows += [
            ("Landed cost (supplier + shipping)", -self.landed, SOURCE_LABEL[self.landed_source]),
            (f"Referral fee ({f.referral_rate * 100:g}%)", -self.referral_fee,
             SOURCE_LABEL[f.source("referral_rate")]),
        ]
        if self.other_fees:
            rows.append((f"Other platform fees ({f.other_fee_rate * 100:g}%)", -self.other_fees,
                         SOURCE_LABEL[f.source("other_fee_rate")]))
        if self.affiliate_cost:
            rows.append((f"Creator commission ({f.affiliate_rate * 100:g}% on "
                         f"{f.affiliate_share * 100:g}% of orders)", -self.affiliate_cost,
                         SOURCE_LABEL[f.source("affiliate_share")]))
        rows.append((f"Refunds ({self.refund_rate * 100:.1f}% of orders)", -self.refund_cost,
                     SOURCE_LABEL[self.refund_source]))
        rows.append(("Contribution before ads", self.contribution, ""))
        return rows

    def render(self, roas: Optional[float] = None) -> str:
        lines = [f"{label:<46} {amount:>9.2f}   {src}" for label, amount, src
                 in self.waterfall()]
        be = ("never (no contribution to spend)" if self.breakeven_roas == float("inf")
              else f"{self.breakeven_roas:.2f}")
        lines += ["",
                  f"Contribution margin  {self.contribution_margin * 100:.1f}% of net price",
                  f"Break-even ROAS      {be}",
                  f"Max cost per order   ${max(self.max_cpa, 0):.2f}"]
        if roas is not None:
            lines.append(f"At ROAS {roas:.2f}: ad cost ${self.ad_cost_at_roas(roas):.2f}/order "
                         f"→ profit ${self.profit_at_roas(roas):.2f}/order")
        return "\n".join(lines)


def unit_economics(
    price: float,
    supplier_cost: float,
    ship_cost: float = 0.0,
    fees: Optional[FeeAssumptions] = None,
    refund_rate: Optional[float] = None,
    refund_source: str = ESTIMATE,
    landed_source: str = YOURS,
    price_source: str = YOURS,
) -> UnitEconomics:
    """Expected contribution per order placed.

    `price` is the list price of the order and costs are for the whole order (scale them
    yourself for bundles). Refunds: the buyer gets the net price back, TikTok returns
    the referral fee minus its admin fee, commission is reversed, and you recover only
    `refund_recovery` of the landed cost.
    """
    f = fees or DEFAULT_FEES
    if refund_rate is None:
        refund_rate, refund_source = DEFAULT_REFUND_RATE, ESTIMATE
    r = min(max(refund_rate, 0.0), 1.0)

    discount = price * f.discount_rate
    net = price - discount
    landed = supplier_cost + ship_cost
    full_referral = net * f.referral_rate
    referral_kept = (1.0 - r) * full_referral
    admin_fee = min(f.refund_admin_share * full_referral, f.refund_admin_cap)
    other = net * f.other_fee_rate
    affiliate = (1.0 - r) * f.affiliate_share * f.affiliate_rate * net
    refund_cost = r * (net + admin_fee + f.return_shipping - f.refund_recovery * landed)

    contribution = net - landed - referral_kept - other - affiliate - refund_cost
    margin = contribution / net if net > 0 else 0.0
    breakeven = net / contribution if contribution > 0 else float("inf")
    return UnitEconomics(
        list_price=price, supplier_cost=supplier_cost, ship_cost=ship_cost, fees=f,
        refund_rate=r, refund_source=refund_source, net_price=net, discount=discount,
        landed=landed, referral_fee=referral_kept, other_fees=other,
        affiliate_cost=affiliate, refund_cost=refund_cost, contribution=contribution,
        contribution_margin=margin, breakeven_roas=breakeven, max_cpa=contribution,
        landed_source=landed_source, price_source=price_source,
    )


def price_for_contribution_margin(
    landed: float, margin: float, fees: Optional[FeeAssumptions] = None,
    refund_rate: Optional[float] = None,
) -> float:
    """The lowest list price whose contribution margin (on net price) reaches `margin`.
    Contribution is linear in price apart from the capped refund admin fee, and the cap
    can only raise contribution, so the linear solution is enough. The loop only guards
    against float rounding."""
    f = fees or DEFAULT_FEES
    r = DEFAULT_REFUND_RATE if refund_rate is None else refund_rate
    keep = (1.0 - f.discount_rate) * (
        (1.0 - r) * (1.0 - f.referral_rate - f.affiliate_share * f.affiliate_rate)
        - f.other_fee_rate - r * f.refund_admin_share * f.referral_rate - margin)
    fixed = landed * (1.0 - r * f.refund_recovery) + r * f.return_shipping
    if keep <= 0:
        raise ValueError("fees, refunds and margin take the whole price — no price works")
    price = fixed / keep
    for _ in range(10_000):
        if unit_economics(price, landed, 0.0, f, r).contribution_margin >= margin - 1e-9:
            return price
        price += 0.01
    return price
