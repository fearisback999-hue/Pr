"""Learn which creative choices earn orders, from your own results only.

Every video carries tags: style, hook type, angle, presenter, benefit. For each tag
value the engine pools the results of the videos that carry it and asks:

  • does it stop the scroll?       CTR, pulled toward your overall CTR
  • does it buy orders cheaply?    orders per $100, pulled toward your overall rate
  • does it make money?            contribution profit per $100 of ad spend

The pulling-toward-average (shrinkage) is the honest part. A hook used once that got 2
orders on $15 does not get to beat a hook with 40 orders on $400. Small samples sit
near the average and are shown with their sample size. With no data the engine says
"not tested yet" instead of guessing.

Views are tracked but never rank anything: a format with 100,000 views and no profit is
not a winner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from ..db import Database, models
from ..validation import shrunk_rate
from .ledger import Funnel, ProductResult, portfolio

# The vocabulary. Free text is allowed for angle and benefit; the rest are fixed so
# results pool instead of scattering across spellings.
STYLES: dict[str, str] = {
    "ugc_demo": "UGC-style demo: a person using it, phone-shot, talking to camera",
    "problem_solution": "Problem → solution: open on the frustration, solve it on camera",
    "demo": "Pure product demo: hands and product, no talking head",
    "storytelling": "Storytelling: a short real moment where the product matters",
    "educational": "Educational: '3 things to know' / how it works / how to use it",
    "before_after": "Before/after: only when the change is real and filmed both times",
    "unboxing": "Unboxing: first open, what's in the box, first use",
    "comparison": "Comparison: the usual way (or a generic) vs this, side by side",
    "trend": "Trend-inspired: a current format or sound, product as the payoff",
}
HOOK_TYPES: dict[str, str] = {
    "problem": "names the frustration in the first second",
    "curiosity": "opens a question the video answers",
    "result": "shows the end result first, then how",
    "demo_first": "starts mid-action on the product, no intro",
    "question": "asks the viewer something they'd answer yes to",
    "contrarian": "pushes against a common belief (only if true)",
    "pov": "POV framing of a real situation",
    "price": "leads with the honest price or value",
    "story": "starts a tiny story",
}
PRESENTERS: dict[str, str] = {
    "ai_avatar": "AI presenter (labeled) for hook/CTA; real footage for the demo",
    "real_person": "you or a real creator on camera",
    "hands_only": "hands and product only",
    "voiceover": "voiceover over product footage",
    "text_only": "on-screen text over product footage",
}
TAG_KEYS = ("style", "hook_type", "angle", "presenter", "benefit")
_FIXED = {"style": STYLES, "hook_type": HOOK_TYPES, "presenter": PRESENTERS}

CTR_PRIOR_IMPRESSIONS = 2000.0   # the overall CTR counts as this many impressions
SPEND_PRIOR = 150.0              # the overall return counts as this much spend
SOLID_SPEND = 200.0              # labels: thin < $50 ≤ some < $200 ≤ solid


def normalize_tags(tags: dict) -> dict:
    """Lower-case, check the fixed vocabularies, drop empties. Raises on a bad value."""
    out: dict[str, str] = {}
    for key, raw in tags.items():
        if raw is None or str(raw).strip() == "":
            continue
        if key not in TAG_KEYS:
            raise ValueError(f"unknown tag '{key}' — one of {', '.join(TAG_KEYS)}")
        value = str(raw).strip().lower().replace(" ", "_").replace("-", "_") \
            if key in _FIXED else str(raw).strip()
        if key in _FIXED and value not in _FIXED[key]:
            raise ValueError(f"{key} '{raw}' — one of {', '.join(_FIXED[key])}")
        out[key] = value
    return out


def tag_creative(db: Database, creative_id: str, **tags) -> models.Creative:
    creative = db.get_creative(creative_id)
    if creative is None:
        raise ValueError(f"no video '{creative_id}'")
    merged = dict(creative.meta.get("tags", {}))
    merged.update(normalize_tags(tags))
    creative.meta = {**creative.meta, "tags": merged}
    db.upsert_creative(creative)
    return creative


@dataclass
class AttributeStat:
    key: str
    value: str
    videos: int
    funnel: Funnel
    contribution_before_ads: Optional[float]   # Σ revenue × contribution margin
    ctr: Optional[float] = None                # shrunk
    orders_per_100: Optional[float] = None     # shrunk
    profit_per_100: Optional[float] = None     # shrunk contribution after ads per $100

    @property
    def evidence(self) -> str:
        s = self.funnel.spend
        return "solid" if s >= SOLID_SPEND else "some" if s >= 50 else "thin"

    @property
    def raw_profit_per_100(self) -> Optional[float]:
        if self.contribution_before_ads is None or not self.funnel.spend:
            return None
        return 100 * (self.contribution_before_ads / self.funnel.spend - 1.0)

    @property
    def line(self) -> str:
        parts = [f"{self.videos} video(s), ${self.funnel.spend:,.0f} spend ({self.evidence})"]
        if self.profit_per_100 is not None:
            raw = self.raw_profit_per_100
            actual = f" (actual {raw:+,.0f})" if raw is not None else ""
            parts.append(f"profit {self.profit_per_100:+,.0f} per $100{actual}")
        if self.orders_per_100 is not None:
            parts.append(f"{self.orders_per_100:.1f} orders per $100")
        if self.ctr is not None:
            parts.append(f"CTR {self.ctr * 100:.2f}%")
        return f"{self.key}={self.value}: " + " · ".join(parts)


@dataclass
class Learnings:
    stats: dict[str, list[AttributeStat]] = field(default_factory=dict)  # key → best first
    videos_tagged: int = 0
    videos_untagged: int = 0
    overall: Optional[Funnel] = None

    def best(self, key: str) -> Optional[AttributeStat]:
        rows = [s for s in self.stats.get(key, []) if s.evidence != "thin"]
        return rows[0] if rows else None

    def score(self, key: str, value: str) -> Optional[float]:
        """Shrunk profit per $100 (or orders per $100 when profit is unknown)."""
        for s in self.stats.get(key, []):
            if s.value == value:
                return s.profit_per_100 if s.profit_per_100 is not None else s.orders_per_100
        return None

    def render(self) -> str:
        if not any(self.stats.values()):
            return ("Nothing to learn from yet: no tagged videos with results. Tag videos "
                    "(`tag-video`) or generate them from `concepts --save` (already "
                    "tagged), then log or import results.\n")
        lines = ["# What earns orders — your data only, small samples pulled to the "
                 "average", ""]
        for key in TAG_KEYS:
            rows = self.stats.get(key)
            if not rows:
                continue
            lines.append(f"## {key.replace('_', ' ')}")
            lines += [f"- {s.line}" for s in rows]
            lines.append("")
        if self.videos_untagged:
            lines.append(f"{self.videos_untagged} video(s) with results have no tags and "
                         "can't teach anything yet.")
        lines.append("Ranked on profit per $100 of ad spend, never on views.")
        return "\n".join(lines) + "\n"


def learn(db: Database, product_id: Optional[str] = None,
          results: Optional[Sequence[ProductResult]] = None) -> Learnings:
    results = list(results) if results is not None else portfolio(db)
    if product_id:
        results = [r for r in results if r.product.id == product_id]
    pooled: dict[tuple[str, str], list] = {}
    overall = Funnel()
    overall_contrib = 0.0
    contrib_known = True
    tagged = untagged = 0
    for r in results:
        cm = r.econ.contribution_margin if r.econ and r.econ.landed_known else None
        for v in r.videos:
            f = v.funnel
            if not f.spend and not f.impressions:
                continue
            overall = overall.plus(f)
            before_ads = (f.revenue * cm) if (cm is not None and f.revenue is not None) else None
            if before_ads is None:
                contrib_known = False
            else:
                overall_contrib += before_ads
            if not v.tags:
                untagged += 1
                continue
            tagged += 1
            for key, value in v.tags.items():
                if key not in TAG_KEYS:
                    continue
                slot = pooled.setdefault((key, value), [0, Funnel(), 0.0, True])
                slot[0] += 1
                slot[1] = slot[1].plus(f)
                if before_ads is None:
                    slot[3] = False
                else:
                    slot[2] += before_ads

    base_ctr = overall.ctr or 0.01
    base_orders = (overall.orders / overall.spend) if overall.orders is not None and overall.spend else None
    base_return = (overall_contrib / overall.spend) if contrib_known and overall.spend else None

    stats: dict[str, list[AttributeStat]] = {}
    for (key, value), (n, f, before_ads, known) in pooled.items():
        st = AttributeStat(key, value, n, f, before_ads if known else None)
        if f.clicks is not None and f.impressions:
            st.ctr = shrunk_rate(f.clicks, f.impressions, base_ctr, CTR_PRIOR_IMPRESSIONS).mean
        if base_orders is not None and f.orders is not None:
            st.orders_per_100 = 100 * (f.orders + base_orders * SPEND_PRIOR) / (f.spend + SPEND_PRIOR)
        if base_return is not None and known:
            shrunk = (before_ads + base_return * SPEND_PRIOR) / (f.spend + SPEND_PRIOR)
            st.profit_per_100 = 100 * (shrunk - 1.0)
        stats.setdefault(key, []).append(st)
    for key, rows in stats.items():
        rows.sort(key=lambda s: (s.profit_per_100 if s.profit_per_100 is not None
                                 else (s.orders_per_100 if s.orders_per_100 is not None
                                       else (s.ctr or 0) * 100),
                                 s.funnel.spend), reverse=True)
    return Learnings(stats, tagged, untagged, overall)
