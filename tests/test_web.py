"""Dashboard smoke tests: spin the real server on an ephemeral port and hit every
route against a seeded DB — the pages must render with live data, not error."""

import http.client
import threading

import pytest

from tt_engine import pipeline, seed
from tt_engine.db import Database
from tt_engine.web import make_server


@pytest.fixture()
def server(tmp_path):
    db_path = str(tmp_path / "web.db")
    with Database(db_path) as db:
        seed.seed_sample(db)
        pipeline.daily(db)
    srv = make_server(db_path, host="127.0.0.1", port=0)  # ephemeral port
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address
    srv.shutdown()
    srv.server_close()


def _get(addr, path):
    conn = http.client.HTTPConnection(*addr, timeout=10)
    conn.request("GET", path)
    resp = conn.getresponse()
    body = resp.read().decode()
    conn.close()
    return resp.status, body


def test_overview_shows_board_and_next_steps(server):
    status, body = _get(server, "/")
    assert status == 200
    assert "Ranked board" in body and "What to do next" in body
    assert "P-SOURDOUGHLAME" in body
    assert 'class="chip TEST"' in body        # at least one TEST-ready product
    assert 'class="chip KILL"' in body        # and the gated ones show as KILL


def test_product_page_renders_scorecard_and_next_step(server):
    status, body = _get(server, "/product?id=P-SOURDOUGHLAME")
    assert status == 200
    assert "Scorecard" in body and "break-even ROAS" in body
    assert "<b>Next:</b>" in body

    status, _ = _get(server, "/product?id=NOPE")
    assert status == 404


def test_advertising_page_shows_mcp_config_and_tests(server):
    status, body = _get(server, "/advertising")
    assert status == 200
    assert "HIGGSFIELD_API_KEY" in body
    assert "mcp.higgsfield.ai" in body          # the real, verified OAuth-agent endpoint
    assert "Creative batches" in body and "Live ad tests" in body
    assert "never spends money" in body       # the guardrail is stated on the page


def test_budget_page_calculators_respond_to_params(server):
    status, body = _get(server, "/budget?capital=9000&pod_target=2000&pod_profit=10")
    assert status == 200
    assert "capital $9,000" in body           # capital plan recomputed from the form
    assert "target $2,000/mo" in body         # POD plan recomputed from the form
    assert "listing" in body


def test_budget_page_month_one_section(server):
    status, body = _get(server, "/budget?m1_tests=3&m1_budget=250")
    assert status == 200
    assert "Month one" in body
    assert "INITIAL CASH NEEDED" in body
    assert "ad tests (3 × $250)" in body       # recomputed from the form
    assert "EXPECTED VALUE" in body
    assert "negative by design" in body        # the honesty note stays on the page


def test_creators_page_links_marketplaces(server):
    status, body = _get(server, "/creators")
    assert status == 200
    assert "affiliate-us.tiktok.com" in body
    assert "creatormarketplace.tiktok.com" in body
    assert "packet" in body                   # points at the outreach packet command


def test_ideas_page_lists_options_and_stays_honest(server):
    status, body = _get(server, "/ideas")
    assert status == 200
    assert "Product options" in body
    assert "not guaranteed winners" in body
    assert "Precision hobby" in body or "Material-story" in body
    assert "import-csv" in body                          # points back at real data


def test_organic_page_has_playbook_and_authenticity(server):
    status, body = _get(server, "/organic")
    assert status == 200
    assert "Organic marketing" in body
    assert "Completion rate" in body
    assert "Make the AI video look authentic" in body
    assert "30%" in body                                 # the honest keep rate


def test_unknown_route_404s(server):
    status, _ = _get(server, "/nope")
    assert status == 404


def test_million_page_computes_and_stays_honest(server):
    status, body = _get(server, "/million?goal=1000000&type=revenue&months=24")
    assert status == 200
    assert "Road to $1M" in body
    assert "revenue / month needed" in body
    assert "Milestone ladder" in body
    assert "low-probability upside" in body        # the thesis framing is on the page
    assert "fewer than 10% of new sellers survive" in body
    assert "greyjournal.net" in body               # a researched source is linked


