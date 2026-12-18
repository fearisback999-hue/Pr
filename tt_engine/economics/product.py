"""One product's money, from what is on file: your saved fee assumptions, your best
supplier quote, your listing price (the market price until you set yours), and your
measured refund rate once orders come in.

Every place that judges a product (scoring, the stop/scale rules, the guide, the auditor,
the dashboard) calls `product_economics`, so they can't disagree about break-even.
"""

from __future__ import annotations

from typing import Optional

from .calculator import Economics, compute_economics, unknown_economics
from .contribution import (
    ESTIMATE,
    MEASURED,
    REFUND_PRIOR_WEIGHT,
    YOURS,
    load_fees,
)


def listing_price(db, product_id: str) -> tuple[Optional[float], str]:
    """(price, source). Your price if you set one, else the latest market price."""
    raw = db.get_setting(f"price.{product_id}", "")
    if raw:
        try:
            return float(raw), YOURS
        except ValueError:
            pass
    metrics = db.metrics_for(product_id)
    if metrics:
        return metrics[-1].price, ESTIMATE
    return None, ""


def set_listing_price(db, product_id: str, price: Optional[float]) -> None:
    """Record the price you actually list at (None clears it)."""
    if price is None:
        db.conn.execute("DELETE FROM store_settings WHERE key=?", (f"price.{product_id}",))
        db.conn.commit()
        return
    if price <= 0:
        raise ValueError("price must be positive")
    db.set_setting(f"price.{product_id}", f"{price:.2f}")


def order_counts(db, product_id: str) -> tuple[int, int]:
    """(orders, refunds) from logged results that carry real counts."""
    orders = refunds = 0
    for t in db.tests_for_product(product_id):
        if t.orders is not None:
            orders += t.orders
            refunds += t.refunds or 0
    return orders, refunds


def refund_estimate(db, product) -> tuple[float, str, str]:
    """(rate, source, how it was worked out).

    Your own orders take over from the category prior as they come in: the prior counts
    as 20 orders, so at 20 real orders the two weigh the same."""
    from ..pipeline import return_rate_for   # lazy: pipeline imports economics
    prior = return_rate_for(product.category, product.reviews)
    orders, refunds = order_counts(db, product.id)
    if orders:
        w = REFUND_PRIOR_WEIGHT
        rate = (refunds + prior * w) / (orders + w)
        source = MEASURED if orders >= w else ESTIMATE
        return rate, source, (f"{refunds} of {orders} orders refunded, blended with the "
                              f"{prior:.0%} {product.category} prior")
    result = db.latest_result(product.id)
    if result is not None and result.refund_rate is not None:
        return result.refund_rate, YOURS, "the refund rate you logged with a result"
    return prior, ESTIMATE, f"{product.category} category prior (no orders yet)"


def product_economics(db, product_id: str, price: Optional[float] = None
                      ) -> Optional[Economics]:
    """Economics for a product on file, or None when there is no price at all."""
    product = db.get_product(product_id)
    if product is None:
        return None
    price_source = ESTIMATE              # a market price until you set your own
    if price is None or db.get_setting(f"price.{product_id}", ""):
        own, src = listing_price(db, product_id)
        if own is not None:
            price, price_source = own, src
    if price is None:
        return None
    rate, source, _ = refund_estimate(db, product)
    suppliers = db.suppliers_for(product_id)
    if not suppliers:
        return unknown_economics(price, return_rate=rate)
    best = min(suppliers, key=lambda s: s.cost + s.ship_cost)
    return compute_economics(price, best.cost, best.ship_cost, return_rate=rate,
                             fees=load_fees(db), refund_source=source,
                             price_source=price_source)


def breakeven_for(db, product_id: str) -> float:
    """The break-even ROAS every stop rule measures against (inf when unknown)."""
    e = product_economics(db, product_id)
    return e.breakeven_roas if e is not None else float("inf")
