"""Contribution profit: the number every decision uses. A product is a winner only when
an order still leaves money after product cost, shipping, fees, commission, discounts,
refunds — and then the ads. These tests pin the math and the money-leak fix."""

import pytest

from tt_engine.db import Database, models
from tt_engine.economics import compute_economics
from tt_engine.economics.contribution import (
    DEFAULT_FEES,
    ESTIMATE,
    MEASURED,
    PUBLISHED,
    YOURS,
    load_fees,
    price_for_contribution_margin,
    reset_fee,
    save_fee,
    unit_economics,
)
from tt_engine.economics.product import (
    breakeven_for,
    listing_price,
    product_economics,
    refund_estimate,
    set_listing_price,
)
from tt_engine.validation import decide, summarize_tests


@pytest.fixture
def db(tmp_path):
    with Database(str(tmp_path / "c.db")) as d:
        yield d


def _product(db, pid="P-1", category="home", cost=12.0, ship=1.2, price=30.0):
    db.upsert_product(models.Product(id=pid, name="Thing", category=category))
    db.upsert_supplier(models.Supplier(ref=f"S-{pid}", product_id=pid, cost=cost,
                                       ship_cost=ship, ship_days=5))
    db.upsert_metric(models.DailyMetric(product_id=pid, date="2026-12-01", units=10,
                                        gmv=10 * price, price=price, sellers=3,
                                        promo_videos=5, ads=2, avg_ad_age=5))


# ── the math ──────────────────────────────────────────────────────────────────
def test_waterfall_adds_up_to_contribution():
    u = unit_economics(30.0, 12.0, 1.2, DEFAULT_FEES.with_values(affiliate_share=0.5,
                                                                discount_rate=0.1), 0.08)
    total = sum(amount for _, amount, _ in u.waterfall()[:-1])
    assert total == pytest.approx(u.contribution, abs=1e-9)
    assert u.waterfall()[-1][1] == pytest.approx(u.contribution)


def test_refund_math_matches_the_rules():
    # Refunded orders: buyer gets the net price back, TikTok keeps 20% of the referral
    # fee (≤ $5), commission is reversed, the landed cost is lost.
    fees = DEFAULT_FEES.with_values(other_fee_rate=0.0, affiliate_share=1.0,
                                    affiliate_rate=0.10)
    u = unit_economics(20.0, 5.0, 1.0, fees, refund_rate=0.10)
    expected = (0.9 * 20 - 0.9 * 1.2 - 0.1 * 0.24 - 0.9 * 2.0 - 6.0)
    assert u.contribution == pytest.approx(expected)


def test_refund_admin_fee_is_capped_at_5_dollars():
    u = unit_economics(1000.0, 100.0, 0.0, DEFAULT_FEES, refund_rate=1.0)
    # 20% of a $60 referral fee would be $12; the cap holds it to $5.
    assert u.refund_cost == pytest.approx(1000.0 + 5.0)


def test_breakeven_is_net_price_over_contribution():
    u = unit_economics(30.0, 12.0, 1.2, refund_rate=0.05)
    assert u.breakeven_roas == pytest.approx(u.net_price / u.contribution)
    assert u.profit_at_roas(u.breakeven_roas) == pytest.approx(0.0, abs=1e-9)
    assert u.target_roas(0.25) > u.breakeven_roas


def test_losing_order_has_no_breakeven():
    u = unit_economics(10.0, 11.0)
    assert u.contribution < 0
    assert u.breakeven_roas == float("inf")


@pytest.mark.parametrize("margin", [0.30, 0.45, 0.60])
@pytest.mark.parametrize("landed", [4.0, 13.5, 30.0])
def test_price_for_margin_round_trips(margin, landed):
    price = price_for_contribution_margin(landed, margin, refund_rate=0.06)
    assert unit_economics(price, landed, refund_rate=0.06).contribution_margin == \
        pytest.approx(margin, abs=1e-6)


# ── THE money leak this fixes ─────────────────────────────────────────────────
def test_breakeven_is_higher_than_the_referral_only_view():
    e = compute_economics(30.0, 12.0, 1.2, return_rate=0.05)
    old_view = e.sell_price / e.gross_profit          # what every kill rule used before
    assert e.breakeven_roas > old_view
    assert e.contribution_margin < e.gross_margin


