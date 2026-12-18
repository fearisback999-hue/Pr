"""Research: competitor teardowns studied for patterns (never copied), and the product
dossier that labels every number verified or estimated and ranks on what can make money."""

from datetime import date, timedelta

import pytest

from tt_engine.cli import main
from tt_engine.creative.concept_lab import concept_lab, update_facts
from tt_engine.db import Database, models
from tt_engine.economics.product import set_listing_price
from tt_engine.research.dossier import (
    THIRD_PARTY,
    UNKNOWN,
    V_YOURS,
    Dossier,
    all_dossiers,
    build_dossier,
    render_ranking,
)
from tt_engine.research.teardowns import (
    add_teardown,
    analyze,
    import_teardowns_csv,
    make_teardown,
    normalize_style,
    too_close,
)


def _metrics(db, pid, days=14, base=40, growth=1.12, price=24.99, sellers=6, promos=12,
             ads=4):
    today = date.today()
    u = base
    for i in range(days):
        u *= growth
        db.upsert_metric(models.DailyMetric(
            product_id=pid, date=(today - timedelta(days=days - 1 - i)).isoformat(),
            units=int(u), gmv=u * price, price=price, sellers=sellers,
            promo_videos=promos, ads=ads, avg_ad_age=6.0))


@pytest.fixture
def db(tmp_path):
    with Database(str(tmp_path / "research.db")) as d:
        d.upsert_product(models.Product(id="P-1", name="Leather Guitar Strap",
                                        category="hobby"))
        yield d


# ── teardowns ─────────────────────────────────────────────────────────────────────
def test_formats_and_hook_types_normalize():
    assert normalize_style("UGC") == "ugc_demo"
    assert normalize_style("Problem/Solution") == "problem_solution"
    assert normalize_style("Before & after") == "before_after"
    assert normalize_style("") == ""
    with pytest.raises(ValueError):
        normalize_style("hologram")
    t = make_teardown("P-1", format="demo", hook="Watch it lock", hook_type="demo first",
                      objections="too short; smells", weaknesses=["muddy audio"])
    assert t.hook_type == "demo_first" and t.objections == ["too short", "smells"]
    with pytest.raises(ValueError):
        make_teardown("P-1", competitor="@x")              # nothing learned from it
    with pytest.raises(ValueError):
        make_teardown("P-1", hook="x", running_days=-1)


def _seed_teardowns(db):
    add_teardown(db, "P-1", competitor="@strapco", format="demo",
                 hook="This strap will never slip again", hook_type="result",
                 problem="strap slipping off the button", visual="slow-mo of the lock",
                 objections=["too short for tall players", "smells like chemicals"],
                 weaknesses=["no close-up of the stitching"], running_days=30)
    add_teardown(db, "P-1", competitor="@guitargear", format="ugc_demo",
                 hook="POV: your strap finally stays on", hook_type="pov",
                 problem="strap slipping off the buttons",
                 objections=["too short for tall people"], running_days=4)
    add_teardown(db, "P-1", competitor="@strapco", format="demo",
                 hook="This strap will never slip again!", hook_type="result",
                 running_days=21)


def test_analysis_finds_patterns_and_gaps(db):
    _seed_teardowns(db)
    intel = analyze(db, "P-1")
    assert intel.formats[0] == ("demo", 2)
    assert intel.long_run_formats == [("demo", 2)]
    assert intel.recurring_hooks[0][1] == 2                # near-identical hooks grouped
    assert intel.problems[0][1] == 2
    assert intel.objections[0] == ("too short for tall players", 2)
    assert "comparison" in intel.gaps and "demo" not in intel.gaps
    plan = " ".join(intel.plan)
    assert "most common hook type is result (2 of 3)" in plan
    assert "Don't copy" in plan and "hint, not proof" in plan
    text = intel.render()
    assert "never ads to copy" in text and "@strapco (2)" in text


def test_empty_intel_explains_how_to_start(db):
    text = analyze(db, "P-1").render()
    assert "never scrapes" in text and "teardown P-1" in text


def test_copy_guard():
    lines = [("@a", "This strap will never slip again")]
    assert too_close("This strap will NEVER slip again!", lines)[0] == "@a"
    assert too_close("this strap won't ever slip again", lines) is not None
    assert too_close("Soft suede back. Watch.", lines) is None
    assert too_close("Slip again", lines) is None          # too short to judge
    assert too_close("[the problem]? Watch this.", lines) is None


