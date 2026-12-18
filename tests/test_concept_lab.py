"""Concept lab: concepts built only from facts you gave, every ad line compliance-clean,
labeled hook versions that link back to results, and a mix set by contribution profit."""

import re

import pytest

from tt_engine.cli import main
from tt_engine.creative.concept_lab import (
    MAX_HOOK_WORDS,
    concept_lab,
    load_facts,
    save_concepts,
    update_facts,
)
from tt_engine.db import Database, models
from tt_engine.economics.product import set_listing_price
from tt_engine.performance.learning import HOOK_TYPES, PRESENTERS, STYLES

SCARCITY = re.compile(r"sold out|limited|selling fast|hurry|last chance|only \d+ left|"
                      r"ends tonight|before it'?s gone", re.I)


@pytest.fixture
def db(tmp_path):
    with Database(str(tmp_path / "lab.db")) as d:
        d.upsert_product(models.Product(id="P-1", name="Leather Guitar Strap (Brown)",
                                        category="hobby"))
        d.upsert_product(models.Product(id="P-2", name="Hydrocolloid Pimple Patches",
                                        category="beauty"))
        d.upsert_supplier(models.Supplier(ref="S1", product_id="P-1", cost=9.0,
                                          ship_cost=2.0, ship_days=5))
        d.upsert_metric(models.DailyMetric(product_id="P-1", date="2026-12-01", units=5,
                                           gmv=175, price=34.99, sellers=4,
                                           promo_videos=8, ads=3, avg_ad_age=6))
        yield d


def _all_hooks(cset):
    return [h for c in cset.concepts for h in c.hooks]


def test_default_set_covers_every_allowed_style_with_three_clean_hooks(db):
    cset = concept_lab(db, "P-1")
    assert len(cset.concepts) == 12
    styles = {c.style for c in cset.concepts}
    assert styles == set(STYLES) - {"before_after"}       # no genuine before/after flagged
    assert any("before/after" in s for s in cset.skipped)
    hooks = _all_hooks(cset)
    assert len(hooks) == 36 and len({h.id for h in hooks}) == 36
    assert len({h.text.lower() for h in hooks}) == 36      # every version is different
    for c in cset.concepts:
        assert len(c.hooks) == 3 and len({h.hook_type for h in c.hooks}) == 3
        assert c.ok, [r.issues for r in c.compliance if not r.ok]
        assert c.presenter in PRESENTERS and all(h.hook_type in HOOK_TYPES for h in c.hooks)
        for h in c.hooks:
            assert re.fullmatch(r"P-1-C\d{2}-H[123]", h.id)
            assert h.words <= MAX_HOOK_WORDS and h.first_frame
        assert not any(SCARCITY.search(line) for line in c.ad_lines)
        assert any("AI-generated content label" in n for n in c.notes)


def test_nothing_is_invented_without_facts(db):
    cset = concept_lab(db, "P-1")
    lines = [line for c in cset.concepts for line in c.ad_lines]
    assert any("[the problem" in line for line in lines)
    assert any("[benefit 1" in line for line in lines)
    assert not any("$" in line for line in lines)          # no price of yours on file
    assert not any("ships in" in line.lower() for line in lines)
    assert all(c.fill_ins > 0 for c in cset.concepts)


def test_facts_flow_into_the_copy(db):
    update_facts(db, "P-1", problem="Strap slipping off mid-song",
                 benefits=["Locks onto the strap button", "Soft suede back"],
                 audience="gigging guitarists", offer="Free shipping", ships_in_days=6)
    set_listing_price(db, "P-1", 34.99)
    cset = concept_lab(db, "P-1")
    hooks = [h.text for h in _all_hooks(cset)]
    assert "Strap slipping off mid-song? Watch this." in hooks
    assert any("strap slipping off mid-song" in h for h in hooks)   # lower-cased mid-line
    buy = {c.buy_now for c in cset.concepts}
    assert "Free shipping right now." in buy and "It's $34.99." in buy
    assert "It ships in 6 days." in buy
    benefit_led = [c for c in cset.concepts if c.angle == "benefit"]
    assert benefit_led and all(c.benefits[0] == c.benefit for c in benefit_led)
    value = [c for c in cset.concepts if c.angle == "value"]
    assert value and all(c.buy_now == "It's $34.99." for c in value)
    assert all(c.ok for c in cset.concepts)


