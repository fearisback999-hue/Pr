"""Make the shop: everything that goes INTO a TikTok Shop listing, drafted from what the
engine actually knows — and a plain list of what only you can do.

What the engine can't do, and won't: open the shop. The seller application is your
legal identity — your ID, your EIN, your bank account. It's also an external action,
and nothing in this engine takes one without you. So the shop splits in two:

  • ONE-TIME SETUP (SHOP_SETUP) — the steps only you can take, in order.
  • A LISTING KIT per product — title, selling points, description, price, photo list,
    and the fields you have to measure. You paste it into Seller Center.

The kit never invents a fact. The engine knows the product's name, category, landed
cost and price; it does NOT know the bar's weight limit or the serum's ingredients.
Those come from the sample in your hands and the supplier's spec sheet, so the kit
leaves a [bracket] where each one goes. A listing that guesses a fact is how "not as
described" returns start, and those count against the shop's performance score.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from .creative.category_styles import style_for
from .creative.compliance import ComplianceReport, review_text
from .db import Database, models
from .economics.calculator import FEE_RATE, MARGIN_FLOOR, MARGIN_TARGET
from .economics.contribution import (
    DEFAULT_FEES,
    DEFAULT_REFUND_RATE,
    FeeAssumptions,
    load_fees,
    price_for_contribution_margin,
    unit_economics,
)
from .economics.product import listing_price, refund_estimate
from .sourcing import IMPULSE_CEILING, is_prohibited, rank_suppliers

# An example creator commission for the price table. You choose the real rate in
# Seller Center; this only shows what turning affiliates on does to the price.
EXAMPLE_COMMISSION = 0.15

# (step, how) — in order. Every one is yours; the engine prepares, you act.
SHOP_SETUP: tuple[tuple[str, str], ...] = (
    ("Apply for TikTok Shop",
     "In TikTok Shop Seller Center, with your ID, your business details (your EIN) and "
     "the bank account payouts go to. Approval takes days, so do this first."),
    ("Set your ship-from and return addresses",
     "Where orders ship from (you or your supplier) and where returns go."),
    ("Set up shipping",
     "TikTok's shipping or your own carrier, plus a handling time your supplier "
     "actually hits. A late order hurts the shop more than a slow promise."),
    ("Write your return policy",
     "The window you'll really honor. Buyers see it before they pay."),
    ("Name the shop and add a logo",
     "Plain and readable. Match it to the TikTok account names that will sell."),
    ("Link your selling accounts",
     "One TikTok account per actor lane (see Actors). Each one sells its own products."),
    ("List your first product",
     "Paste in a listing kit from this page. Check every [bracket] is filled."),
    ("Turn on affiliates once a listing is live",
     "Set a creator commission your margin can carry (each listing's price table "
     "shows what it does to your margin). Contacting creators stays your call."),
)

# The facts a buyer checks for each product type. Each one becomes a [bracket].
_FACTS: dict[str, tuple[str, ...]] = {
    "apparel": ("fabric, e.g. 95% cotton / 5% spandex",
                "sizes you stock, with measurements per size (measured, not copied)",
                "fit: true to size, runs small, or runs large"),
    "electronics": ("power: battery size or plug type",
                    "what it connects to / works with",
                    "what's NOT in the box (charger? cable?)"),
    "beauty": ("full ingredient list, exactly as on the label",
               "size in ml / oz",
               "skin or hair type it's made for"),
    "pet": ("size range by pet weight or neck/chest measurement",
            "material",
            "washable or wipe-clean"),
    "home": ("dimensions, measured on the sample",
             "material",
             "install: tools needed, or none"),
    "hobby": ("what it's compatible with",
              "material",
              "what's in the kit"),
    "accessories": ("dimensions, measured on the sample",
                    "material",
                    "closure or fit"),
    "toys": ("age range",
             "batteries: type, and whether they're included",
             "safety paperwork — US children's products need a Children's Product "
             "Certificate (CPC); get it from the supplier before you list"),
    "wellness": ("what it is and how it's used — no health claims",
                 "material or ingredients",
                 "size, plus any weight or load limit from the supplier spec"),
}
_DEFAULT_FACTS = ("dimensions, measured on the sample", "material", "what's in the box")

# Category-specific photos, added after the core set.
_EXTRA_PHOTOS: dict[str, tuple[tuple[str, str], ...]] = {
    "apparel": (("Size chart", "your own measurements per size, as an image"),
                ("On a body, front and back", "real fit, real fabric drape")),
    "electronics": (("Ports and buttons", "every connector, labelled"),
                    ("Switched on", "the screen or light actually working")),
    "beauty": (("Texture", "a swatch on skin, in daylight"),
               ("The label", "ingredients readable")),
    "pet": (("On a real pet", "fit is the whole question for pet buyers"),),
    "toys": (("Played with", "hands or a real kid, with a parent's permission"),
             ("The age label", "box or tag showing the age range")),
}


def _charm(x: float) -> float:
    """Round UP to the next .99 — never down, so the margin can't slip below the line."""
    up = math.ceil(x) - 0.01
    return round(up if up >= x else math.ceil(x) + 0.99, 2)


