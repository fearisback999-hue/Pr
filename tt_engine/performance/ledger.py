"""The performance ledger: what each product and each video did, in contribution
profit, with a stop / fix / keep-testing / scale call that accounts for sample size.

Nothing here changes a campaign. Every call is a recommendation. Budgets, launches and
pauses stay in your hands in Ads Manager.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as _date, timedelta
from typing import Optional, Sequence

from ..db import Database, models
from ..economics import Economics
from ..economics.product import product_economics
from ..validation import ValidationDecision, decide, summarize_tests

ACTIVE_DAYS = 3            # spend in the last 3 days = an active campaign
MIN_VIDEO_SPEND = 10.0     # below this a video can't make the "best videos" list


@dataclass
class Funnel:
    spend: float = 0.0
    impressions: float = 0.0
    clicks: Optional[float] = None
    orders: Optional[float] = None
    revenue: Optional[float] = None
    refunds: Optional[float] = None
    hook_views: Optional[float] = None      # 2–3 second views

    @classmethod
    def of(cls, tests: Sequence[models.Test]) -> "Funnel":
        f = cls()
        for t in tests:
            f.spend += t.spend
            f.impressions += t.impressions
            clicks = t.clicks_value
            if clicks is not None:
                f.clicks = (f.clicks or 0.0) + clicks
            if t.orders is not None:
                f.orders = (f.orders or 0.0) + t.orders
            rev = t.revenue_value
            if rev is not None:
                f.revenue = (f.revenue or 0.0) + rev
            if t.refunds is not None:
                f.refunds = (f.refunds or 0.0) + t.refunds
            if t.three_sec_vr is not None and t.impressions:
                f.hook_views = (f.hook_views or 0.0) + t.three_sec_vr * t.impressions
        return f

    def plus(self, o: "Funnel") -> "Funnel":
        def add(a, b):
            return b if a is None else a if b is None else a + b
        return Funnel(self.spend + o.spend, self.impressions + o.impressions,
                      add(self.clicks, o.clicks), add(self.orders, o.orders),
                      add(self.revenue, o.revenue), add(self.refunds, o.refunds),
                      add(self.hook_views, o.hook_views))

    @property
    def ctr(self) -> Optional[float]:
        return self.clicks / self.impressions if self.clicks is not None and self.impressions else None

    @property
    def hook_rate(self) -> Optional[float]:
        return (self.hook_views / self.impressions
                if self.hook_views is not None and self.impressions else None)

    @property
    def cvr(self) -> Optional[float]:
        return self.orders / self.clicks if self.orders is not None and self.clicks else None

    @property
    def cpa(self) -> Optional[float]:
        return self.spend / self.orders if self.orders else None

    @property
    def roas(self) -> Optional[float]:
        return self.revenue / self.spend if self.revenue is not None and self.spend else None

    @property
    def aov(self) -> Optional[float]:
        return self.revenue / self.orders if self.revenue is not None and self.orders else None

    @property
    def refund_rate(self) -> Optional[float]:
        return self.refunds / self.orders if self.refunds is not None and self.orders else None


def contribution_of(funnel: Funnel, econ: Optional[Economics]) -> Optional[float]:
    """Contribution profit after ads: revenue × contribution margin − ad spend. None when
    the economics or the revenue are unknown (no landed cost, nothing logged)."""
    if econ is None or not econ.landed_known or funnel.revenue is None:
        return None
    return funnel.revenue * econ.contribution_margin - funnel.spend


@dataclass
class VideoResult:
    creative: models.Creative
    funnel: Funnel
    decision: ValidationDecision
    contribution: Optional[float]

    @property
    def tags(self) -> dict:
        return dict(self.creative.meta.get("tags", {}))

    @property
    def label(self) -> str:
        return self.creative.hook[:60] if self.creative.hook else self.creative.id


@dataclass
class ProductResult:
    product: models.Product
    econ: Optional[Economics]
    funnel: Funnel
    decision: ValidationDecision
    contribution: Optional[float]
    videos: list[VideoResult] = field(default_factory=list)
    last_spend_date: Optional[str] = None

    def active(self, today: Optional[str] = None) -> bool:
        if not self.last_spend_date:
            return False
        today_d = _date.fromisoformat(today) if today else _date.today()
        return (today_d - _date.fromisoformat(self.last_spend_date)) <= timedelta(days=ACTIVE_DAYS)

    @property
    def breakeven(self) -> float:
        return self.econ.breakeven_roas if self.econ else float("inf")


def _decide(pid: str, tests: Sequence[models.Test], econ: Optional[Economics],
            refund_rate: Optional[float] = None) -> ValidationDecision:
    be = econ.breakeven_roas if econ else float("inf")
    max_cpa = econ.contribution if econ and econ.landed_known else None
    return decide(summarize_tests(pid, tests), be, refund_rate=refund_rate,
                  tests=tests, max_cpa=max_cpa)


def product_result(db: Database, product_id: str) -> Optional[ProductResult]:
    product = db.get_product(product_id)
    if product is None:
        return None
    tests = db.tests_for_product(product_id)
    if not tests:
        return None
    econ = product_economics(db, product_id)
    result = db.latest_result(product_id)
    decision = _decide(product_id, tests, econ, result.refund_rate if result else None)
    funnel = Funnel.of(tests)

    by_creative: dict[str, list[models.Test]] = {}
    for t in tests:
        by_creative.setdefault(t.creative_id, []).append(t)
    videos: list[VideoResult] = []
    for cid, rows in by_creative.items():
        creative = db.get_creative(cid)
        if creative is None:
            continue
        vf = Funnel.of(rows)
        videos.append(VideoResult(creative, vf, _decide(cid, rows, econ),
                                  contribution_of(vf, econ)))
    videos.sort(key=lambda v: (v.contribution if v.contribution is not None
                               else -float("inf"), v.funnel.spend), reverse=True)
    spent = [t.date for t in tests if t.spend > 0]
    return ProductResult(product, econ, funnel, decision, contribution_of(funnel, econ),
                         videos, max(spent) if spent else None)


def portfolio(db: Database) -> list[ProductResult]:
    """Every product with logged results, best contribution first."""
    out = [r for p in db.all_products() if (r := product_result(db, p.id)) is not None]
    out.sort(key=lambda r: (r.contribution if r.contribution is not None
                            else -float("inf")), reverse=True)
    return out


@dataclass
class Kpis:
    products_tested: int
    active_campaigns: int
    funnel: Funnel
    contribution: float                  # summed over products whose economics are known
    unknown_economics: int               # products whose contribution can't be computed
    decisions: dict[str, int]
    best_videos: list[tuple[ProductResult, VideoResult]]

    @property
    def refund_rate(self) -> Optional[float]:
        return self.funnel.refund_rate


def kpis(results: Sequence[ProductResult], today: Optional[str] = None,
         top: int = 5) -> Kpis:
    total = Funnel()
    contribution = 0.0
    unknown = 0
    decisions: dict[str, int] = {}
    videos: list[tuple[ProductResult, VideoResult]] = []
    for r in results:
        total = total.plus(r.funnel)
        if r.contribution is None:
            unknown += 1
        else:
            contribution += r.contribution
        decisions[r.decision.decision] = decisions.get(r.decision.decision, 0) + 1
        for v in r.videos:
            if v.contribution is not None and (v.funnel.spend >= MIN_VIDEO_SPEND
                                               or (v.funnel.orders or 0) >= 1):
                videos.append((r, v))
    videos.sort(key=lambda rv: rv[1].contribution, reverse=True)
    return Kpis(
        products_tested=len(results),
        active_campaigns=sum(1 for r in results if r.active(today)),
        funnel=total, contribution=contribution, unknown_economics=unknown,
        decisions=decisions, best_videos=videos[:top],
    )


def _money(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"-${-v:,.2f}" if v < 0 else f"${v:,.2f}"


def _pct(v: Optional[float], digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:.{digits}f}%"


def render_dashboard(results: Sequence[ProductResult], today: Optional[str] = None) -> str:
    if not results:
        return ("No ad results yet. Log a day with `log-test <id> --spend X --revenue Y "
                "--orders N`, or import the creative report you export from Ads Manager "
                "with `import-ads <file.csv> --product <id>`.\n")
    k = kpis(results, today)
    f = k.funnel
    lines = [
        "# Performance — judged on contribution profit, not views",
        "",
        f"Products tested {k.products_tested} · active campaigns {k.active_campaigns}",
        f"Spend {_money(f.spend)} · revenue {_money(f.revenue)} · orders "
        f"{'—' if f.orders is None else f'{f.orders:,.0f}'}",
        f"CTR {_pct(f.ctr, 2)} · conversion {_pct(f.cvr)} · cost per order {_money(f.cpa)} · "
        f"ROAS {'—' if f.roas is None else f'{f.roas:.2f}'} · refunds {_pct(k.refund_rate)}",
        f"Contribution profit {_money(k.contribution)}"
        + (f" (+{k.unknown_economics} product(s) with no landed cost — can't be judged)"
           if k.unknown_economics else ""),
        "",
        "## Products",
        "",
        f"{'product':<22} {'call':<17} {'spend':>9} {'orders':>7} {'ROAS':>5} {'b/e':>5} "
        f"{'profit':>10}",
    ]
    for r in results:
        be = "—" if r.breakeven == float("inf") else f"{r.breakeven:.2f}"
        roas = "—" if r.funnel.roas is None else f"{r.funnel.roas:.2f}"
        orders = "—" if r.funnel.orders is None else f"{r.funnel.orders:,.0f}"
        lines.append(f"{r.product.id[:22]:<22} {r.decision.label[:17]:<17} "
                     f"{_money(r.funnel.spend):>9} {orders:>7} {roas:>5} {be:>5} "
                     f"{_money(r.contribution):>10}")
        lines.append(f"    why: {'; '.join(r.decision.reasons)[:220]}")
    if k.best_videos:
        lines += ["", "## Best videos (by contribution profit)", ""]
        for r, v in k.best_videos:
            orders = "—" if v.funnel.orders is None else f"{v.funnel.orders:,.0f}"
            lines.append(f"- {r.product.id} · {v.label} — {_money(v.contribution)} on "
                         f"{_money(v.funnel.spend)} spend, {orders} orders "
                         f"[{v.decision.label}]")
    lines += ["", "Recommendations only. The engine never changes budgets, campaigns or "
              "listings — you do, in Ads Manager and Seller Center."]
    return "\n".join(lines) + "\n"


def render_videos(r: ProductResult) -> str:
    be = "unknown" if r.breakeven == float("inf") else f"{r.breakeven:.2f}"
    lines = [f"# Videos — {r.product.name} ({r.product.id}) · break-even ROAS {be}", ""]
    for v in r.videos:
        f = v.funnel
        tags = ", ".join(f"{k}={val}" for k, val in sorted(v.tags.items())) or "untagged"
        lines += [
            f"## {v.creative.id} [{v.decision.label}]",
            f"  {v.label}",
            f"  spend {_money(f.spend)} · impressions {f.impressions:,.0f} · CTR {_pct(f.ctr, 2)}"
            f" · hook rate {_pct(f.hook_rate)} · orders "
            f"{'—' if f.orders is None else f'{f.orders:,.0f}'} · cost/order {_money(f.cpa)}"
            f" · ROAS {'—' if f.roas is None else f'{f.roas:.2f}'} · profit "
            f"{_money(v.contribution)}",
            f"  tags: {tags}",
            f"  why: {'; '.join(v.decision.reasons)}",
            "",
        ]
    if any(not v.tags for v in r.videos):
        lines.append("Tag untagged videos (`tag-video <id> --style ... --hook-type ...`) "
                     "so the engine can learn which hooks and formats earn orders.")
    return "\n".join(lines) + "\n"