def test_market_price_is_not_your_price(db):
    cset = concept_lab(db, "P-1")                          # only a market metric on file
    assert "market ~$34.99" in cset.price_line
    assert not any(c.angle == "value" for c in cset.concepts)


def test_before_after_only_when_genuine_and_never_for_beauty(db):
    update_facts(db, "P-1", before_after=True)
    assert "before_after" in {c.style for c in concept_lab(db, "P-1").concepts}
    update_facts(db, "P-2", before_after=True)
    beauty = concept_lab(db, "P-2", n=20)
    assert "before_after" not in {c.style for c in beauty.concepts}
    assert all(h.hook_type != "result" for h in _all_hooks(beauty))
    assert any("never for beauty" in s for s in beauty.skipped)


def test_plural_names_read_right(db):
    edu = next(c for c in concept_lab(db, "P-2").concepts if c.style == "educational")
    texts = " ".join(h.text for h in edu.hooks)
    assert "Is the Hydrocolloid" not in texts
    assert "Are the Hydrocolloid Pimple Patches right for you?" in texts


def test_short_name_drops_the_variant(db):
    hooks = " ".join(h.text for h in _all_hooks(concept_lab(db, "P-1")))
    assert "Leather Guitar Strap" in hooks and "(Brown)" not in hooks
    update_facts(db, "P-1", name="strap")
    assert "the strap" in " ".join(h.text for h in _all_hooks(concept_lab(db, "P-1")))


def test_concept_count_bounds(db):
    assert len(concept_lab(db, "P-1", n=1).concepts) == 1
    assert len(concept_lab(db, "P-1", n=20).concepts) == 20
    for bad in (0, 21):
        with pytest.raises(ValueError):
            concept_lab(db, "P-1", n=bad)
    with pytest.raises(ValueError):
        concept_lab(db, "NOPE")


def test_facts_are_validated(db):
    with pytest.raises(ValueError):
        update_facts(db, "P-1", benefits=["x" * 81])
    with pytest.raises(ValueError):
        update_facts(db, "P-1", benefits=[f"b{i}" for i in range(6)])
    with pytest.raises(ValueError):
        update_facts(db, "P-1", ships_in_days=61)
    update_facts(db, "P-1", offer="Free shipping", ships_in_days=5)
    update_facts(db, "P-1", offer="none", ships_in_days=0)
    facts = load_facts(db, "P-1")
    assert facts.offer == "" and facts.ships_in_days is None


def test_a_risky_fact_is_flagged_not_silently_used(db):
    update_facts(db, "P-1", benefits=["100% guaranteed to never slip"])
    cset = concept_lab(db, "P-1")
    assert cset.facts.issues()
    assert not all(c.ok for c in cset.concepts)
    assert "REWRITE" in cset.render()


def test_save_registers_tagged_briefs_and_numbering_continues(db):
    cset = concept_lab(db, "P-1")
    saved = save_concepts(db, cset)
    assert len(saved.saved) == 36 and not saved.kept
    c = db.get_creative(cset.concepts[0].hooks[1].id)
    assert c.status == "briefed" and c.meta["origin"] == "concept-lab"
    assert c.meta["tags"]["style"] == cset.concepts[0].style
    assert c.meta["tags"]["hook_type"] == c.hook_type
    assert c.meta["aigc_disclosure"] and c.meta["brief"]["demo"]
    again = concept_lab(db, "P-1")
    assert again.concepts[0].id == "P-1-C13"               # never reuses an id
    assert len(again.unfilmed) == 36 and "not filmed yet" in again.render()


