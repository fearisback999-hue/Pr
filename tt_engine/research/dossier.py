"""Product dossier: every product judged on the brief's 12 criteria, out of 100, with each
number labeled by where it came from, ranked strongest to weakest.

The 100 points are the engine's existing score regrouped into the 12 criteria, so the
dossier and the board never disagree. Three criteria are checks, not points: shipping,
supplier reliability and compliance. A high score can't buy a product past a 25-day
delivery time or a prohibited category.

Where each number comes from:
  verified   measured (your own orders, ads and refunds), your number (a supplier quote,
             price or flag you entered), TikTok published (the fee table)
  estimate   third-party (market data from research tools: sales, sellers, trends) or
             engine (category priors and heuristics)
  unknown    nothing on file. The dossier says what to get and never fills the gap.

The goal is products worth testing, not products that are merely viral. A product with
strong demand and a failing margin is called out as popular but not profitable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from ..config import CONFIG
from ..db import Database, models
from ..economics.calculator import MARGIN_FLOOR, MARGIN_TARGET
from ..economics.contribution import (
    ESTIMATE,
    MEASURED,
    YOURS,
    load_fees,
    price_for_contribution_margin,
)
from ..economics.product import listing_price, refund_estimate
from ..scoring.subscores import COMPONENT_MAX
from ..sourcing.catalog import is_prohibited
from ..sourcing.supplier import TARGET_SHIP_DAYS, score_supplier

V_MEASURED = "measured"
V_YOURS = "your number"
V_PUBLISHED = "TikTok published"
THIRD_PARTY = "third-party estimate"
ENGINE = "engine estimate"
UNKNOWN = "unknown"
VERIFIED = frozenset({V_MEASURED, V_YOURS, V_PUBLISHED})

MAX_SHIP_DAYS = 10            # beyond this, delivery time is a refund machine
POPULAR_SHARE = 0.70          # demand + momentum at 70%+ of their points = "popular"

# The brief's 12 criteria, each a group of the score's components (category, component).
_CRITERIA: tuple[tuple[int, str, tuple[tuple[str, str], ...]], ...] = (
    (1, "Demand", (("market_demand", "sales_velocity"), ("market_demand", "urgency_repeat"))),
    (2, "Trend momentum", (("market_demand", "wow_acceleration"),
                           ("market_demand", "search_trend"),
                           ("market_demand", "trend_consistency"),
                           ("competition_timing", "category_momentum"))),
    (3, "Competition", (("competition_timing", "saturation_inv"),
                        ("competition_timing", "window_freshness"),
                        ("competition_timing", "differentiation"))),
    (4, "Profit margin", (("economics", "contribution_margin"),
                          ("economics", "breakeven_roas"))),
    (5, "Advertising potential", (("viral_demo", "clarity_3s"),
                                  ("viral_demo", "visible_result"),
                                  ("content_potential", "distinct_angles"),
                                  ("content_potential", "ugc_fit"),
                                  ("content_potential", "ai_video_suitability"))),
    (6, "Viral potential", (("viral_demo", "curiosity"), ("viral_demo", "emotional_reaction"))),
    (7, "Audience", (("brand_potential", "identity_community"),
                     ("brand_potential", "repeat_consumable"),
                     ("brand_potential", "line_extension"))),
    (8, "Pricing", (("economics", "impulse_price_band"),)),
    (9, "Shipping", ()),
    (10, "Supplier reliability", ()),
    (11, "Return risk", (("economics", "return_risk_inv"),)),
    (12, "Compliance", ()),
)
_VERDICT_ORDER = {"TEST": 0, "WATCH": 1, "FIX FIRST": 2, "SKIP": 3, "NO DATA": 4}


@dataclass
class Criterion:
    n: int
    name: str
    points: Optional[float]      # None for a check
    out_of: Optional[float]
    status: str                  # checks: ok | warn | fail | unknown
    evidence: str
    source: str

    @property
    def verified(self) -> bool:
        return self.source in VERIFIED

    @property
    def mark(self) -> str:
        if self.points is not None and self.out_of is not None:
            return f"{self.points:4.1f}/{self.out_of:.0f}"
        return {"ok": "  ok   ", "warn": " check ", "fail": " FAIL  ",
                "unknown": "  ?    "}.get(self.status, "   –   ")   # not scored yet


@dataclass
class Dossier:
    product: models.Product
    score: float
    verdict: str
    verdict_reason: str
    criteria: list[Criterion]
    confidence: str = ""
    demand: str = ""
    competition: str = ""
    margin: str = ""
    price: str = ""
    sourcing: str = ""
    audience: str = ""
    angles: list[str] = field(default_factory=list)
    hooks: list[str] = field(default_factory=list)
    competitors: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    popular_not_profitable: bool = False
    contribution_margin: Optional[float] = None

    @property
    def verified_points(self) -> float:
        return round(sum(c.points or 0 for c in self.criteria if c.verified), 1)

    @property
    def rank_key(self) -> tuple:
        return (_VERDICT_ORDER.get(self.verdict, 9), -self.score, -self.verified_points)

    def row(self, rank: int) -> str:
        cm = f"{self.contribution_margin:.0%}" if self.contribution_margin is not None else "?"
        return (f"{rank:>2}  {self.verdict:<9}  {self.score:5.1f}  {self.verified_points:5.1f}"
                f"  {cm:>4}  {self.product.name[:34]:<34}  {self.verdict_reason}")

    def render(self) -> str:
        p = self.product
        lines = [f"## {p.name} ({p.id}): {self.score:.0f}/100 · {self.verdict}",
                 f"{self.verdict_reason}"]
        if self.confidence:
            lines.append(f"Data quality: {self.confidence}")
        if self.popular_not_profitable:
            lines.append("POPULAR, NOT PROFITABLE: it sells, but at this cost and price it "
                         "doesn't leave enough after fees, commission and refunds. Views "
                         "won't fix the margin.")
        lines += ["", "  #  criterion              points   source                evidence"]
        for c in self.criteria:
            lines.append(f"{c.n:>3}  {c.name:<22} {c.mark:>8}   {c.source:<21} {c.evidence}")
        lines += [
            f"Verified: {self.verified_points:.0f} of {self.score:.0f} points rest on your own "
            "numbers. The rest are estimates.",
            "",
            f"Estimated demand: {self.demand}",
            f"Competition: {self.competition}",
            f"Profit margin: {self.margin}",
            f"Selling price: {self.price}",
            f"Sourcing cost: {self.sourcing}",
            f"Target audience: {self.audience}",
            "Advertising angles: " + ("; ".join(self.angles) if self.angles else
                                      f"none on file (`concepts {p.id} --problem ...`)"),
            "Video hooks to test: " + (" | ".join(f"\"{h}\"" for h in self.hooks)
                                       if self.hooks else "none yet"),
            "Main competitors: " + ("; ".join(self.competitors) if self.competitors else
                                    f"none noted (`teardown {p.id} ...`)"),
            "Risks:" + ("" if self.risks else " none found in the data on file"),
        ]
        lines += [f"  - {r}" for r in self.risks]
        return "\n".join(lines) + "\n"


def _points(breakdown, comps) -> tuple[float, float]:
    """(earned, out of) for a group of components, in final score points."""
    earned = out_of = 0.0
    for cat, comp in comps:
        maxima = COMPONENT_MAX[cat]
        factor = breakdown.weights.get(cat, sum(maxima.values())) / sum(maxima.values())
        earned += breakdown.components.get(cat, {}).get(comp, 0.0) * factor
        out_of += maxima[comp] * factor
    return round(earned, 1), round(out_of, 1)


def _refund_label(source: str) -> str:
    return {MEASURED: V_MEASURED, YOURS: V_YOURS}.get(source, ENGINE)


def build_dossier(db: Database, product_id: str, results=None) -> Optional[Dossier]:
    from ..creative.concept_lab import concept_lab, load_facts
    from ..pipeline import score_stored
    from .teardowns import analyze

    product = db.get_product(product_id)
    if product is None:
        return None
    facts = load_facts(db, product_id)
    intel = analyze(db, product_id, facts)
    sr = score_stored(db, product_id)
    suppliers = db.suppliers_for(product_id)
    best = min(suppliers, key=lambda s: s.cost + s.ship_cost) if suppliers else None
    price, price_src = listing_price(db, product_id)
    rate, rate_src, rate_how = refund_estimate(db, product)

    criteria: list[Criterion] = []
    risks: list[str] = []
    blockers: list[str] = []

    banned, why = is_prohibited(product)
    compliance_fail = banned or product.branded or product.restricted

    if sr is None:
        bd = None
        score = 0.0
    else:
        bd = sr.breakdown
        score = bd.score.total
    m = sr.trigger.momentum if sr else None
    sat = sr.trigger.saturation if sr else None
    econ = sr.economics if sr else None

    def pts(comps):
        return _points(bd, comps) if bd is not None else (None, None)

    for n, name, comps in _CRITERIA:
        earned, out_of = pts(comps) if comps else (None, None)
        if n == 1:
            ev = (f"~{m.velocity_7d:,.0f} units/day market-wide (7-day avg)" if m
                  else "no market data")
            criteria.append(Criterion(n, name, earned, out_of, "", ev,
                                      THIRD_PARTY if m else UNKNOWN))
        elif n == 2:
            ev = (f"{m.wow_growth:+.0%} week over week, steadiness {m.consistency:.0%}; "
                  "search trend is a proxy from sales growth, not Google Trends"
                  if m else "no market data")
            criteria.append(Criterion(n, name, earned, out_of, "", ev,
                                      THIRD_PARTY if m else UNKNOWN))
        elif n == 3:
            ev = (f"saturation {sat.index:.0f}/100, {sat.sellers} sellers, "
                  f"~{sr.trigger.window_days:.0f}-day window" if sat else "no market data")
            criteria.append(Criterion(n, name, earned, out_of, "", ev,
                                      THIRD_PARTY if sat else UNKNOWN))
        elif n == 4:
            if econ is not None and econ.landed_known:
                be = econ.breakeven_roas
                ev = (f"{econ.contribution_margin:.0%} contribution margin, break-even "
                      f"ROAS {be:.2f}" if be != float("inf") else
                      f"{econ.contribution_margin:.0%} contribution margin: loses money "
                      "before ads")
                criteria.append(Criterion(n, name, earned, out_of, "", ev, V_YOURS))
            else:
                criteria.append(Criterion(n, name, earned if bd is not None else None,
                                          out_of, "",
                                          "no supplier quote: 0 points until you add one",
                                          UNKNOWN))
        elif n == 5:
            criteria.append(Criterion(n, name, earned, out_of, "",
                                      f"how well {product.category or 'this'} "
                                      "products demo in 3 seconds, and how many angles "
                                      "they have (category prior)",
                                      ENGINE))
        elif n == 6:
            ev = (f"read from {len(product.reviews)} review(s) you pasted"
                  if product.reviews else "category prior; paste reviews to sharpen it")
            criteria.append(Criterion(n, name, earned, out_of, "", ev, ENGINE))
        elif n == 7:
            if facts.audience:
                criteria.append(Criterion(n, name, earned, out_of, "",
                                          f"\"{facts.audience}\"", V_YOURS))
            else:
                criteria.append(Criterion(n, name, earned, out_of, "",
                                          "category prior; say who it's for with "
                                          f"`concepts {product_id} --audience ...`", ENGINE))
        elif n == 8:
            if price:
                band = "inside" if 15 <= price <= 50 else "outside"
                criteria.append(Criterion(
                    n, name, earned, out_of, "",
                    f"${price:.2f}, {band} the $15–50 impulse band",
                    V_YOURS if price_src == YOURS else THIRD_PARTY))
            else:
                criteria.append(Criterion(n, name, earned, out_of, "", "no price on file",
                                          UNKNOWN))
        elif n == 9:
            if best is None:
                criteria.append(Criterion(n, name, None, None, "unknown",
                                          "no supplier on file", UNKNOWN))
            else:
                d = best.ship_days
                where = "US warehouse" if best.us_warehouse else "ships from overseas"
                status = ("ok" if d <= TARGET_SHIP_DAYS else
                          "warn" if d <= MAX_SHIP_DAYS else "fail")
                criteria.append(Criterion(n, name, None, None, status,
                                          f"{d:.0f}-day delivery, {where}", V_YOURS))
                if status == "fail":
                    blockers.append(f"{d:.0f}-day delivery: find a supplier that ships in "
                                    f"{MAX_SHIP_DAYS} days or less ({TARGET_SHIP_DAYS:.0f} "
                                    "is the target)")
                elif status == "warn":
                    risks.append(f"{d:.0f}-day delivery is over the {TARGET_SHIP_DAYS:.0f}-day "
                                 "target; slow delivery drives cancellations and refunds")
        elif n == 10:
            if best is None:
                criteria.append(Criterion(n, name, None, None, "unknown",
                                          "no supplier on file", UNKNOWN))
            else:
                ss = score_supplier(best)
                sampled = "sample passed" in (best.quality_notes or "").lower()
                known = best.rating is not None and best.response_hrs is not None
                status = ("ok" if ss.total >= 70 and sampled else
                          "unknown" if not known and not sampled else "warn")
                bits = [f"supplier score {ss.total:.0f}/100"]
                if not known:
                    bits.append("rating or response time not entered")
                bits.append("sample passed" if sampled else "no sample checked yet")
                criteria.append(Criterion(n, name, None, None, status, "; ".join(bits),
                                          V_YOURS))
                if not sampled:
                    risks.append("Order a sample before testing: check quality, real "
                                 "delivery time and what's in the box.")
        elif n == 11:
            criteria.append(Criterion(n, name, earned, out_of, "",
                                      f"{rate:.0%} expected refund rate ({rate_how})",
                                      _refund_label(rate_src)))
        elif n == 12:
            if compliance_fail:
                reason = (why if banned else "branded / trademarked" if product.branded
                          else "restricted category")
                criteria.append(Criterion(n, name, None, None, "fail", reason, V_YOURS))
            else:
                criteria.append(Criterion(
                    n, name, None, None, "ok",
                    "not branded, not restricted, no prohibited keywords. Confirm the "
                    "category in Seller Center before listing", V_YOURS))

    # Verdict.
    gate_failures = list(bd.score.gate_failures) if bd is not None else []
    margin_known = econ is not None and econ.landed_known
    if sr is None:
        verdict, reason = "NO DATA", ("No market data yet: import a research-tool export "
                                      "(`import-csv`) or log daily numbers (`add-metric`).")
    elif compliance_fail:
        verdict, reason = "SKIP", f"Not sellable: {criteria[-1].evidence}."
    elif any("saturated" in g for g in gate_failures):
        verdict, reason = "SKIP", "Crowded: " + next(g for g in gate_failures if "saturated" in g)
    elif any("return-risk" in g for g in gate_failures):
        verdict, reason = "SKIP", "Refund risk: " + next(g for g in gate_failures
                                                         if "return-risk" in g)
    elif not margin_known:
        verdict, reason = "FIX FIRST", ("Get a real supplier quote (`add-supplier`); profit "
                                        "can't be judged without one.")
    elif econ.contribution_margin < MARGIN_FLOOR:
        verdict, reason = "FIX FIRST", (f"Contribution margin {econ.contribution_margin:.0%} "
                                        f"is under the {MARGIN_FLOOR:.0%} floor: a cheaper "
                                        "supplier or a higher price.")
    elif blockers:
        verdict, reason = "FIX FIRST", blockers[0] + "."
    elif score >= CONFIG.score_threshold:
        verdict, reason = "TEST", "Clears every gate and the score bar: worth a small test."
    else:
        verdict, reason = "WATCH", (f"{CONFIG.score_threshold - score:.0f} points short of "
                                    "the test bar. Keep logging market data.")

    for g in gate_failures:
        if g not in reason:
            risks.insert(0, g[0].upper() + g[1:])
    risks += [b[0].upper() + b[1:] for b in blockers if b + "." != reason]

    dem = next(c for c in criteria if c.n == 1)
    mom = next(c for c in criteria if c.n == 2)
    popular = (bd is not None and dem.out_of and mom.out_of
               and (dem.points + mom.points) >= POPULAR_SHARE * (dem.out_of + mom.out_of)
               and margin_known and econ.contribution_margin < MARGIN_FLOOR)

    d = Dossier(product=product, score=score, verdict=verdict, verdict_reason=reason,
                criteria=criteria, popular_not_profitable=bool(popular),
                contribution_margin=econ.contribution_margin if margin_known else None)
    if sr is not None:
        d.confidence = sr.confidence.summary
        metrics = db.metrics_for(product_id)[-7:]
        gmv = sum(x.gmv for x in metrics) / len(metrics) if metrics else 0.0
        d.demand = (f"~{m.velocity_7d:,.0f} units/day and ~${gmv:,.0f}/day GMV across the "
                    "market, 7-day average (third-party estimate from your imported data)")
        level = ("low" if sat.index < 35 else "moderate" if sat.index < 65 else "high")
        d.competition = (f"{level}: saturation {sat.index:.0f}/100 with {sat.sellers} "
                         f"sellers, {sat.promo_videos} promo videos and {sat.ads} ads "
                         "(third-party estimate)")
    else:
        d.demand = "unknown: no market data on file"
        d.competition = "unknown: no market data on file"
    if margin_known:
        d.margin = (f"{econ.contribution_margin:.0%} contribution margin at "
                    f"${econ.sell_price:.2f}: ${econ.contribution:.2f} per order before ads "
                    "(your supplier quote; fees per your fee settings; refunds "
                    f"{_refund_label(rate_src)})")
    else:
        d.margin = "unknown: no supplier quote on file"
    if price:
        own = "your price" if price_src == YOURS else "market price (third-party estimate)"
        d.price = f"${price:.2f}, {own}"
        if best is not None:
            landed = best.cost + best.ship_cost
            fees = load_fees(db)
            try:
                floor = price_for_contribution_margin(landed, MARGIN_FLOOR, fees, rate)
                target = price_for_contribution_margin(landed, MARGIN_TARGET, fees, rate)
                d.price += (f". At least ${floor:.2f} for a {MARGIN_FLOOR:.0%} contribution "
                            f"margin; ${target:.2f} for {MARGIN_TARGET:.0%}")
            except ValueError:
                d.price += ". No price reaches the margin floor with these fees"
    else:
        d.price = "unknown: no price on file"
    if best is not None:
        d.sourcing = (f"${best.cost + best.ship_cost:.2f} landed (${best.cost:.2f} + "
                      f"${best.ship_cost:.2f} shipping) from {best.name or best.ref}; your "
                      "supplier quote")
    else:
        d.sourcing = f"unknown: get a quote and enter it (`add-supplier {product_id}`)"
    d.audience = (f"{facts.audience} (your number)" if facts.audience else
                  f"unknown: who buys it? Read the comments on competitor videos, then "
                  f"`concepts {product_id} --audience ...`")

    if facts.problem:
        d.angles.append(f"the problem: \"{facts.problem}\" (yours)")
    d.angles += [f"benefit: \"{b}\" (yours)" for b in facts.benefits[:3]]
    for prob, c in intel.problems[:2]:
        if not facts.problem or prob.lower() != facts.problem.lower():
            d.angles.append(f"\"{prob}\" (in {c} competitor ad(s))")
    if not compliance_fail:
        try:
            cs = concept_lab(db, product_id, n=1, results=results)
            d.hooks = [h.text for c in cs.concepts for h in c.hooks]
        except ValueError:
            d.hooks = []
    d.competitors = [f"{who} ({c} ad(s) noted)" for who, c in intel.competitors[:5]]
    if sat is not None:
        d.competitors.append(f"{sat.sellers} sellers in market data (third-party)")
    if intel.objections:
        risks.append("Buyer objections on competitor ads: "
                     + "; ".join(o for o, _ in intel.objections[:3]))
    if rate >= 0.06 and not any("return-risk" in g for g in gate_failures):
        risks.append(f"Expected refund rate {rate:.0%}: answer the common objections in the "
                     "ad and the listing")
    if product.category.lower() in ("beauty", "wellness", "supplement", "skincare"):
        risks.append("Outcome and health claims are off-limits in the ads; show texture, "
                     "routine and ingredients only")
    if sr is not None:
        risks += [f"Data: {r}" for r in sr.confidence.reasons[:2]]
    d.risks = risks
    return d


def all_dossiers(db: Database, top: Optional[int] = None) -> list[Dossier]:
    from ..performance.ledger import portfolio
    results = portfolio(db)
    out = [d for p in db.all_products()
           if (d := build_dossier(db, p.id, results=results)) is not None]
    out.sort(key=lambda d: d.rank_key)
    return out[:top] if top else out


def render_ranking(dossiers: Sequence[Dossier], detail: bool = True) -> str:
    if not dossiers:
        return "No products yet. `paste` or `import-csv` a few first.\n"
    lines = [
        "# Product research: strongest to weakest",
        "",
        "Score: the engine's 100 points regrouped into the brief's 12 criteria. "
        "Verified: the points resting on your own numbers (quotes, prices, measured "
        "results). Market data from research tools is a third-party estimate. CM: "
        "contribution margin after fees, commission and refunds, before ads.",
        "",
        " #  verdict    score  verif    CM  product                             why",
    ]
    lines += [d.row(i) for i, d in enumerate(dossiers, start=1)]
    lines.append("")
    if detail:
        for d in dossiers:
            lines.append(d.render())
    return "\n".join(lines)