def test_csv_import_dedupes_and_reports(db, tmp_path):
    f = tmp_path / "notes.csv"
    f.write_text(
        "Product,Seller,Style,Hook,Hook type,Pain point,Objections,Days running,Signal\n"
        "P-1,@strapco,Demo,Watch it lock in place,demo_first,strap slips,too short; "
        "smells,25,Top Ads 3 weeks\n"
        "Leather Guitar Strap,@b,UGC,POV: no more slipping,pov,strap slips,,3,\n"
        "P-404,@c,demo,x hook,,,,,\n"
        "P-1,@d,hologram,y hook,,,,,\n")
    dry = import_teardowns_csv(db, str(f), dry_run=True)
    assert dry.added == 2 and db.teardowns_for("P-1") == []
    res = import_teardowns_csv(db, str(f))
    assert res.rows_read == 4 and res.added == 2 and len(res.problems) == 2
    assert "unknown product" in res.problems[0] and "hologram" in res.problems[1]
    again = import_teardowns_csv(db, str(f))
    assert again.added == 0 and again.duplicates == 2
    rows = db.teardowns_for("P-1")
    assert rows[0].objections == ["too short", "smells"] and rows[0].running_days == 25
    assert rows[1].format == "ugc_demo" and rows[0].evidence == "Top Ads 3 weeks"
    with pytest.raises(ValueError):
        g = tmp_path / "noprod.csv"
        g.write_text("Hook\nsomething here\n")
        import_teardowns_csv(db, str(g))


def test_concept_lab_never_echoes_a_competitor(db):
    baseline = {h.text for c in concept_lab(db, "P-1").concepts for h in c.hooks}
    target = "Watch the Leather Guitar Strap do its job"
    assert target in baseline                              # the lab would write it...
    add_teardown(db, "P-1", competitor="@rival", format="trend", hook=target,
                 objections=["too short for tall players"], running_days=20)
    cset = concept_lab(db, "P-1")
    hooks = {h.text for c in cset.concepts for h in c.hooks}
    assert target not in hooks                             # ...until a rival says it
    assert cset.concepts[0].style == "trend"               # their long-runner goes first
    assert "make your own version" in cset.concepts[0].why
    assert any("too short for tall players" in n for n in cset.concepts[0].notes)

    update_facts(db, "P-1", benefits=["Watch the Leather Guitar Strap do its job"])
    flagged = concept_lab(db, "P-1")
    assert not all(c.ok for c in flagged.concepts)
    assert "@rival" in flagged.render()


# ── dossier ───────────────────────────────────────────────────────────────────────
def _supplier(db, pid, cost=5.0, ship=1.0, days=4, notes="sample passed", us=True):
    db.upsert_supplier(models.Supplier(ref=f"S-{pid}-{days}", product_id=pid, name="Acme",
                                       cost=cost, ship_cost=ship, ship_days=days,
                                       us_warehouse=us, rating=4.8, response_hrs=4,
                                       quality_notes=notes))


def test_criteria_add_up_to_the_engine_score(db):
    from tt_engine.pipeline import score_stored
    _metrics(db, "P-1")
    _supplier(db, "P-1")
    d = build_dossier(db, "P-1")
    assert [c.n for c in d.criteria] == list(range(1, 13))
    earned = sum(c.points for c in d.criteria if c.points is not None)
    assert earned == pytest.approx(score_stored(db, "P-1").breakdown.score.total, abs=0.5)
    assert sum(c.out_of for c in d.criteria if c.out_of) == pytest.approx(100, abs=0.5)
    checks = [c for c in d.criteria if c.points is None]
    assert {c.name for c in checks} == {"Shipping", "Supplier reliability", "Compliance"}
    assert d.criteria[0].source == THIRD_PARTY and d.criteria[3].source == V_YOURS
    assert d.verdict in ("TEST", "WATCH")


def test_nothing_is_filled_in_without_data(db):
    d = build_dossier(db, "P-1")
    assert d.verdict == "NO DATA" and d.score == 0
    assert d.sourcing.startswith("unknown") and d.margin.startswith("unknown")
    _metrics(db, "P-1")
    d = build_dossier(db, "P-1")
    margin = next(c for c in d.criteria if c.name == "Profit margin")
    assert margin.source == UNKNOWN and margin.points == 0
    assert d.verdict == "FIX FIRST" and "supplier quote" in d.verdict_reason
    assert d.verified_points == 0


