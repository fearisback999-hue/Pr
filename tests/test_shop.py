"""Make the shop: the listing kit drafts everything that goes into a TikTok Shop listing
without inventing a fact, prices off the real landed cost, and refuses to call a
product ready when it can't be listed honestly. Opening the shop stays the operator's."""

import pytest

from tt_engine.db import Database, models
from tt_engine.economics.calculator import MARGIN_FLOOR, MARGIN_TARGET
from tt_engine.shop import (
    SHOP_SETUP,
    _charm,
    build_listing,
    margin_at,
    price_for_margin,
    render_setup,
)


@pytest.fixture
def db(tmp_path):
    with Database(str(tmp_path / "shop.db")) as d:
        yield d


def _add(db, pid="P-BAR", name="Doorway Pull-Up Bar", category="fitness",
         cost=9.0, ship=4.5, price=None, branded=False):
    db.upsert_product(models.Product(id=pid, name=name, category=category,
                                     branded=branded))
    if cost is not None:
        db.upsert_supplier(models.Supplier(ref=f"S-{pid}", product_id=pid, name="Acme",
                                           cost=cost, ship_cost=ship, ship_days=4))
    if price is not None:
        db.upsert_metric(models.DailyMetric(product_id=pid, date="2026-12-01", units=0,
                                            gmv=0, price=price, sellers=0,
                                            promo_videos=0, ads=0, avg_ad_age=0))


# ── price math ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("landed", [3.0, 13.5, 27.0])
@pytest.mark.parametrize("margin", [MARGIN_FLOOR, MARGIN_TARGET])
def test_price_for_margin_hits_the_margin_exactly(landed, margin):
    assert margin_at(price_for_margin(landed, margin), landed) == pytest.approx(margin)


@pytest.mark.parametrize("x", [17.3, 17.99, 17.995, 18.0, 0.4])
def test_charm_rounds_up_never_down(x):
    c = _charm(x)
    assert c >= x and round(c % 1, 2) == 0.99


def test_charmed_floor_still_clears_the_floor(db):
    _add(db)
    pr = build_listing(db, "P-BAR").price
    assert margin_at(pr.floor, pr.landed) >= MARGIN_FLOOR
    assert margin_at(pr.target, pr.landed) >= MARGIN_TARGET


def test_impossible_margin_raises_instead_of_pricing():
    with pytest.raises(ValueError):
        price_for_margin(10.0, 0.80, extra_rate=0.20)


# ── honesty: never invent, never call it ready when it isn't ────────────────────
def test_no_landed_cost_means_no_price_and_a_blocker(db):
    _add(db, cost=None)
    kit = build_listing(db, "P-BAR")
    assert kit.price is None
    assert not kit.ready
    assert "No landed cost" in kit.blockers[0]
    assert "No landed cost yet" in kit.render()


def test_price_under_the_floor_blocks(db):
    _add(db, price=19.99)           # landed 13.50 → ~26% margin
    kit = build_listing(db, "P-BAR")
    assert not kit.ready
    assert any("under the 45% floor" in b for b in kit.blockers)


def test_branded_and_prohibited_block(db):
    _add(db, pid="P-NIKE", name="Nike Running Socks", category="apparel", branded=True)
    _add(db, pid="P-VAPE", name="Disposable Vape Pen", category="vape")
    assert any("IP infringement" in b for b in build_listing(db, "P-NIKE").blockers)
    assert any("Prohibited" in b for b in build_listing(db, "P-VAPE").blockers)


def test_a_clean_product_is_ready(db):
    _add(db, price=34.99)   # clears the 45% floor after fees AND refunds
    assert build_listing(db, "P-BAR").ready


def test_facts_are_brackets_never_guesses(db):
    _add(db)
    kit = build_listing(db, "P-BAR")
    assert all("[" in t for t in kit.titles)
    assert "[" in kit.description
    # The engine doesn't know the bar's weight or size — the operator measures it.
    assert any("weigh the boxed sample" in f for f in kit.you_fill)
    assert any("measure the box" in f for f in kit.you_fill)


def test_toys_ask_for_the_childrens_product_certificate(db):
    _add(db, pid="P-TOY", name="Magnetic Building Tiles", category="toys")
    assert any("Children's Product Certificate" in f
               for f in build_listing(db, "P-TOY").you_fill)


@pytest.mark.parametrize("category", ["apparel", "electronics", "beauty", "pet", "home",
                                      "hobby", "accessories", "toys", "wellness", ""])
def test_kit_copy_passes_compliance_in_every_category(db, category):
    _add(db, pid=f"P-{category or 'x'}", category=category)
    kit = build_listing(db, f"P-{category or 'x'}")
    assert not kit.flagged, [c.summary for c in kit.flagged]


def test_no_fake_reference_price(db):
    _add(db, price=34.99)   # clears the 45% floor after fees AND refunds
    assert "fake strikethrough price" in build_listing(db, "P-BAR").render()


# ── setup + web ─────────────────────────────────────────────────────────────────
def test_setup_starts_with_the_application_only_you_can_submit():
    first_step, how = SHOP_SETUP[0]
    assert "Apply" in first_step and "EIN" in how
    assert "only you can do these" in render_setup()


def test_shop_page_and_nav(db):
    from tt_engine.web.render import _NAV
    from tt_engine.web.server import page_product, page_shop
    assert ("Shop", "/shop") in _NAV
    assert "No products yet" in page_shop(db)
    _add(db, price=34.99)   # clears the 45% floor after fees AND refunds
    assert "ready to list" in page_shop(db)
    kit_html = page_shop(db, "P-BAR")
    assert "Floor 45%" in kit_html and "<pre>" in kit_html  # copy-ready
    assert page_shop(db, "nope") is None
    assert "/shop?id=P-BAR" in page_product(db, "P-BAR")
