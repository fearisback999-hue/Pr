"""The test plan and the stop / fix / keep-testing / scale rules.

Every rule is judged against CONTRIBUTION profit (fees, commission, discounts and
refunds included; see economics/contribution.py), never against views or raw ROAS.

Results are aggregated from counts: clicks ÷ impressions, revenue ÷ spend, orders ÷
clicks. Rows logged before counts existed are turned back into counts (clicks ≈ CTR ×
impressions, revenue ≈ ROAS × spend), so a $2 day can no longer weigh as much as a $40
day the way an average of daily rates did.

STOP (any one):
  • the odds that the cost per order beats break-even fall below 5% (needs order counts;
    with zero orders that happens at about 2× your max cost per order)
  • 48 hours straight below break-even AND below break-even overall
  • ROAS below break-even and not improving after meaningful spend (rows without counts)
  • refunds above 10%, or comments dominated by quality complaints
  • every order loses money before ads (contribution ≤ 0)

FIX (a named problem, no stop yet): weak hook (CTR < 1%), weak offer or listing (few
clickers buy), thin margin over break-even, refunds 5–10%, fatigue after a good run.

SCALE (all together): enough orders (10+), ≥80% odds of beating break-even, ROAS at
least 15% over break-even, refunds ≤3%, one clearly better creative, nothing to fix.
Scaling is a recommendation for YOU to act on. The engine never changes a budget.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as _date
from typing import Optional, Sequence

from ..db import models
from ..detection._stats import slope
from .bayes import ProfitOdds, profit_odds

# Starting thresholds. Recalibrate against your own outcomes.
KILL_CTR = 0.01          # ~1%: below this the hook isn't stopping the scroll
SCALE_CTR = 0.015        # ~1.5%
MIN_CVR = 0.01           # fewer than 1 in 100 clickers buying = offer/listing problem
KILL_REFUND = 0.05       # above this: fix before spending more (listing accuracy, QC)
STOP_REFUND = 0.10       # above this: stop (same line as the return-risk gate)
SCALE_REFUND = 0.03      # low and stable
MEANINGFUL_SPEND = 50.0  # per product before ROAS-only calls mean anything
KILL_HOURS = 48.0        # 48h straight below break-even (and below it overall) = stop
MIN_IMPRESSIONS = 2000   # before CTR says anything
MIN_CLICKS = 100         # before conversion rate says anything
MIN_CREATIVE_IMPRESSIONS = 1000   # before one video's CTR can make it "the winner"
STOP_ODDS = 0.05         # < 5% chance of beating break-even cost per order → stop
SCALE_ODDS = 0.80        # ≥ 80% chance, with enough orders → scale candidate
MIN_ORDERS_TO_SCALE = 10
SCALE_ROOM = 1.15        # ROAS must clear break-even by 15% before scaling

WEEK_PLAN = {
    1: ("Research & selection — score products, keep only those whose contribution "
        "margin clears the floor, order samples, confirm the fulfillment route."),
    2: ("Creative production — 10–20 labeled concepts per product (AI hook + your "
        "real demo + AI CTA), listing and offer set up, AIGC labels on."),
    3: ("Testing — one GMV Max campaign per product with a target ROI at or above "
        "break-even; log daily results (or import the creative report)."),
    4: ("Decide — stop losers, fix the weakest funnel step, scale only what has "
        "orders AND contribution profit. You approve every budget change."),
}


@dataclass
class TestSummary:
    product_id: str
    spend: float
    impressions: int
    avg_three_sec_vr: Optional[float]
    avg_ctr: Optional[float]          # Σclicks ÷ Σimpressions
    ctr_trend: float                  # slope of daily CTR (improving if > 0)
    avg_atc: Optional[float]
    avg_roas: Optional[float]         # Σrevenue ÷ Σspend
    roas_trend: float
    best_creative_ctr: Optional[float]
    has_clear_winner: bool
    clicks: Optional[float] = None    # counted or reconstructed from CTR
    orders: Optional[int] = None      # only when real counts were logged
    revenue: Optional[float] = None
    refunds: Optional[int] = None
    best_creative: Optional[str] = None
    days: int = 0

    @property
    def counted(self) -> bool:
        return self.orders is not None

    @property
    def cvr(self) -> Optional[float]:
        if self.orders is None or not self.clicks:
            return None
        return self.orders / self.clicks

    @property
    def cpa(self) -> Optional[float]:
        if not self.orders:
            return None
        return self.spend / self.orders

    @property
    def aov(self) -> Optional[float]:
        if not self.orders or self.revenue is None:
            return None
        return self.revenue / self.orders

    @property
    def refund_rate(self) -> Optional[float]:
        if not self.orders or self.refunds is None:
            return None
        return self.refunds / self.orders


@dataclass
class ValidationDecision:
    product_id: str
    decision: str                     # "kill" | "fix" | "watch" | "scale"
    reasons: list[str] = field(default_factory=list)
    summary: TestSummary = None        # type: ignore[assignment]
    odds: Optional[ProfitOdds] = None
    fixes: list[str] = field(default_factory=list)

    LABELS = {"kill": "STOP", "fix": "FIX", "watch": "KEEP TESTING",
              "scale": "SCALE (your call)"}

    @property
    def label(self) -> str:
        return self.LABELS.get(self.decision, self.decision.upper())

    @property
    def headline(self) -> str:
        return f"[{self.decision.upper()}] {self.product_id}: " + "; ".join(self.reasons)


def _ratio(num: float, den: float) -> Optional[float]:
    return num / den if den > 0 else None


def summarize_tests(product_id: str, tests: Sequence[models.Test]) -> TestSummary:
    tests = sorted(tests, key=lambda t: t.date)
    spend = sum(t.spend for t in tests)
    impressions = sum(t.impressions for t in tests)

    clicked = [t for t in tests if t.clicks_value is not None and t.impressions > 0]
    clicks = sum(t.clicks_value for t in clicked) if clicked else None
    ctr_imps = sum(t.impressions for t in clicked)
    earning = [t for t in tests if t.revenue_value is not None and t.spend > 0]
    revenue = sum(t.revenue_value for t in earning) if earning else None
    rev_spend = sum(t.spend for t in earning)
    counted = [t for t in tests if t.orders is not None]
    orders = sum(t.orders for t in counted) if counted else None
    refunded = [t for t in counted if t.refunds is not None]
    refunds = sum(t.refunds for t in refunded) if refunded else None

    def weighted(attr: str) -> Optional[float]:
        rows = [t for t in tests if getattr(t, attr) is not None and t.impressions > 0]
        imps = sum(t.impressions for t in rows)
        if imps:
            return sum(getattr(t, attr) * t.impressions for t in rows) / imps
        vals = [getattr(t, attr) for t in tests if getattr(t, attr) is not None]
        return sum(vals) / len(vals) if vals else None

    # Daily series for trends (aggregate each day first).
    days: dict[str, list[float]] = {}
    for t in tests:
        d = days.setdefault(t.date, [0.0, 0.0, 0.0, 0.0])  # imps, clicks, spend, revenue
        if t.clicks_value is not None and t.impressions > 0:
            d[0] += t.impressions
            d[1] += t.clicks_value
        if t.revenue_value is not None and t.spend > 0:
            d[2] += t.spend
            d[3] += t.revenue_value
    ordered = [days[k] for k in sorted(days)]
    daily_ctr = [c / i for i, c, _, _ in ordered if i > 0]
    daily_roas = [r / s for _, _, s, r in ordered if s > 0]

    best, best_id, winner = _winner(tests, counted=bool(counted))
    avg_ctr = _ratio(clicks or 0.0, ctr_imps) if clicked else weighted("ctr")
    return TestSummary(
        product_id=product_id, spend=spend, impressions=impressions,
        avg_three_sec_vr=weighted("three_sec_vr"),
        avg_ctr=avg_ctr,
        ctr_trend=slope(daily_ctr) if len(daily_ctr) >= 2 else 0.0,
        avg_atc=weighted("atc"),
        avg_roas=_ratio(revenue or 0.0, rev_spend) if earning else None,
        roas_trend=slope(daily_roas) if len(daily_roas) >= 2 else 0.0,
        best_creative_ctr=best, has_clear_winner=winner,
        clicks=clicks, orders=orders, revenue=revenue, refunds=refunds,
        best_creative=best_id, days=len(days),
    )


def _winner(tests: Sequence[models.Test], counted: bool
            ) -> tuple[Optional[float], Optional[str], bool]:
    """(best creative CTR, its id, is there a clear winner).

    With order counts, the winner is judged on orders per dollar (profit), not CTR: a
    video that gets clicks but no orders is not a winner. Without counts, CTR is all
    there is. Either way a creative needs a real sample before it can win."""
    per: dict[str, list[float]] = {}   # id -> imps, clicks, spend, orders
    for t in tests:
        row = per.setdefault(t.creative_id, [0.0, 0.0, 0.0, 0.0])
        if t.clicks_value is not None and t.impressions > 0:
            row[0] += t.impressions
            row[1] += t.clicks_value
        row[2] += t.spend
        row[3] += t.orders or 0
    ctrs = {cid: c / i for cid, (i, c, _, _) in per.items() if i > 0}
    best_ctr = max(ctrs.values()) if ctrs else None
    best_ctr_id = max(ctrs, key=ctrs.get) if ctrs else None

    if counted:
        total_spend = sum(r[2] for r in per.values())
        total_orders = sum(r[3] for r in per.values())
        rates = {cid: o / s for cid, (_, _, s, o) in per.items() if s > 0 and o >= 3}
        if not rates or not total_spend or not total_orders:
            return best_ctr, best_ctr_id, False
        top = max(rates, key=rates.get)
        overall = total_orders / total_spend
        clear = ((len(per) >= 2 and rates[top] >= overall * 1.3)
                 or (len(per) == 1 and per[top][3] >= MIN_ORDERS_TO_SCALE))
        return ctrs.get(top, best_ctr), top, clear

    sampled = {cid: v for cid, v in ctrs.items() if per[cid][0] >= MIN_CREATIVE_IMPRESSIONS}
    if not sampled:
        return best_ctr, best_ctr_id, False
    top = max(sampled, key=sampled.get)
    field_avg = sum(sampled.values()) / len(sampled)
    clear = sampled[top] >= max(SCALE_CTR, field_avg * 1.3)
    return sampled[top], top, clear


def hours_below_breakeven(
    tests: Sequence[models.Test], breakeven_roas: float,
) -> tuple[float, str]:
    """The 48-hour timer, with the math shown. Aggregate spend-weighted ROAS per calendar
    day; find the trailing run of consecutive days below break-even ending at the latest
    day. Each observed day counts as 24h, so 2 consecutive bad days = 48h. Returns
    (hours, detail) — hours is 0 when the latest day is at/above break-even."""
    if breakeven_roas == float("inf"):
        return 0.0, "break-even undefined (no profitable unit economics to beat)"
    by_day: dict[str, tuple[float, float]] = {}  # date -> (spend, revenue)
    for t in tests:
        rev = t.revenue_value
        if rev is None or t.spend <= 0:
            continue
        sp, total = by_day.get(t.date, (0.0, 0.0))
        by_day[t.date] = (sp + t.spend, total + rev)
    if not by_day:
        return 0.0, "no spend logged yet"

    days = sorted(by_day)
    daily_roas = {d: (rev / sp if sp else 0.0) for d, (sp, rev) in by_day.items()}
    if daily_roas[days[-1]] >= breakeven_roas:
        return 0.0, f"latest day ROAS {daily_roas[days[-1]]:.2f} ≥ break-even {breakeven_roas:.2f}"

    # Walk backward through strictly consecutive calendar days below break-even.
    run = [days[-1]]
    for d in reversed(days[:-1]):
        prev = _date.fromisoformat(run[0])
        if (prev - _date.fromisoformat(d)).days != 1 or daily_roas[d] >= breakeven_roas:
            break
        run.insert(0, d)
    hours = 24.0 * len(run)
    trail = ", ".join(f"{d}: {daily_roas[d]:.2f}" for d in run)
    return hours, (f"{len(run)} consecutive day(s) below break-even {breakeven_roas:.2f} "
                   f"({trail}) = {hours:.0f}h")


def decide(
    summary: TestSummary,
    breakeven_roas: float,
    refund_rate: Optional[float] = None,
    sentiment_complaints: bool = False,
    tests: Optional[Sequence[models.Test]] = None,
    max_cpa: Optional[float] = None,
) -> ValidationDecision:
    """`breakeven_roas` and `max_cpa` come from the contribution model (max_cpa is the
    contribution per order). When max_cpa is missing it is derived from the average
    order value once there are orders. `refund_rate` falls back to the refunds logged
    with the results."""
    pid = summary.product_id
    known = breakeven_roas != float("inf")
    if max_cpa is None and known and summary.aov:
        max_cpa = summary.aov / breakeven_roas
    if refund_rate is None and summary.refund_rate is not None and (summary.orders or 0) >= 10:
        refund_rate = summary.refund_rate

    kill: list[str] = []
    fixes: list[str] = []
    odds: Optional[ProfitOdds] = None

    if not known:
        if max_cpa is not None and max_cpa <= 0:
            kill.append("every order loses money before ads (contribution ≤ 0) — raise "
                        "the price or cut the landed cost; no ad can fix this")
    elif summary.counted and max_cpa and max_cpa > 0:
        odds = profit_odds(summary.orders or 0, summary.spend, max_cpa)
        if odds.probability < STOP_ODDS and summary.spend >= max_cpa:
            kill.append(f"{odds.line} — under {STOP_ODDS:.0%}, stop")

    # The timer needs meaningful spend: two $10 days say little. The odds check above
    # is sample-size aware by construction, so it may fire earlier.
    if known and tests is not None and summary.spend >= MEANINGFUL_SPEND:
        hours, detail = hours_below_breakeven(tests, breakeven_roas)
        if hours >= KILL_HOURS:
            if summary.avg_roas is not None and summary.avg_roas < breakeven_roas:
                kill.append(f"below break-even ROAS for {hours:.0f}h ≥ {KILL_HOURS:.0f}h "
                            f"and below it overall — {detail}")
            else:
                fixes.append(f"fatigue: the last {hours:.0f}h ran below break-even after a "
                             "profitable run — rotate in new hooks, don't raise budget")

    if (known and not summary.counted and summary.spend >= MEANINGFUL_SPEND
            and summary.avg_roas is not None and summary.avg_roas < breakeven_roas
            and summary.roas_trend <= 0):
        kill.append(f"ROAS {summary.avg_roas:.2f} below break-even {breakeven_roas:.2f}, "
                    "flat/declining")
    if refund_rate is not None and refund_rate > STOP_REFUND:
        kill.append(f"refunds {refund_rate*100:.0f}% > {STOP_REFUND*100:.0f}%")
    elif refund_rate is not None and refund_rate > KILL_REFUND:
        fixes.append(f"refunds {refund_rate*100:.0f}% > {KILL_REFUND*100:.0f}% — check the "
                     "listing matches the product and the supplier's quality before "
                     "spending more")
    if sentiment_complaints:
        kill.append("comment sentiment dominated by quality/expectation complaints")
    if kill:
        return ValidationDecision(pid, "kill", kill, summary, odds, fixes)

    # ── what to fix (funnel, in order) ─────────────────────────────────────────
    if (summary.avg_ctr is not None and summary.impressions >= MIN_IMPRESSIONS
            and summary.avg_ctr < KILL_CTR):
        trend = "and not improving" if summary.ctr_trend <= 0 else "though improving"
        fixes.append(f"hook: CTR {summary.avg_ctr*100:.2f}% < {KILL_CTR*100:.0f}% over "
                     f"{summary.impressions:,} impressions {trend} — the first 1–3 seconds "
                     "aren't stopping the scroll; test new hooks on the same demo")
    cvr = summary.cvr
    if cvr is not None and (summary.clicks or 0) >= MIN_CLICKS and cvr < MIN_CVR:
        fixes.append(f"offer/listing: {cvr*100:.1f}% of {summary.clicks:,.0f} clickers "
                     "bought — check price vs. value, photos, reviews, shipping time and "
                     "the offer (a bundle)")
    if known and summary.avg_roas is not None:
        roas = summary.avg_roas
        if summary.counted and odds and roas < breakeven_roas:
            fixes.append(f"below break-even so far (ROAS {roas:.2f} vs {breakeven_roas:.2f}) "
                          f"but not conclusive ({odds.line}) — keep the budget flat and "
                          "fix the weakest step above")
        elif (breakeven_roas <= roas <= breakeven_roas * SCALE_ROOM
              and summary.spend >= MEANINGFUL_SPEND):
            fixes.append(f"thin: ROAS {roas:.2f} is within 15% of break-even "
                         f"{breakeven_roas:.2f} — raise order value (bundle) or cut landed "
                         "cost before scaling")

    if summary.spend < MEANINGFUL_SPEND and not (summary.counted and odds):
        reasons = [f"only ${summary.spend:.0f} spent (< ${MEANINGFUL_SPEND:.0f}) — keep testing"]
        if not known:
            reasons.append("break-even unknown (no landed cost or no contribution) — "
                           "profit can't be judged yet")
        return ValidationDecision(pid, "watch", reasons, summary, odds, fixes)

    # ── scale (all together) ──────────────────────────────────────────────────
    refunds_ok = refund_rate is None or refund_rate <= SCALE_REFUND
    room = (known and summary.avg_roas is not None
            and summary.avg_roas > breakeven_roas * SCALE_ROOM)
    if summary.counted:
        evidence = bool(odds and odds.probability >= SCALE_ODDS
                        and (summary.orders or 0) >= MIN_ORDERS_TO_SCALE)
    else:
        evidence = summary.avg_ctr is not None and summary.avg_ctr >= SCALE_CTR
    if room and evidence and refunds_ok and summary.has_clear_winner and not fixes:
        why = (f"{odds.line}, ROAS {summary.avg_roas:.2f} vs break-even "
               f"{breakeven_roas:.2f}" if odds else
               f"CTR {summary.avg_ctr*100:.2f}% ≥ {SCALE_CTR*100:.1f}%, ROAS "
               f"{summary.avg_roas:.2f} > break-even with room")
        return ValidationDecision(
            pid, "scale",
            [why + ", refunds stable, clear winner — raise budget ≤20% a day yourself; "
             "the engine never changes budgets"], summary, odds, fixes)

    if fixes:
        return ValidationDecision(pid, "fix", fixes, summary, odds, fixes)

    reasons: list[str] = []
    if not known:
        reasons.append("break-even unknown (no landed cost or no contribution) — "
                       "profit can't be judged yet")
    if summary.counted and (summary.orders or 0) < MIN_ORDERS_TO_SCALE:
        reasons.append(f"{summary.orders or 0} orders so far — need {MIN_ORDERS_TO_SCALE}+ "
                       "before scaling")
    elif odds and odds.probability < SCALE_ODDS:
        reasons.append(f"{odds.line} — need {SCALE_ODDS:.0%}")
    if summary.avg_ctr is not None and summary.avg_ctr < SCALE_CTR and not summary.counted:
        reasons.append(f"CTR {summary.avg_ctr*100:.2f}% not yet at scale bar")
    if known and summary.avg_roas is not None and summary.avg_roas <= breakeven_roas * SCALE_ROOM:
        reasons.append("ROAS not yet comfortably above break-even")
    if not summary.has_clear_winner:
        reasons.append("no clearly outperforming creative yet")
    return ValidationDecision(pid, "watch", reasons or ["mixed signals"], summary, odds, fixes)