def test_your_numbers_raise_the_verified_share(db):
    _metrics(db, "P-1")
    _supplier(db, "P-1")
    before = build_dossier(db, "P-1").verified_points
    set_listing_price(db, "P-1", 29.99)
    update_facts(db, "P-1", audience="gigging guitarists")
    after = build_dossier(db, "P-1")
    assert after.verified_points > before
    assert next(c for c in after.criteria if c.name == "Pricing").source == V_YOURS
    assert "gigging guitarists" in after.audience


def test_slow_shipping_blocks_and_moderate_shipping_warns(db):
    _metrics(db, "P-1")
    _supplier(db, "P-1", days=18, us=False)
    d = build_dossier(db, "P-1")
    ship = next(c for c in d.criteria if c.name == "Shipping")
    assert ship.status == "fail" and d.verdict == "FIX FIRST"
    assert "18-day delivery" in d.verdict_reason
    db.conn.execute("DELETE FROM suppliers")
    _supplier(db, "P-1", days=8)
    d = build_dossier(db, "P-1")
    assert next(c for c in d.criteria if c.name == "Shipping").status == "warn"
    assert any("8-day delivery" in r for r in d.risks)


def test_popular_but_not_profitable_is_called_out(db):
    _metrics(db, "P-1")
    _supplier(db, "P-1", cost=12.0, ship=3.0)              # $15 landed on a $24.99 item
    d = build_dossier(db, "P-1")
    assert d.verdict == "FIX FIRST" and "floor" in d.verdict_reason
    assert d.popular_not_profitable
    assert "POPULAR, NOT PROFITABLE" in d.render()


def test_compliance_skips_regardless_of_score(db):
    db.upsert_product(models.Product(id="P-V", name="Disposable Vape Kit", category="home"))
    db.upsert_product(models.Product(id="P-B", name="Licensed Plush", category="toys",
                                     branded=True))
    for pid in ("P-V", "P-B"):
        _metrics(db, pid)
        _supplier(db, pid)
    for pid in ("P-V", "P-B"):
        d = build_dossier(db, pid)
        assert d.verdict == "SKIP" and d.hooks == []
        assert next(c for c in d.criteria if c.name == "Compliance").status == "fail"


def test_ranking_order():
    def fake(verdict, score):
        return Dossier(product=models.Product(id=verdict, name=verdict, category=""),
                       score=score, verdict=verdict, verdict_reason="", criteria=[])
    ds = [fake("SKIP", 95), fake("WATCH", 70), fake("TEST", 81), fake("FIX FIRST", 90),
          fake("TEST", 88), fake("NO DATA", 0)]
    order = [(d.verdict, d.score) for d in sorted(ds, key=lambda d: d.rank_key)]
    assert order == [("TEST", 88), ("TEST", 81), ("WATCH", 70), ("FIX FIRST", 90),
                     ("SKIP", 95), ("NO DATA", 0)]


def test_all_dossiers_and_render(db):
    _metrics(db, "P-1")
    _supplier(db, "P-1")
    _seed_teardowns(db)
    ds = all_dossiers(db)
    text = render_ranking(ds)
    assert "strongest to weakest" in text and "Leather Guitar Strap" in text
    d = ds[0]
    assert any("@strapco" in c for c in d.competitors)
    assert any("too short for tall players" in r for r in d.risks)
    assert len(d.hooks) == 3


def test_cli_research_commands(tmp_path, capsys):
    path = tmp_path / "cli.db"
    with Database(str(path)) as d:
        d.upsert_product(models.Product(id="P-9", name="Neck Fan", category="electronics"))

    def run(*argv):
        return main(["--db", str(path), *argv])

    assert run("teardown", "P-9", "--competitor", "@fanco", "--format", "demo", "--hook",
               "This fan changed my summer", "--objection", "loud", "--running-days",
               "20") == 0
    assert run("teardown", "P-9", "--format", "hologram", "--hook", "x") == 1
    assert run("intel", "P-9") == 0
    out = capsys.readouterr().out
    assert "Formats in ads running 14+ days: demo (1)" in out
    assert run("intel", "P-9", "--check", "This fan changed my summer!") == 1
    assert run("intel", "P-9", "--check", "Three speeds, no noise") == 0
    assert run("dossier", "--brief") == 0
    assert "NO DATA" in capsys.readouterr().out
    assert run("dossier", "P-9") == 0
    assert run("dossier", "NOPE") == 1
    assert run("teardown", "--delete", "1") == 0
    assert run("teardown", "--delete", "1") == 1
