"""Part 9 — the validation framework. Watch the funnel in order (hook → click → order →
refund) and judge every product and video on contribution profit, with sample sizes
taken into account. Thresholds are starting heuristics; recalibrate with your results."""

from .bayes import ProfitOdds, RateEstimate, profit_odds, shrunk_rate
from .framework import (
    KILL_CTR,
    KILL_HOURS,
    KILL_REFUND,
    MIN_ORDERS_TO_SCALE,
    SCALE_CTR,
    STOP_REFUND,
    WEEK_PLAN,
    TestSummary,
    ValidationDecision,
    decide,
    hours_below_breakeven,
    summarize_tests,
)

__all__ = [
    "ValidationDecision", "TestSummary", "summarize_tests", "decide",
    "hours_below_breakeven", "WEEK_PLAN", "KILL_CTR", "SCALE_CTR", "KILL_REFUND",
    "KILL_HOURS", "STOP_REFUND", "MIN_ORDERS_TO_SCALE", "ProfitOdds", "RateEstimate",
    "profit_odds", "shrunk_rate",
]
