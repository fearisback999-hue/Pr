"""Performance: import the Ads Manager export, judge every product and video on
contribution profit with sample sizes respected, and learn which creative choices earn
orders. Nothing here may change a campaign."""

import pytest

from tt_engine.db import Database, models
from tt_engine.performance.ads_import import import_ads_csv
from tt_engine.performance.learning import learn, normalize_tags, tag_creative
from tt_engine.performance.ledger import (
    contribution_of,
    kpis,
    portfolio,
    product_result,
    render_dashboard,
)
from tt_engine.validation import decide, profit_odds, summarize_tests

CSV = """Date,Video ID,Video title,Cost,Impressions,Clicks,SKU orders,Gross revenue,CTR
2026-12-10,7301,P-1-C01-H1 fit check,25.00,4100,62,2,69.98,1.51%
2026-12-10,7302,unboxing first look,18.50,3000,21,0,0,0.70%
2026-12-11,7301,P-1-C01-H1 fit check,30.00,5200,80,3,104.97,1.54%
2026-12-11,7302,unboxing first look,22.00,3600,25,1,34.99,0.69%
2026-12-12,7303,"comparison, cheap vs this","$41.00","6,100",120,4,"$139.96",1.97%
Total,,,136.50,22000,308,10,349.90,1.40%
"""


@pytest.fixture
def db(tmp_path):
    with Database(str(tmp_path / "perf.db")) as d:
        d.upsert_product(models.Product(id="P-1", name="Guitar Strap", category="hobby"))
        d.upsert_supplier(models.Supplier(ref="S1", product_id="P-1", cost=9.0,
                                          ship_cost=2.0, ship_days=5))
        d.upsert_metric(models.DailyMetric(product_id="P-1", date="2026-12-01", units=5,
                                           gmv=175, price=34.99, sellers=4,
                                           promo_videos=8, ads=3, avg_ad_age=6))
        d.upsert_creative(models.Creative(
            id="P-1-C01-H1", product_id="P-1", format="ugc_demo", hook="fit check",
            status="briefed", meta={"tags": {"style": "ugc_demo", "hook_type": "curiosity"}}))
        yield d


@pytest.fixture
def csv_file(tmp_path):
    p = tmp_path / "gmv_max_creative.csv"
    p.write_text(CSV)
    return p


# ── import ────────────────────────────────────────────────────────────────────
def test_import_maps_columns_and_totals(db, csv_file):
    s = import_ads_csv(db, str(csv_file), product_id="P-1")
    assert s.column_map["spend"] == "Cost" and s.column_map["orders"] == "SKU orders"
    assert s.rows_read == 5 and s.rows_used == 5      # the Total footer is ignored
    assert s.spend == pytest.approx(136.50) and s.orders == 10
    assert s.revenue == pytest.approx(349.90)
    tests = db.tests_for_product("P-1")
    assert len(tests) == 5 and all(t.source == "csv:gmv_max_creative.csv" for t in tests)


def test_reimport_overwrites_instead_of_double_counting(db, csv_file):
    import_ads_csv(db, str(csv_file), product_id="P-1")
    import_ads_csv(db, str(csv_file), product_id="P-1")
    assert sum(t.spend for t in db.tests_for_product("P-1")) == pytest.approx(136.50)


def test_dry_run_writes_nothing(db, csv_file):
    s = import_ads_csv(db, str(csv_file), product_id="P-1", dry_run=True)
    assert s.ledger_rows == 5 and s.creatives_created == 2
    assert db.tests_for_product("P-1") == []


def test_version_label_in_title_links_to_the_brief(db, csv_file):
    import_ads_csv(db, str(csv_file), product_id="P-1")
    brief = db.get_creative("P-1-C01-H1")
    assert brief.meta["tiktok_id"] == "7301"              # remembered for next time
    assert {t.creative_id for t in db.tests_for_product("P-1")} >= {"P-1-C01-H1"}
    imported = db.get_creative("P-1-V7302")
    assert imported.status == "imported" and imported.hook == "unboxing first look"


