"""Small-sample statistics for ad decisions, stdlib only.

Two questions come up again and again with small ad budgets:

  1. "Is this product (or video) buying orders cheaply enough to make money?"
     Orders arrive roughly like a Poisson process per dollar spent, so the order rate
     λ (orders per $) gets a Gamma posterior. Profit needs λ × contribution > 1, i.e.
     λ > 1 / max_cpa. We report P(λ > 1/max_cpa), the probability it beats break-even.

  2. "Which hook / format / angle actually works?" A rate (CTR, conversion) gets a Beta
     posterior, shrunk toward the overall average so a video with 300 impressions can't
     top the board on luck.

Priors are weak on purpose: one order's worth (Gamma) and a few hundred impressions'
worth (Beta). Real data overwhelms them quickly; with no data they say "don't know".
"""

from __future__ import annotations

import math
from dataclasses import dataclass


def _reg_lower_gamma(a: float, x: float) -> float:
    """Regularized lower incomplete gamma P(a, x) (series / continued fraction)."""
    if x <= 0:
        return 0.0
    log_pre = -x + a * math.log(x) - math.lgamma(a)
    if x < a + 1.0:
        term = total = 1.0 / a
        ap = a
        for _ in range(1000):
            ap += 1.0
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-14:
                break
        return min(1.0, total * math.exp(log_pre))
    # Lentz continued fraction for Q(a, x).
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return max(0.0, 1.0 - math.exp(log_pre) * h)


def gamma_sf(x: float, shape: float, rate: float) -> float:
    """P(X > x) for X ~ Gamma(shape, rate)."""
    if x <= 0:
        return 1.0
    return 1.0 - _reg_lower_gamma(shape, rate * x)


@dataclass
class ProfitOdds:
    orders: float
    spend: float
    max_cpa: float
    probability: float        # P(true cost per order < max_cpa)
    expected_cpa: float       # posterior mean cost per order

    @property
    def percent(self) -> str:
        p = self.probability * 100
        return ">99%" if p > 99 else "<1%" if p < 1 else f"{p:.0f}%"

    @property
    def line(self) -> str:
        unit = "order" if self.orders == 1 else "orders"
        return (f"{self.percent} chance the cost per order beats "
                f"${self.max_cpa:.2f} ({self.orders:g} {unit} on ${self.spend:.0f})")


def profit_odds(orders: float, spend: float, max_cpa: float) -> ProfitOdds:
    """Probability that the true cost per order is below `max_cpa` (the contribution
    per order), given `orders` bought with `spend`. Prior: Gamma(1, max_cpa), i.e. one
    order's worth of belief centred on break-even."""
    if max_cpa <= 0:
        return ProfitOdds(orders, spend, max_cpa, 0.0, float("inf"))
    shape = 1.0 + max(orders, 0.0)
    rate = max_cpa + max(spend, 0.0)
    p = gamma_sf(1.0 / max_cpa, shape, rate)
    return ProfitOdds(orders, spend, max_cpa, p, rate / shape)


@dataclass
class RateEstimate:
    successes: float
    trials: float
    mean: float               # shrunk estimate
    low: float                # ~90% interval
    high: float

    @property
    def enough(self) -> bool:
        return self.trials >= 1


def shrunk_rate(successes: float, trials: float, prior_rate: float,
                prior_weight: float) -> RateEstimate:
    """Beta posterior mean with a normal-approx 90% interval. `prior_weight` is how many
    trials' worth the prior counts for."""
    prior_rate = min(max(prior_rate, 1e-6), 1 - 1e-6)
    a = prior_rate * prior_weight + max(successes, 0.0)
    b = (1 - prior_rate) * prior_weight + max(trials - successes, 0.0)
    n = a + b
    mean = a / n
    sd = math.sqrt(mean * (1 - mean) / (n + 1))
    return RateEstimate(successes, trials, mean, max(0.0, mean - 1.645 * sd),
                        min(1.0, mean + 1.645 * sd))