def _stack(fees: Optional[FeeAssumptions], extra_rate: float) -> FeeAssumptions:
    """Your fee stack with creator commission either paid on every order or on none."""
    f = fees or DEFAULT_FEES
    if extra_rate:
        return f.with_values(affiliate_rate=extra_rate, affiliate_share=1.0)
    return f.with_values(affiliate_share=0.0)


def price_for_margin(landed: float, margin: float, extra_rate: float = 0.0,
                     fees: Optional[FeeAssumptions] = None,
                     refund_rate: Optional[float] = None) -> float:
    """The lowest price whose CONTRIBUTION margin reaches `margin`: after the referral
    fee, the other-fees buffer and refunds (+ `extra_rate` of price paid to a creator on
    every order). Raises when fees, refunds and margin eat the whole price."""
    return price_for_contribution_margin(landed, margin, _stack(fees, extra_rate),
                                         refund_rate)


def margin_at(price: float, landed: float, extra_rate: float = 0.0,
              fees: Optional[FeeAssumptions] = None,
              refund_rate: Optional[float] = None) -> float:
    """Contribution margin at `price` (same stack as price_for_margin)."""
    if not price:
        return 0.0
    return unit_economics(price, landed, 0.0, _stack(fees, extra_rate),
                          refund_rate).contribution_margin


@dataclass
class PriceAdvice:
    landed: float
    current: Optional[float]
    floor: float               # lowest price that clears MARGIN_FLOOR
    target: float              # price at MARGIN_TARGET
    floor_with_aff: float      # same, with EXAMPLE_COMMISSION paid to creators
    target_with_aff: float
    fees: FeeAssumptions = field(default_factory=FeeAssumptions)
    refund_rate: Optional[float] = None

    @property
    def current_margin(self) -> Optional[float]:
        if not self.current:
            return None
        return margin_at(self.current, self.landed, 0.0, self.fees, self.refund_rate)

    @property
    def notes(self) -> list[str]:
        out = []
        m = self.current_margin
        if self.current is not None and m is not None:
            m_aff = margin_at(self.current, self.landed, EXAMPLE_COMMISSION, self.fees,
                              self.refund_rate)
            verdict = ("below the floor — raise the price or drop the product"
                       if m < MARGIN_FLOOR else "clears the floor")
            out.append(f"At ${self.current:.2f}: {m:.0%} contribution margin ({verdict}); "
                       f"{m_aff:.0%} if you pay creators {EXAMPLE_COMMISSION:.0%}.")
        if self.target > IMPULSE_CEILING:
            out.append(f"The target is above ${IMPULSE_CEILING:.0f}, where impulse "
                       "buying gets harder — the demo has to work harder.")
        rr = DEFAULT_REFUND_RATE if self.refund_rate is None else self.refund_rate
        out.append(f"Margins here are after the {self.fees.referral_rate:.0%} referral fee, "
                   f"a {self.fees.other_fee_rate:.0%} other-fees buffer and {rr:.0%} "
                   "refunds. Replace the estimates with your statement and order data "
                   "(`fees`) as soon as you have them.")
        out.append("No 'was' price you never charged. A fake strikethrough price is "
                   "deceptive pricing.")
        return out