def test_million_page_profit_target_shows_top_percentile(server):
    status, body = _get(server, "/million?goal=1000000&type=profit&months=12&margin=0.16")
    assert status == 200
    assert "top-1%" in body or "top 1%" in body


def test_million_page_rejects_bad_margin_gracefully(server):
    status, body = _get(server, "/million?margin=2")
    assert status == 200                            # not a 500
    assert "net_margin" in body


def test_search_page_filters_and_renders(server):
    status, body = _get(server, "/search?q=strap")
    assert status == 200
    assert "P-COWHIDESTRAP" in body
    assert "P-PIMPLEPATCH" not in body              # keyword filter works
    assert "<svg" in body                            # trend sparkline rendered
    assert "does not scrape" in body                # the no-scraping stance is stated

    status, body = _get(server, "/search?category=beauty")
    assert status == 200
    assert "P-PIMPLEPATCH" in body and "P-COWHIDESTRAP" not in body

    status, body = _get(server, "/search?min_price=30&max_price=45")
    assert "P-COWHIDESTRAP" in body                  # $39.99 in range
    assert "P-SOURDOUGHLAME" not in body             # $21.99 out of range


def test_assistant_page_answers_grounded_in_live_data(server):
    status, body = _get(server, "/assistant")
    assert status == 200
    assert "never makes numbers up" in body            # the honesty contract, on-page

    status, body = _get(server, "/assistant?q=is+P-PIMPLEPATCH+worth+testing")
    assert status == 200
    assert "offline routing" in body                  # mode labeled
    assert "P-PIMPLEPATCH" in body
    assert "commodity-saturated" in body              # the real gate, from live data


def test_product_page_shows_lifecycle_confidence_and_chart(server):
    status, body = _get(server, "/product?id=P-SOURDOUGHLAME")
    assert status == 200
    assert "early trend" in body                     # lifecycle chip
    assert "Data confidence" in body
    assert "<svg" in body                            # units sparkline
    assert "Suppliers (best first)" in body          # auto-recommended supplier (★)
    assert "★" in body


def test_overview_shows_autopilot_and_run_proposes(server):
    status, body = _get(server, "/")
    assert status == 200
    assert "Autopilot" in body
    assert "nothing happens until you say yes" in body

    status, _ = _get(server, "/autopilot/run")
    assert status == 303                               # propose + redirect, no page spend

    status, body = _get(server, "/")
    # TEST products first surface as the human product pick (the selection gate).
    assert "select ✓" in body                          # the product-pick decision
    assert "YOUR PRODUCT PICK" not in body or "select" in body


def test_autopilot_web_select_then_approve_internal(server):
    _get(server, "/autopilot/run")
    _, body = _get(server, "/")
    import re
    # First pending action is a product-selection decision — selecting it is free.
    ids = re.findall(r"/autopilot/approve\?id=(\d+)", body)
    assert ids
    status, _ = _get(server, f"/autopilot/approve?id={ids[0]}")   # select a product
    assert status == 303
    _get(server, "/autopilot/run")                     # refresh → build-creative appears
    _, body2 = _get(server, "/")
    assert "approve ▶" in body2                         # an internal step now approvable
    ids2 = re.findall(r"/autopilot/approve\?id=(\d+)", body2)
    status, _ = _get(server, f"/autopilot/approve?id={ids2[-1]}")
    assert status == 303

    # Garbage ids are a safe no-op redirect, never a 500.
    status, _ = _get(server, "/autopilot/approve?id=zzz")
    assert status == 303


def test_overview_ranks_the_test_queue_by_ev(server):
    status, body = _get(server, "/")
    assert status == 200
    assert "Test queue — ranked by expected value" in body
    assert "fund in this order" in body                # eligible rows say why they rank
    assert "TRUE fee" in body                          # the money math is the true stack
    assert "48h kill timer" in body                    # EV orders; the timer decides


def test_product_page_shows_selection_math(server):
    status, body = _get(server, "/product?id=P-SOURDOUGHLAME")
    assert status == 200
    assert "Selection math" in body
    assert "ceiling" in body
    assert "p(win)" in body

    # A gated product shows the refusal, not a number.
    status, body = _get(server, "/product?id=P-PIMPLEPATCH")
    assert status == 200
    assert "no EV" in body