def test_revenue_from_roi_and_percent_ctr(db, tmp_path):
    p = tmp_path / "roi.csv"
    p.write_text("Day,Ad name,Spend,Impressions,CTR,Orders,ROI\n"
                 "2026-12-01,Ad A,20,2000,1.5%,2,3.0\n")
    import_ads_csv(db, str(p), product_id="P-1")
    t = db.tests_for_product("P-1")[0]
    assert t.revenue == pytest.approx(60.0)
    assert t.clicks == 30 and t.ctr == pytest.approx(0.015)


def test_product_column_routes_rows(db, tmp_path):
    p = tmp_path / "multi.csv"
    p.write_text("Date,Product name,Cost,Orders,Revenue\n"
                 "2026-12-01,Guitar Strap,10,1,34.99\n"
                 "2026-12-01,Not Ours,10,1,20\n")
    s = import_ads_csv(db, str(p))
    assert s.rows_used == 1 and "isn't one of yours" in s.skipped[0]


def test_import_refuses_without_spend_or_results(db, tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("Date,Impressions\n2026-12-01,100\n")
    with pytest.raises(ValueError, match="spend"):
        import_ads_csv(db, str(p), product_id="P-1")
    p.write_text("Date,Cost,Impressions\n2026-12-01,5,100\n")
    with pytest.raises(ValueError, match="orders, revenue or ROI"):
        import_ads_csv(db, str(p), product_id="P-1")


# ── aggregation is weighted (sums, not averages of daily rates) ───────────────
def test_roas_is_total_revenue_over_total_spend():
    tests = [models.Test(id="a", creative_id="c", date="2026-12-01", spend=2, roas=10.0),
             models.Test(id="b", creative_id="c", date="2026-12-02", spend=98, roas=1.0)]
    s = summarize_tests("P", tests)
    assert s.avg_roas == pytest.approx((20 + 98) / 100)   # not (10 + 1) / 2 = 5.5


def test_ctr_is_total_clicks_over_total_impressions():
    tests = [models.Test(id="a", creative_id="c", date="2026-12-01", impressions=100,
                         clicks=10),
             models.Test(id="b", creative_id="c", date="2026-12-02", impressions=9900,
                         clicks=99)]
    assert summarize_tests("P", tests).avg_ctr == pytest.approx(109 / 10000)


# ── sample-size-aware decisions ──────────────────────────────────────────────
def _counted(spend, orders, revenue, days=3, creative="c"):
    per = [(spend / days, orders // days + (1 if i < orders % days else 0)) for i in range(days)]
    out = []
    for i, (sp, o) in enumerate(per):
        rev = revenue * (o / orders) if orders else 0.0
        out.append(models.Test(id=f"{creative}{i}", creative_id=creative,
                               date=f"2026-12-{i + 1:02d}", spend=sp, impressions=3000,
                               clicks=60, orders=o, revenue=rev))
    return out


def test_zero_orders_stops_at_about_twice_max_cpa():
    # $12 max cost per order: $20 with no orders is still plausible luck, $30 isn't.
    early = _counted(20, 0, 0)
    d = decide(summarize_tests("P", early), breakeven_roas=2.5, tests=early, max_cpa=12.0)
    assert d.decision != "kill"
    late = _counted(30, 0, 0)
    d = decide(summarize_tests("P", late), breakeven_roas=2.5, tests=late, max_cpa=12.0)
    assert d.decision == "kill" and "chance the cost per order beats" in d.reasons[0]


def test_odds_match_the_closed_form_for_zero_orders():
    import math
    assert profit_odds(0, 24, 12).probability == pytest.approx(math.exp(-3))


def test_scale_needs_ten_orders_and_strong_odds():
    few = _counted(60, 6, 6 * 35.0)
    d = decide(summarize_tests("P", few), breakeven_roas=1.8, tests=few, max_cpa=19.0)
    assert d.decision != "scale"
    many = (_counted(150, 15, 15 * 35.0, creative="a")
            + _counted(150, 6, 6 * 35.0, creative="b"))
    s = summarize_tests("P", many)
    assert s.has_clear_winner and s.best_creative == "a"     # judged on orders per $
    d = decide(s, breakeven_roas=1.8, tests=many, max_cpa=19.0)
    assert d.decision == "scale"
    assert "never changes budgets" in d.reasons[0]


def test_clicks_without_orders_is_an_offer_problem():
    tests = [models.Test(id=f"t{i}", creative_id="c", date=f"2026-12-0{i + 1}",
                         spend=20, impressions=5000, clicks=80, orders=0, revenue=0)
             for i in range(2)]
    d = decide(summarize_tests("P", tests), breakeven_roas=2.0, tests=tests, max_cpa=30.0)
    assert d.decision == "fix"
    assert any("offer/listing" in r for r in d.reasons)


def test_negative_contribution_is_a_stop_even_without_ads_data():
    tests = _counted(10, 0, 0)
    d = decide(summarize_tests("P", tests), breakeven_roas=float("inf"), tests=tests,
               max_cpa=-2.0)
    assert d.decision == "kill" and "loses money before ads" in d.reasons[0]


def test_unknown_economics_never_pretends_to_judge_profit():
    tests = _counted(80, 3, 100)
    d = decide(summarize_tests("P", tests), breakeven_roas=float("inf"), tests=tests)
    assert d.decision in ("watch", "fix")
    assert d.decision != "scale"


# ── ledger + dashboard ───────────────────────────────────────────────────────
def test_contribution_is_revenue_times_margin_minus_spend(db, csv_file):
    import_ads_csv(db, str(csv_file), product_id="P-1")
    r = product_result(db, "P-1")
    assert r.contribution == pytest.approx(
        349.90 * r.econ.contribution_margin - 136.50)
    assert contribution_of(r.funnel, None) is None
    assert sum(v.funnel.spend for v in r.videos) == pytest.approx(136.50)


def test_kpis_and_dashboard(db, csv_file):
    import_ads_csv(db, str(csv_file), product_id="P-1")
    results = portfolio(db)
    k = kpis(results, today="2026-12-13")
    assert k.products_tested == 1 and k.active_campaigns == 1
    assert k.funnel.orders == 10 and k.funnel.cpa == pytest.approx(13.65)
    assert kpis(results, today="2026-12-30").active_campaigns == 0
    text = render_dashboard(results, today="2026-12-13")
    assert "Contribution profit" in text and "never changes budgets" in text
    assert "not views" in text


def test_empty_dashboard_says_how_to_start(db):
    assert "import-ads" in render_dashboard(portfolio(db))


# ── learning ─────────────────────────────────────────────────────────────────
def test_tags_are_validated_and_merged(db):
    with pytest.raises(ValueError):
        normalize_tags({"style": "viral magic"})
    c = tag_creative(db, "P-1-C01-H1", angle="fit on a real strap", presenter="AI avatar")
    assert c.meta["tags"] == {"style": "ugc_demo", "hook_type": "curiosity",
                              "angle": "fit on a real strap", "presenter": "ai_avatar"}


def test_learning_shrinks_small_samples_and_ranks_on_profit(db, csv_file):
    import_ads_csv(db, str(csv_file), product_id="P-1")
    tag_creative(db, "P-1-V7302", style="unboxing", hook_type="demo_first")
    tag_creative(db, "P-1-V7303", style="comparison", hook_type="contrarian")
    L = learn(db)
    styles = L.stats["style"]
    assert [s.value for s in styles][-1] == "unboxing"           # the money-loser is last
    unbox = next(s for s in styles if s.value == "unboxing")
    # It lost money, but on $40 the estimate is pulled toward the average, and the
    # raw number is shown next to it.
    assert unbox.raw_profit_per_100 < 0 < unbox.profit_per_100
    assert unbox.evidence == "thin"
    assert "never on views" in L.render()


def test_learning_with_nothing_tagged_says_so(db):
    assert "Nothing to learn from yet" in learn(db).render()