def test_a_test_above_the_old_breakeven_is_now_called_a_loser():
    """ROAS 2.1 beats the referral-only break-even (2.0) but loses money once refunds
    and the fee buffer are counted (break-even ≈2.31). It must not survive."""
    e = compute_economics(30.0, 12.0, 1.2, return_rate=0.05)
    assert e.sell_price / e.gross_profit < 2.1 < e.breakeven_roas
    tests = [models.Test(id=f"t{i}", creative_id="c", date=f"2026-12-0{i + 1}",
                         spend=30.0, impressions=3000, ctr=0.02, roas=2.1)
             for i in range(3)]
    d = decide(summarize_tests("P", tests), e.breakeven_roas, tests=tests,
               max_cpa=e.contribution)
    assert d.decision == "kill"
    old = decide(summarize_tests("P", tests), e.sell_price / e.gross_profit, tests=tests)
    assert old.decision != "kill"           # the old math would have kept spending


def test_margin_gate_uses_contribution(tmp_path):
    from tt_engine.economics import MARGIN_FLOOR
    # 50% gross margin (clears 45% the old way) but under 45% after fees and refunds.
    e = compute_economics(30.0, 13.2, 0.0, return_rate=0.05)
    assert e.gross_margin >= MARGIN_FLOOR > e.contribution_margin
    assert not e.meets_floor


# ── fee assumptions are yours to set ─────────────────────────────────────────
def test_fees_default_with_sources(db):
    fees = load_fees(db)
    assert fees.referral_rate == 0.06 and fees.source("referral_rate") == PUBLISHED
    assert fees.source("other_fee_rate") == ESTIMATE
    assert "Other platform fees (buffer)" in fees.estimates


def test_save_fee_reads_percents_and_validates(db):
    fees = save_fee(db, "referral_rate", 8)                 # 8 → 8%
    assert fees.referral_rate == pytest.approx(0.08)
    assert fees.source("referral_rate") == YOURS
    fees = save_fee(db, "other_fee_rate", 0.0, source="measured")
    assert fees.other_fee_rate == 0.0 and fees.source("other_fee_rate") == MEASURED
    with pytest.raises(ValueError):
        save_fee(db, "made_up_fee", 1)
    with pytest.raises(ValueError):
        save_fee(db, "affiliate_share", 150)               # 150% of orders
    assert reset_fee(db, "referral_rate").referral_rate == 0.06


def test_product_economics_uses_your_fees_price_and_refunds(db):
    _product(db)
    base = product_economics(db, "P-1")
    assert listing_price(db, "P-1") == (30.0, ESTIMATE)
    save_fee(db, "other_fee_rate", 0)
    assert product_economics(db, "P-1").contribution > base.contribution
    set_listing_price(db, "P-1", 34.99)
    e = product_economics(db, "P-1")
    assert e.sell_price == 34.99 and e.unit.price_source == YOURS
    assert breakeven_for(db, "P-1") == pytest.approx(e.breakeven_roas)


def test_measured_refunds_take_over_from_the_prior(db):
    _product(db)
    db.upsert_creative(models.Creative(id="c1", product_id="P-1", format="x", hook="h"))
    prior, src, _ = refund_estimate(db, db.get_product("P-1"))
    assert src == ESTIMATE
    db.upsert_test(models.Test(id="t1", creative_id="c1", date="2026-12-01", spend=200,
                               orders=40, refunds=8, revenue=1200))
    rate, src, how = refund_estimate(db, db.get_product("P-1"))
    assert src == MEASURED and "8 of 40" in how
    assert rate == pytest.approx((8 + prior * 20) / 60)
    assert product_economics(db, "P-1").unit.refund_rate == pytest.approx(rate)


def test_no_supplier_means_no_breakeven(db):
    db.upsert_product(models.Product(id="P-2", name="Mystery", category="home"))
    db.upsert_metric(models.DailyMetric(product_id="P-2", date="2026-12-01", units=1,
                                        gmv=20, price=20, sellers=1, promo_videos=1,
                                        ads=1, avg_ad_age=1))
    assert not product_economics(db, "P-2").landed_known
    assert breakeven_for(db, "P-2") == float("inf")
