"""Kalodata adapter: not connected.

Kalodata sells API access on its Enterprise plan (its "Open Center"). The endpoint
paths, field names and usage terms come with that contract and aren't public, so this
adapter doesn't guess them: an invented URL would fail at best and, at worst, return
something the engine would mistake for real data. It refuses with instructions instead.

What works today: export from the Kalodata web app and `import-csv` the file. The CSV
importer already maps Kalodata's export columns (feeds/csv_import.py).

To wire it once you have API access: map each product's daily series onto
models.DailyMetric(units, gmv, price, sellers, promo_videos, ads, avg_ad_age), wrap it in
FeedRecord, and keep the "third-party estimate" label. Kalodata's numbers are modelled
estimates, not TikTok's own figures.
"""

from __future__ import annotations

from typing import Optional

from ..config import CONFIG
from .base import DataFeed, FeedNotConnected, FeedRecord, csv_fallback


class KalodataFeed(DataFeed):
    name = "kalodata"

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key if api_key is not None else CONFIG.kalodata_api_key

    def fetch(self, lookback_days: int = 35, limit: Optional[int] = None) -> list[FeedRecord]:
        first = ("KALODATA_API_KEY is set, but the Kalodata API adapter isn't written: its "
                 "endpoints come with the Enterprise / Open Center contract and the engine "
                 "won't guess them." if self.api_key else
                 "The Kalodata feed isn't connected: API access needs Kalodata's "
                 "Enterprise plan (Open Center), and no KALODATA_API_KEY is set.")
        raise FeedNotConnected(f"{first} {csv_fallback('Kalodata', 'kalodata')}")