def test_advertising_page_states_the_ai_creator_program(server):
    status, body = _get(server, "/advertising")
    assert status == 200
    assert "AI creator program" in body
    assert "fabricated" in body                        # the evidence rule, on-page
    assert "ai-plan" in body                           # the per-product command


def test_product_page_shows_ai_creator_fit(server):
    status, body = _get(server, "/product?id=P-COWHIDESTRAP")
    assert status == 200
    assert "AI-creator fit" in body
    assert "never:" in body                            # the may-never list renders

    # An outcome-proof product carries the fabricated-evidence warning.
    status, body = _get(server, "/product?id=P-DOGCALMVEST")
    assert status == 200
    assert "fabricated evidence" in body


def test_million_page_itemizes_the_100k_month(server):
    status, body = _get(server, "/million")
    assert status == 200
    assert "The $100k month, itemized" in body
    assert "Working capital" in body
    assert "COGS float" in body
    assert "month-N machine, not month one" in body     # sequencing honesty on-page


def test_overview_links_to_playbook(server):
    status, body = _get(server, "/")
    assert status == 200
    assert "/playbook" in body
    assert "setup steps done" in body      # KPI label, plain-language pass


def test_playbook_page_renders_all_phases(server):
    status, body = _get(server, "/playbook")
    assert status == 200
    assert "Zero-to-hero playbook" in body
    assert "0 — Business foundation" in body
    assert "12 — Systemize" in body
    # An auto step already satisfied by the seeded+scored DB shows as done.
    assert "Get real market data into the engine" in body


def test_playbook_page_shows_sourced_facts_and_links(server):
    import html as _html

    from tt_engine.playbook import VERIFIED_DATE, all_sources

    status, body = _get(server, "/playbook")
    assert status == 200
    assert f"Sources (verified {VERIFIED_DATE})" in body
    sources = all_sources()
    assert sources  # the research pass grounded real steps
    # URLs render HTML-escaped (query-string & becomes &amp;) — compare escaped forms.
    assert all(f"href='{_html.escape(url)}'" in body for url in sources)
    assert "irs.gov" in body.lower()          # a real primary source made it onto the page
    assert "seller-us.tiktok.com" in body     # TikTok's own Seller Center essays cited


def test_playbook_toggle_persists_and_redirects(server):
    status, _ = _get(server, "/playbook/toggle?id=biz-structure&done=1")
    assert status == 303  # redirect back to /playbook, no money moved

    status, body = _get(server, "/playbook")
    assert status == 200
    # Toggling back off works too.
    _get(server, "/playbook/toggle?id=biz-structure&done=0")
    status, body2 = _get(server, "/playbook")
    assert status == 200
    assert body != body2  # the page actually reflects the state change


def test_playbook_toggle_ignores_auto_steps(server):
    """An auto step's completion is derived from DB state — a toggle link must not
    be able to fake it."""
    status, before = _get(server, "/playbook")
    _get(server, "/playbook/toggle?id=first-test-verdict&done=0")
    status, after = _get(server, "/playbook")
    assert status == 200
    assert before == after  # no-op: auto steps ignore manual toggles


# --- /launch: the 30-day sequence + live spend-guard state ---

def test_launch_page_renders_sequence_and_money(tmp_path):
    from tt_engine.web.server import page_launch
    with Database(str(tmp_path / "w.db")) as db:
        html = page_launch(db)
    assert "Launch — the first 30 days" in html
    for phase in ["Day 1", "Days 2–4", "Days 3–7", "Days 5–10",
                  "Days 10–12", "Days 12–20", "Days 20–30"]:
        assert phase in html, f"missing phase {phase}"
    assert "$1,180" in html and "$300" in html          # the money split
    assert "EV-negative by design" in html              # the honest line survives


def test_launch_page_reports_spend_guard_state(tmp_path, monkeypatch):
    """The guards panel must reflect reality, not claim protection that isn't set."""
    from tt_engine.web.server import page_launch
    monkeypatch.delenv("TT_GENERATION_UNIT_COST", raising=False)
    monkeypatch.delenv("TT_MAX_BATCH_SPEND", raising=False)
    with Database(str(tmp_path / "w1.db")) as db:
        html = page_launch(db)
    assert "UNSET" in html, "an unconfigured ceiling must read as unset, not armed"

    monkeypatch.setenv("TT_GENERATION_UNIT_COST", "0.40")
    monkeypatch.setenv("TT_MAX_BATCH_SPEND", "25.00")
    with Database(str(tmp_path / "w2.db")) as db:
        html = page_launch(db)
    assert "$0.40/clip" in html and "$25.00" in html


