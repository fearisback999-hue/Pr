"""Typed records mirroring the schema. Thin dataclasses — they carry data between
the pipeline stages and in/out of the database."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as _date
from typing import Optional


@dataclass
class Product:
    id: str
    name: str
    category: str
    supplier_ref: Optional[str] = None
    first_seen: str = field(default_factory=lambda: _date.today().isoformat())
    branded: bool = False
    restricted: bool = False
    reviews: list[str] = field(default_factory=list)  # corpus for psychology + return-risk


@dataclass
class DailyMetric:
    product_id: str
    date: str
    units: int
    gmv: float
    price: float
    sellers: int
    promo_videos: int
    ads: int
    avg_ad_age: float


@dataclass
class Score:
    product_id: str
    date: str
    viral_demo: float
    market_demand: float
    competition_timing: float
    economics: float
    content_potential: float
    brand_potential: float
    total: float
    gates_passed: bool
    gate_failures: list[str] = field(default_factory=list)
    window_days: Optional[float] = None


@dataclass
class Supplier:
    ref: str
    product_id: Optional[str] = None
    name: str = ""
    cost: float = 0.0
    ship_cost: float = 0.0
    ship_days: float = 0.0
    moq: int = 1
    us_warehouse: bool = False
    rating: Optional[float] = None
    response_hrs: Optional[float] = None
    quality_notes: str = ""


@dataclass
class Creative:
    id: str
    product_id: str
    format: str
    hook: str
    hook_type: Optional[str] = None
    soul_id: Optional[str] = None
    asset_url: Optional[str] = None
    status: str = "briefed"
    meta: dict = field(default_factory=dict)  # aigc_disclosure, format_tag, job_id…


@dataclass
class Test:
    """One creative's results for one day. Counts (clicks, orders, revenue, refunds)
    are the truth when present; the rates are kept for rows logged before counts
    existed and are turned back into counts for aggregation (clicks ≈ ctr × impressions,
    revenue ≈ roas × spend)."""
    id: str
    creative_id: str
    date: str
    spend: float = 0.0
    impressions: int = 0
    three_sec_vr: Optional[float] = None
    ctr: Optional[float] = None
    atc: Optional[float] = None
    cvr: Optional[float] = None
    roas: Optional[float] = None
    clicks: Optional[int] = None
    orders: Optional[int] = None
    revenue: Optional[float] = None
    refunds: Optional[int] = None
    source: str = "manual"

    @property
    def revenue_value(self) -> Optional[float]:
        if self.revenue is not None:
            return self.revenue
        if self.roas is not None:
            return self.roas * self.spend
        return None

    @property
    def clicks_value(self) -> Optional[float]:
        if self.clicks is not None:
            return float(self.clicks)
        if self.ctr is not None and self.impressions:
            return self.ctr * self.impressions
        return None


@dataclass
class Result:
    product_id: str
    date: str
    net_margin: Optional[float] = None
    refund_rate: Optional[float] = None
    roas: Optional[float] = None
    decision: Optional[str] = None


@dataclass
class Teardown:
    """One competitor ad you studied. Entered by you from what you watched; the engine
    never scrapes or downloads anyone's video."""
    product_id: str
    date: str
    competitor: str = ""
    url: str = ""                 # where you saw it (a note; never fetched)
    format: str = ""              # one of the nine ad styles
    hook_text: str = ""
    hook_type: str = ""
    problem: str = ""
    visual: str = ""              # what makes it visually interesting
    objections: list[str] = field(default_factory=list)   # from its comments
    weaknesses: list[str] = field(default_factory=list)   # what it does poorly
    cta: str = ""
    running_days: Optional[int] = None    # how long it has been running, if you know
    evidence: str = ""            # why you think it works, and where that came from
    notes: str = ""
    id: Optional[int] = None
