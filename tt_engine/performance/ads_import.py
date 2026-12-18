"""Import ad results from the CSV you export from TikTok Ads Manager: the GMV Max
creative report, or any campaign / ad-group / ad report. You download it; this reads
it. No scraping, no API keys, nothing sent anywhere.

Per row it needs spend plus at least one result (orders or revenue). Everything else
(impressions, clicks, refunds, 2-second views, the video's ID and title) is used when
present. Header names vary between export versions, so columns are matched on a
synonym list; fix any wrong guess with --map "Your Column=field".

Rows land in the same ledger as `log-test`: one row per video per day. Re-importing a
file overwrites those rows instead of double-counting them.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path
from typing import Optional

from ..db import Database, models
from ..feeds.csv_import import _norm, _num, _parse_date

_SYNONYMS: dict[str, list[str]] = {
    "date": ["date", "day", "stat time", "stat_time_day", "time", "report date",
             "by day", "date range", "日期"],
    "creative": ["video id", "creative id", "item id", "item_id", "post id", "ad id",
                 "tiktok post id", "material id", "video_id", "creative_id"],
    "title": ["video title", "title", "creative name", "ad name", "video name",
              "post title", "creative", "material name", "ad_name"],
    "product": ["product id", "product name", "product", "spu id", "product_id"],
    "spend": ["cost", "spend", "total cost", "amount spent", "ad spend", "cost (usd)",
              "spend (usd)", "gmv max cost", "total spend"],
    "impressions": ["impressions", "impression", "impr.", "impr", "product impressions"],
    "clicks": ["clicks", "click", "clicks (destination)", "product clicks",
               "link clicks", "clicks (all)"],
    "orders": ["orders", "sku orders", "orders (sku)", "paid orders", "purchases",
               "complete payment", "total complete payment", "gmv max orders",
               "conversions"],
    "revenue": ["gross revenue", "revenue", "gmv", "gross merchandise value",
                "total complete payment value", "complete payment value",
                "purchase value", "sales", "total revenue", "gmv max gross revenue"],
    "refunds": ["refunds", "refunded orders", "refund orders", "returns",
                "returned orders"],
    "views_2s": ["2-second video views", "2s video views", "video views at 2s",
                 "2-second views", "3-second video views", "3s video views"],
    "roi": ["roi", "roas", "gmv max roi", "return on ad spend", "purchase roas"],
    "ctr": ["ctr", "ctr (destination)", "click-through rate", "ctr (all)", "product ctr"],
}
FIELDS = tuple(_SYNONYMS)
_SUMMED = ("spend", "impressions", "clicks", "orders", "revenue", "refunds", "views_2s")


@dataclass
class AdsImportSummary:
    filename: str
    rows_read: int = 0
    rows_used: int = 0
    ledger_rows: int = 0
    creatives_created: int = 0
    products: set = field(default_factory=set)
    skipped: list[str] = field(default_factory=list)
    column_map: dict[str, str] = field(default_factory=dict)
    spend: float = 0.0
    revenue: float = 0.0
    orders: float = 0.0
    dry_run: bool = False
    notes: list[str] = field(default_factory=list)
    created_ids: set = field(default_factory=set)

    @property
    def summary(self) -> str:
        verb = "would import" if self.dry_run else "imported"
        lines = [f"{self.filename}: {verb} {self.rows_used} of {self.rows_read} row(s) → "
                 f"{self.ledger_rows} video-day row(s) across "
                 f"{len(self.products)} product(s); {self.creatives_created} new video(s)",
                 f"  totals: ${self.spend:,.2f} spend · ${self.revenue:,.2f} revenue · "
                 f"{self.orders:,.0f} orders"]
        if self.column_map:
            mapped = ", ".join(f"{f}←'{h}'" for f, h in sorted(self.column_map.items()))
            lines.append(f"  columns: {mapped}")
        lines += [f"  note: {n}" for n in self.notes]
        lines += [f"  skipped: {r}" for r in self.skipped[:10]]
        if len(self.skipped) > 10:
            lines.append(f"  … and {len(self.skipped) - 10} more skipped")
        return "\n".join(lines)


def _column_map(headers: list[str], overrides: dict[str, str]) -> dict[str, str]:
    normed = {_norm(h): h for h in headers}
    out: dict[str, str] = {}
    for header, fieldname in overrides.items():
        if fieldname not in FIELDS:
            raise ValueError(f"unknown field '{fieldname}' in --map (one of {', '.join(FIELDS)})")
        if _norm(header) not in normed:
            raise ValueError(f"--map column '{header}' isn't in this CSV: {headers}")
        out[fieldname] = normed[_norm(header)]
    taken = set(out.values())
    for fieldname, syns in _SYNONYMS.items():
        if fieldname in out:
            continue
        for syn in syns:
            h = normed.get(syn)
            if h and h not in taken:
                out[fieldname] = h
                taken.add(h)
                break
    return out


def _rate(raw: Optional[str]) -> Optional[float]:
    """'1.25%' or 1.25 → 0.0125; 0.0125 stays."""
    v = _num(raw)
    if v is None:
        return None
    if (raw and "%" in raw) or v > 1.0:
        return v / 100.0
    return v


def _date_of(raw: Optional[str], default: str) -> Optional[str]:
    """Plain dates, or the END of a 'start ~ end' / 'start - end' range."""
    if raw is None or not raw.strip():
        return default
    s = raw.strip()
    for sep in ("~", " to ", " - ", "–"):
        if sep in s:
            s = s.split(sep)[-1].strip()
            break
    return _parse_date(s)


def _slug(text: str, n: int = 24) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", text)[:n] or "X"


def _match_product(value: str, products: list[models.Product]) -> Optional[str]:
    v = value.strip().lower()
    for p in products:
        if p.id.lower() == v or p.name.strip().lower() == v:
            return p.id
    return None


def _creative_for(db: Database, pid: str, key: Optional[str], title: Optional[str],
                  filename: str, dry_run: bool, summary: AdsImportSummary) -> str:
    """Our creative id for a video in the report. Matches one of your creatives by id or
    by the TikTok id stored on it; otherwise registers the video (status 'imported')."""
    if not key and not title:
        cid = f"{pid}-MANUAL"
        if not dry_run and db.get_creative(cid) is None:
            db.upsert_creative(models.Creative(id=cid, product_id=pid, format="Manual",
                                               hook="product-level results",
                                               status="ready"))
        return cid
    key = (key or title or "").strip()
    known = db.creatives_for(pid)
    for c in known:
        if c.id == key or str(c.meta.get("tiktok_id", "")) == key:
            return c.id
    # A title carrying one of your version labels (e.g. "P-X-C03-H2 · fit check") links
    # the video to that brief, so its tags come along and learning needs no retagging.
    hay = f"{title or ''} {key}".upper()
    for c in sorted(known, key=lambda c: len(c.id), reverse=True):
        if c.format != "Manual" and c.id.upper() in hay:
            if not dry_run and key and key != c.id and not c.meta.get("tiktok_id"):
                c.meta = {**c.meta, "tiktok_id": key}
                db.upsert_creative(c)
            return c.id
    cid = f"{pid}-V{_slug(key)}"
    if db.get_creative(cid) is None and cid not in summary.created_ids:
        summary.created_ids.add(cid)
        summary.creatives_created += 1
        if not dry_run:
            db.upsert_creative(models.Creative(
                id=cid, product_id=pid, format="Imported",
                hook=(title or key)[:200], status="imported",
                meta={"tiktok_id": key, "origin": f"import:{filename}",
                      "note": "tag it (style, hook type, angle) so the engine can "
                              "learn what earns orders"},
            ))
    return cid


def import_ads_csv(
    db: Database,
    path: str,
    product_id: Optional[str] = None,
    column_map: Optional[dict[str, str]] = None,
    default_date: Optional[str] = None,
    dry_run: bool = False,
) -> AdsImportSummary:
    p = Path(path)
    summary = AdsImportSummary(filename=p.name, dry_run=dry_run)
    if product_id and db.get_product(product_id) is None:
        raise ValueError(f"product '{product_id}' not found")
    products = db.all_products()
    default = default_date or _date.today().isoformat()

    with p.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError(f"{path}: empty CSV (no header row)")
        cols = _column_map(list(reader.fieldnames), column_map or {})
        summary.column_map = dict(cols)
        if "spend" not in cols:
            raise ValueError(f"no spend/cost column in {reader.fieldnames} — map one with "
                             "--map \"Your Column=spend\"")
        if not {"orders", "revenue", "roi"} & set(cols):
            raise ValueError("no orders, revenue or ROI column — the engine can't judge "
                             "profit without results. Map one with --map")
        if not product_id and "product" not in cols:
            raise ValueError("which product is this report for? Pass --product <id> "
                             "(or export with a product column)")
        if "date" not in cols:
            summary.notes.append(f"no date column — every row is dated {default} "
                                 "(use --date to change it)")
        if "creative" not in cols and "title" not in cols:
            summary.notes.append("no video column — results are kept at product level")

        buckets: dict[tuple[str, str, str], dict] = {}
        for line, row in enumerate(reader, start=2):
            summary.rows_read += 1

            def get(name: str) -> Optional[str]:
                h = cols.get(name)
                return row.get(h) if h else None

            title = (get("title") or "").strip()
            firsts = {title.lower(), (get("date") or "").strip().lower(),
                      (get("creative") or "").strip().lower()}
            if firsts & {"total", "totals", "grand total", "summary"}:
                summary.rows_read -= 1
                continue                                   # export footer rows
            pid = product_id
            if not pid:
                pid = _match_product(get("product") or "", products)
                if not pid:
                    summary.skipped.append(f"line {line}: product '{get('product')}' isn't "
                                           "one of yours (pass --product)")
                    continue
            day = _date_of(get("date"), default)
            if day is None:
                summary.skipped.append(f"line {line}: unreadable date '{get('date')}'")
                continue
            spend = _num(get("spend")) or 0.0
            orders = _num(get("orders"))
            revenue = _num(get("revenue"))
            roi = _num(get("roi"))
            if revenue is None and roi is not None and spend:
                revenue = roi * spend
            if not spend and not orders and not revenue:
                continue                                   # nothing happened that day
            if orders is None and revenue is None:
                summary.skipped.append(f"line {line}: spend but no orders or revenue")
                continue
            impressions = _num(get("impressions"))
            clicks = _num(get("clicks"))
            ctr = _rate(get("ctr"))
            if clicks is None and ctr is not None and impressions:
                clicks = ctr * impressions
            key = (get("creative") or "").strip() or None
            b = buckets.setdefault((pid, key or title, day), {
                "pid": pid, "key": key, "title": title or None, "day": day,
                **{k: None for k in _SUMMED}})
            for k, v in (("spend", spend), ("impressions", impressions), ("clicks", clicks),
                         ("orders", orders), ("revenue", revenue),
                         ("refunds", _num(get("refunds"))),
                         ("views_2s", _num(get("views_2s")))):
                if v is not None:
                    b[k] = (b[k] or 0.0) + v
            summary.rows_used += 1

    for b in buckets.values():
        cid = _creative_for(db, b["pid"], b["key"], b["title"], p.name, dry_run, summary)
        spend = round(b["spend"] or 0.0, 2)
        imps = int(round(b["impressions"] or 0))
        clicks = int(round(b["clicks"])) if b["clicks"] is not None else None
        orders = int(round(b["orders"])) if b["orders"] is not None else None
        revenue = round(b["revenue"], 2) if b["revenue"] is not None else None
        refunds = int(round(b["refunds"])) if b["refunds"] is not None else None
        test = models.Test(
            id=f"{cid}-{b['day']}", creative_id=cid, date=b["day"], spend=spend,
            impressions=imps,
            three_sec_vr=(b["views_2s"] / imps) if b["views_2s"] is not None and imps else None,
            ctr=(clicks / imps) if clicks is not None and imps else None,
            cvr=(orders / clicks) if orders is not None and clicks else None,
            roas=round(revenue / spend, 3) if revenue is not None and spend else None,
            clicks=clicks, orders=orders, revenue=revenue, refunds=refunds,
            source=f"csv:{p.name}",
        )
        if not dry_run:
            db.upsert_test(test)
        summary.ledger_rows += 1
        summary.products.add(b["pid"])
        summary.spend += spend
        summary.revenue += revenue or 0.0
        summary.orders += orders or 0

    if not dry_run:
        db.log_import("ads", p.name, len(summary.products), summary.ledger_rows,
                      len(summary.skipped))
    return summary