def test_launch_page_surfaces_unrecovered_paid_jobs(tmp_path):
    """Money already spent on jobs that never landed must be visible, not silent."""
    from tt_engine.web.server import page_launch
    from tt_engine.db import models
    with Database(str(tmp_path / "w.db")) as db:
        db.upsert_product(models.Product(id="P1", name="Thing", category="home"))
        db.upsert_creative(models.Creative(
            id="C1", product_id="P1", format="UGC", hook="h", hook_type="t",
            soul_id="s", asset_url=None, status="generating",
            meta={"aigc_disclosure": "AI", "job_id": "job-1"}))
        html = page_launch(db)
    assert "paid for have not landed" in html
    assert "creative-recover" in html
    assert "pays twice" in html


def test_launch_is_in_the_nav():
    from tt_engine.web.render import _NAV
    assert ("Launch", "/launch") in _NAV


# ── Performance and research: judged on contribution profit, never on views ───────
_ADS_CSV = """Date,Video ID,Video title,Cost,Impressions,Clicks,SKU orders,Gross revenue
2026-12-15,7301,P-SOURDOUGHLAME-C01-H1 fit check,25.00,4100,62,2,69.98
2026-12-16,7302,unboxing first look,18.50,3000,21,0,0
2026-12-17,7303,comparison,41.00,6100,120,4,139.96
"""


def test_performance_page_without_results_says_how_to_start(server):
    status, body = _get(server, "/performance")
    assert status == 200
    assert "No ad results yet" in body and "import-ads" in body
    assert "contribution profit" in body


def test_performance_page_judges_products_and_videos_on_profit(tmp_path):
    from tt_engine.performance.ads_import import import_ads_csv
    from tt_engine.web.server import page_performance
    csv = tmp_path / "ads.csv"
    csv.write_text(_ADS_CSV)
    with Database(str(tmp_path / "w.db")) as db:
        seed.seed_sample(db)
        pipeline.daily(db)
        import_ads_csv(db, str(csv), product_id="P-SOURDOUGHLAME")
        html = page_performance(db, today="2026-12-18")
    for label in ("contribution profit", "ad spend", "revenue", "ROAS", "cost per order",
                  "products tested", "click-through rate", "conversion rate",
                  "refund rate"):
        assert label in html, f"missing KPI {label}"
    assert "$84.50" in html                       # summed spend
    assert "Best videos" in html and "P-SOURDOUGHLAME-V7303" in html
    assert "-$18.50" in html                      # a losing video reads as a loss
    assert 'class="chip KILL"' in html or 'class="chip WATCH"' in html
    assert "Break-even" in html and "never changes budgets" in html


def test_research_page_ranks_worth_testing_first(server):
    status, body = _get(server, "/research")
    assert status == 200
    assert 'class="chip TEST"' in body
    assert 'class="chip KILL"' in body            # SKIP borrows the red tone
    assert body.index("P-SOURDOUGHLAME") < body.index("P-CHEAPCABLE")
    assert "popular, not profitable" in body
    assert "/research?id=P-SOURDOUGHLAME" in body


def test_research_dossier_shows_criteria_sources_and_404s(server):
    status, body = _get(server, "/research?id=P-SOURDOUGHLAME")
    assert status == 200
    assert "The 12 criteria" in body and "Verified:" in body
    for field in ("Estimated demand", "Competition", "Profit margin", "Selling price",
                  "Sourcing cost", "Target audience", "Risks"):
        assert field in body, f"missing {field}"
    assert "third-party estimate" in body and "your number" in body
    assert "`" not in body.split("<main", 1)[-1].split("<script", 1)[0]

    status, _ = _get(server, "/research?id=NOPE")
    assert status == 404


def test_performance_and_research_are_in_the_nav():
    from tt_engine.web.render import _NAV
    assert ("Performance", "/performance") in _NAV
    assert ("Research", "/research") in _NAV