@dataclass
class ListingKit:
    product: models.Product
    titles: list[str]
    selling_points: list[str]
    description: str
    price: Optional[PriceAdvice]
    photos: list[tuple[str, str]]
    you_fill: list[str]
    blockers: list[str] = field(default_factory=list)
    compliance: list[ComplianceReport] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.blockers

    @property
    def flagged(self) -> list[ComplianceReport]:
        return [c for c in self.compliance if not c.ok]

    def render(self) -> str:
        p = self.product
        lines = [f"# Listing kit — {p.name} ({p.id})", ""]
        if self.blockers:
            lines += ["## Don't list yet", ""] + [f"- {b}" for b in self.blockers] + [""]
        lines += ["Fill every [bracket] from the sample in your hands and the "
                  "supplier's spec sheet. Never from a guess.", "",
                  "## Title (pick one)", ""]
        lines += [f"- {t}" for t in self.titles]
        lines += ["", "Put the words a buyer would search for first.", "",
                  "## Selling points", ""]
        lines += [f"- {s}" for s in self.selling_points]
        lines += ["", "## Description", "", self.description, "", "## Price", ""]
        if self.price is None:
            lines += ["No landed cost yet, so no price. Add the supplier's real cost "
                      f"first: `add-supplier {p.id} --cost X --ship-cost Y`.", ""]
        else:
            pr = self.price
            lines += [f"Landed cost ${pr.landed:.2f} · referral fee "
                      f"{pr.fees.referral_rate:.0%} · prices clear the margin after fees "
                      "and refunds", "",
                      f"| | No creator commission | With {EXAMPLE_COMMISSION:.0%} commission |",
                      "|---|---|---|",
                      f"| Floor ({MARGIN_FLOOR:.0%} contribution) | ${pr.floor:.2f} "
                      f"| ${pr.floor_with_aff:.2f} |",
                      f"| Target ({MARGIN_TARGET:.0%} contribution) | ${pr.target:.2f} "
                      f"| ${pr.target_with_aff:.2f} |", ""]
            lines += [f"- {n}" for n in pr.notes] + [""]
        lines += ["## Photos — shoot these on the real sample", ""]
        lines += [f"{i}. **{shot}** — {why}" for i, (shot, why) in enumerate(self.photos, 1)]
        lines += ["", "Listing video: the real demo clip from `production` — it's "
                  "already shot.", "", "## Fields only you can fill", ""]
        lines += [f"- [ ] {f}" for f in self.you_fill]
        if self.flagged:
            lines += ["", "## Compliance flags — rewrite before publishing", ""]
            lines += [f"- {c.summary} → \"{c.text}\"" for c in self.flagged]
        return "\n".join(lines) + "\n"


def _best_landed(db: Database, product_id: str) -> Optional[float]:
    suppliers = db.suppliers_for(product_id)
    if not suppliers:
        return None
    best = rank_suppliers(suppliers)[0].supplier
    landed = best.cost + best.ship_cost
    return landed if landed > 0 else None


def _price_advice(landed: Optional[float], current: Optional[float],
                  fees: Optional[FeeAssumptions] = None,
                  refund_rate: Optional[float] = None) -> Optional[PriceAdvice]:
    if landed is None:
        return None
    f = fees or DEFAULT_FEES

    def price(margin: float, extra: float = 0.0) -> float:
        return _charm(price_for_margin(landed, margin, extra, f, refund_rate))

    return PriceAdvice(
        landed=landed, current=current,
        floor=price(MARGIN_FLOOR), target=price(MARGIN_TARGET),
        floor_with_aff=price(MARGIN_FLOOR, EXAMPLE_COMMISSION),
        target_with_aff=price(MARGIN_TARGET, EXAMPLE_COMMISSION),
        fees=f, refund_rate=refund_rate,
    )


