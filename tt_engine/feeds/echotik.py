"""EchoTik adapter: not connected.

EchoTik sells a metered API (a yearly Pro plan with a monthly call quota). Its endpoint
paths and field names come with that plan, so this adapter doesn't guess them: an
invented URL would fail at best and, at worst, return something the engine would mistake
for real data. It refuses with instructions instead.

What works today: export from the EchoTik web app and `import-csv` the file.

Used as a second source, it can cross-confirm a Kalodata trend before you trust it. Map
its series onto models.DailyMetric exactly as described in kalodata.py, and keep the
"third-party estimate" label.
"""

from __future__ import annotations

from typing import Optional

from ..config import CONFIG
from .base import DataFeed, FeedNotConnected, FeedRecord, csv_fallback


class EchoTikFeed(DataFeed):
    name = "echotik"

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key if api_key is not None else CONFIG.echotik_api_key

    def fetch(self, lookback_days: int = 35, limit: Optional[int] = None) -> list[FeedRecord]:
        first = ("ECHOTIK_API_KEY is set, but the EchoTik API adapter isn't written: its "
                 "endpoints come with the paid API plan and the engine won't guess them."
                 if self.api_key else
                 "The EchoTik feed isn't connected: API access needs EchoTik's paid API "
                 "plan, and no ECHOTIK_API_KEY is set.")
        raise FeedNotConnected(f"{first} {csv_fallback('EchoTik')}")