def test_save_never_overwrites_a_video_past_the_brief_stage(db):
    cset = concept_lab(db, "P-1", n=2)
    first = cset.concepts[0].hooks[0].id
    db.upsert_creative(models.Creative(id=first, product_id="P-1", format="Demo",
                                       hook="already filmed", status="ready"))
    result = save_concepts(db, cset)
    assert result.kept == [first] and len(result.saved) == 5
    assert db.get_creative(first).hook == "already filmed"


def _result(db, creative_id, spend, orders, day="2026-12-10"):
    db.upsert_test(models.Test(id=f"{creative_id}-{day}", creative_id=creative_id,
                               date=day, spend=spend, impressions=int(spend * 150),
                               clicks=int(spend * 2.5), orders=orders,
                               revenue=round(orders * 34.99, 2), refunds=0))


def test_profit_sets_the_mix(db):
    set_listing_price(db, "P-1", 34.99)
    first = concept_lab(db, "P-1")
    save_concepts(db, first)
    demo = next(c for c in first.concepts if c.style == "demo")
    trend = next(c for c in first.concepts if c.style == "trend")
    _result(db, demo.hooks[0].id, spend=200, orders=15)    # made money
    _result(db, trend.hooks[0].id, spend=150, orders=1)    # lost money

    nxt = concept_lab(db, "P-1")
    lead = nxt.concepts[0]
    assert lead.group == 0 and lead.style == "demo"        # a variation of the winner
    assert lead.hooks[0].hook_type == demo.hooks[0].hook_type
    assert demo.hooks[0].id in lead.why
    assert any(c.group == 1 and c.style == "demo" for c in nxt.concepts)
    last = nxt.concepts[-1]
    assert last.style == "trend" and last.group == 3 and "lost" in last.why
    assert [c.group for c in nxt.concepts] == sorted(c.group for c in nxt.concepts)
    assert "this product's results" in nxt.learned_from


def test_cli_concepts(tmp_path, capsys):
    path = tmp_path / "cli.db"
    with Database(str(path)) as d:
        d.upsert_product(models.Product(id="P-9", name="Neck Fan", category="electronics"))

    def run(*argv):
        return main(["--db", str(path), *argv])

    assert run("concepts", "P-9", "--problem", "sweaty commute", "--benefit",
               "Three speeds", "--n", "10", "--save") == 0
    out = capsys.readouterr().out
    assert "Sweaty commute? Watch this." in out and "Saved 30 hook version(s)" in out
    assert run("concepts", "NOPE") == 1
    assert run("concepts", "P-9", "--ships-in-days", "99") == 1
    assert "error:" in capsys.readouterr().out


def test_saved_view_and_guide_point_to_filming(db):
    from datetime import date, timedelta

    from tt_engine.creative.concept_lab import render_saved
    from tt_engine.guide import next_step

    today = date.today()
    for i in range(8):                                    # a week of data, TEST verdict
        db.upsert_metric(models.DailyMetric(
            product_id="P-1", date=(today - timedelta(days=i)).isoformat(), units=20,
            gmv=700, price=34.99, sellers=4, promo_videos=8, ads=3, avg_ad_age=6))
    db.upsert_score(models.Score(product_id="P-1", date=today.isoformat(), viral_demo=80,
                                 market_demand=80, competition_timing=80, economics=80,
                                 content_potential=80, brand_potential=80, total=90,
                                 gates_passed=True))
    assert next_step(db, db.get_product("P-1")).stage in ("build-creative", "needs-psych")

    assert "No saved concepts" in render_saved(db, "P-1")
    save_concepts(db, concept_lab(db, "P-1", n=2))
    view = render_saved(db, "P-1")
    assert "P-1-C01-H1  [briefed]" in view and "2 concept(s), 6 hook version(s)" in view
    step = next_step(db, db.get_product("P-1"))
    assert step.stage == "produce" and "concepts P-1 --saved" in step.command