def build_listing(db: Database, product_id: str) -> Optional[ListingKit]:
    product = db.get_product(product_id)
    if product is None:
        return None
    style = style_for(product.category)
    facts = _FACTS.get(style.key, _DEFAULT_FACTS)
    short = product.name.split("(")[0].strip()

    blockers: list[str] = []
    banned, why = is_prohibited(product)
    if banned:
        blockers.append(f"Prohibited or restricted ({why}). TikTok Shop won't allow it.")
    if product.branded:
        blockers.append("Branded. Selling someone else's brand without authorization "
                        "is IP infringement, and the shop gets taken down for it.")
    landed = _best_landed(db, product_id)
    if landed is None:
        blockers.append("No landed cost on file, so no honest price. Get the supplier's "
                        "real cost and shipping first.")
    current, _ = listing_price(db, product_id)
    current = current or None
    refund, _, _ = refund_estimate(db, product)
    price = _price_advice(landed, current, load_fees(db), refund)
    if price and price.current_margin is not None and price.current_margin < MARGIN_FLOOR:
        blockers.append(f"At ${current:.2f} the contribution margin is "
                        f"{price.current_margin:.0%}, under the {MARGIN_FLOOR:.0%} floor. "
                        "Use the floor price or higher.")

    titles = [
        f"{short} — [main feature] — [size or fit]",
        f"{short}, [material], [what's in the box]",
        f"[who it's for] {short} — [the problem it fixes, in 3–4 words]",
    ]
    selling_points = [
        "What it fixes: [the problem, in the buyer's words — read the comments and "
        "reviews on similar products]",
        "How it works: [one sentence, written after using the sample]",
        f"Key spec: [{facts[0]}]",
        "What's in the box: [list every piece]",
        "What it's NOT for: [its real limits — saying them up front prevents returns]",
    ]
    description = (
        f"The {short} — [what it is, in one plain sentence].\n\n"
        "[The problem it fixes, and how — two or three sentences from using the "
        "sample.]\n\n"
        f"Details: [{facts[0]}] · [{facts[1]}] · [{facts[2]}]\n\n"
        "In the box: [list]\n\n"
        "Watch the demo video on this page to see it working on the real product."
    )
    photos: list[tuple[str, str]] = [
        ("Main photo", "the product alone on a plain light background, straight on, "
                       "filling most of the frame, in daylight"),
        ("In use", "hands using it the way the demo shows"),
        ("Scale", "next to something everyone knows — a hand, a phone, a door frame. "
                  "Size surprise is a classic return reason"),
        ("What's in the box", "every piece laid out flat"),
        ("Close-up", "the material and the part that breaks on cheap versions"),
        ("Measurements", "a photo with the dimensions written on, measured by you"),
    ]
    photos += list(_EXTRA_PHOTOS.get(style.key, ()))
    you_fill = [
        "Package weight — weigh the boxed sample",
        "Package size (L × W × H) — measure the box it ships in",
        "Variants — only the colors and sizes you actually stock",
        "Stock per variant",
        "SKU — your own code per variant",
        "Brand — your brand, or 'No brand'. Never someone else's",
        "Seller Center category — the closest match",
        "Delivery window — what your supplier actually hits, not what they advertise",
    ] + [f"{f[0].upper()}{f[1:]}" for f in facts]

    kit = ListingKit(product=product, titles=titles, selling_points=selling_points,
                     description=description, price=price, photos=photos,
                     you_fill=you_fill, blockers=blockers)
    kit.compliance = [review_text(t) for t in titles + selling_points + [description]]
    return kit


def render_setup() -> str:
    lines = ["# Shop setup — one time, and only you can do these", ""]
    lines += [f"{i}. **{step}** — {how}" for i, (step, how) in enumerate(SHOP_SETUP, 1)]
    return "\n".join(lines) + "\n"
