"""The local dashboard — everything on one site, served from the SQLite DB on your own
machine. Stdlib http.server only: no framework, no build step, no external assets, so it
runs on an offline desk server with `python -m tt_engine.cli serve`.

Read-only by design: the dashboard SHOWS state and hands you the exact command for every
next action. Anything that spends money (creative --confirm, ad launches) stays a
deliberate CLI step — a browser tab must never be one accidental click away from spend.
"""

from __future__ import annotations

import re

from datetime import date as _date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from .. import pipeline
from ..capital import plan_capital, plan_pod
from ..config import CONFIG
from ..db import Database
from ..guide import all_steps, next_step
from ..playbook import STEPS, VERIFIED_DATE, all_sources, current_phase, overall, progress
from ..reports.scorecard import render_scorecard, verdict
from ..validation import KILL_HOURS, hours_below_breakeven, summarize_tests
from .render import (
    avatar, chip, cmd_code, empty_state, esc, kpi, md_to_html, meter, page,
    sparkline, stage_chip, stage_words, table, toc,
)

# Pricing verified 2026-07-09 via live web research — reverify before budgeting against
# it, these platforms change plans/pricing often. See docs/OPERATING.md for sources.
CREATOR_LINKS = [
    ("TikTok Shop Affiliate Center", "https://affiliate-us.tiktok.com",
     "Free. Open collaboration + targeted invites — the main channel for TikTok Shop "
     "affiliates; you only pay the commission rate you set, per sale."),
    ("TikTok Creator Marketplace", "https://creatormarketplace.tiktok.com",
     "Free to browse. TikTok's official creator search (audience size, engagement, "
     "categories)."),
    ("Collabstr", "https://collabstr.com",
     "Free to browse, 10% fee on bookings. Pro $299/mo or Premium $399/mo for advanced "
     "features. Good default starting point — no minimum spend."),
    ("Fiverr — UGC videos", "https://www.fiverr.com/search/gigs?query=ugc%20tiktok%20video",
     "Pay-per-gig, no subscription. Cheapest tier — good for volume-testing hooks "
     "before paying premium creators."),
    ("Billo", "https://billo.app",
     "~$99+/video, buy packs from a balance, bulk discounts. No monthly minimum."),
    ("Twirl", "https://www.twirl.so",
     "Self-serve from ~$325/video (full usage rights). Managed service from "
     "~$2,560/campaign if you want strategy support included."),
    ("Insense", "https://insense.pro",
     "Self-service plan from ~$500/mo (billed quarterly), + a 7–20% marketplace fee on "
     "creator payments depending on tier. Higher commitment — better once you know your "
     "angle works and want to scale UGC volume."),
    ("Upwork — UGC creators", "https://www.upwork.com/services/ugc",
     "Pay-per-project or hourly, no platform subscription. Best for a longer-term "
     "creator relationship once you've found someone who converts."),
]


def _f(q: dict, key: str, default: float) -> float:
    try:
        return float(q.get(key, [None])[0])
    except (TypeError, ValueError):
        return default


def _i(q: dict, key: str, default: int) -> int:
    return int(_f(q, key, default))


# ── page builders (pure: Database in, HTML out) ─────────────────────────────────
def page_overview(db: Database) -> str:
    scores = db.board()
    body = ["<h1>Overview</h1>"]

    attack = sum(1 for s in scores if s.gates_passed and s.total >= CONFIG.score_threshold)
    live_tests = {t.creative_id.rsplit("-", 1)[0] for p in db.all_products()
                  for t in db.tests_for_product(p.id)}
    pb_done, pb_total = overall(db)
    body.append("<div class=kpis>"
                + kpi(str(len(scores)), "products scored")
                + kpi(str(attack), "ready to test")
                + kpi(str(len(live_tests)), "tests running")
                + kpi(f"{CONFIG.score_threshold:.0f}", "score needed to test")
                + kpi(f"{pb_done}/{pb_total}", "setup steps done")
                + "</div>")

    where = current_phase(db)
    if where:
        body.append(f"<blockquote>Business playbook: <b>{esc(where.name)}</b> "
                    f"({where.done_count}/{where.total}) — "
                    f"<a href='/playbook'>open the full checklist →</a></blockquote>")

    body.append("<h2>What to do next</h2><div class=panel>")
    steps = all_steps(db)
    if not steps:
        body.append(empty_state("📥", "Nothing in the pipeline yet — import a CSV or add "
                    "a product to get started.",
                    cmd_code("python -m tt_engine.cli import-csv exports/kalodata.csv "
                             "--source kalodata")))
    else:
        # Many products often share the exact same next step (e.g. 30 demo products all
        # "need daily metrics"). Rendering 12 byte-identical rows is noise; collapse any
        # stage with 3+ products into one summary row with links to each, and show the
        # genuinely distinct steps individually.
        from collections import OrderedDict
        groups: "OrderedDict[str, list]" = OrderedDict()
        for s in steps:
            groups.setdefault(s.stage, []).append(s)
        shown = 0
        for stage, members in groups.items():
            if shown >= 12:
                break
            if len(members) >= 3:
                links = " ".join(
                    f"<a href='/product?id={esc(m.product_id)}'>{esc(m.product_id)}</a>"
                    for m in members[:24])
                cmd = (f"<div class=cmd>{cmd_code(members[0].command)}</div>"
                       if members[0].command else "")
                body.append(
                    f"<div class=step><span class='chip info' title='{esc(stage)}'>"
                    f"{esc(stage_words(stage))}</span> "
                    f"<b>{len(members)} products</b> — {esc(members[0].action)}"
                    f"<div class=mut style='margin-top:6px;line-height:2'>{links}</div>"
                    f"{cmd}</div>")
                shown += 1
            else:
                for s in members:
                    if shown >= 12:
                        break
                    cmd = (f"<div class=cmd>{cmd_code(s.command)}</div>"
                           if s.command else "")
                    body.append(
                        f"<div class=step><a href='/product?id={esc(s.product_id)}'>"
                        f"<b>{esc(s.product_id)}</b></a> "
                        f"<span class='chip info' title='{esc(s.stage)}'>"
                        f"{esc(stage_words(s.stage))}</span> "
                        f"{esc(s.action)}{cmd}</div>")
                    shown += 1
    body.append("</div>")

    # ── Autopilot: the approval-gated automation queue ─────────────────────────
    pending = db.autopilot_actions(status="pending")
    body.append("<h2>Autopilot</h2><div class=panel>")
    body.append("<p>The engine suggests the next step; <b>nothing happens until you say yes</b>. "
                "<a href='/autopilot/run'>↻ Suggest next steps</a></p>"
                "<p class=mut>Free steps you can approve right here. Anything that spends "
                "money is terminal-only, always.</p>")
    if pending:
        rows = []
        for i in pending:
            if i["kind"] == "decision":
                act = (f"<a href='/autopilot/approve?id={i['id']}'><b>select ✓</b></a> · "
                       f"<a href='/autopilot/reject?id={i['id']}'>pass</a>")
            elif i["kind"] == "internal":
                act = (f"<a href='/autopilot/approve?id={i['id']}'>approve ▶</a> · "
                       f"<a href='/autopilot/reject?id={i['id']}'>reject</a>")
            elif i["kind"] == "external":
                act = (f"<span class=warn>spends money</span> — "
                       f"<code>autopilot approve {i['id']}</code> (CLI only)")
            else:
                act = "<span class=mut>yours to do — clears itself when done</span>"
            rows.append([f"#{i['id']}",
                         (f"<a href='/product?id={esc(i['product_id'])}'>"
                          f"{esc(i['product_id'])}</a>" if i["product_id"] else "—"),
                         esc(i["stage"]), esc(i["description"][:90]), act])
        body.append(table(["#", "Product", "Step", "What it does", "Decision"], rows))
    else:
        body.append(empty_state("🤖", "Queue is empty.",
                    "<a class=btn href='/autopilot/run'>↻ Propose next steps</a>"))
    body.append("</div>")

    # ── Test queue: ranked by expected dollars, not points ─────────────────────
    from ..selection import rank_for_test
    srs = [sr for sr in (pipeline.score_stored(db, s.product_id) for s in scores) if sr]
    if srs:
        ranked = rank_for_test(srs)
        body.append("<h2>Test queue — ranked by expected value</h2><div class=panel>")
        rows = []
        for sr in ranked[:8]:
            sel, sid = sr.selection, sr.breakdown.score.product_id
            if sel.ev.eligible:
                ev_cell = f"<b>${sel.ev.ev:+,.0f}</b>"
                p_cell = f"{sel.ev.p_win:.0%}"
                fit_tag = (f" · AI-fit {sel.fit.score:.0%} ({sel.fit.band})"
                           if sel.fit else "")
                note = f"<span class=mut>fund in this order{esc(fit_tag)}</span>"
            else:
                ev_cell, p_cell = "—", "—"
                note = f"<span class=warn>{esc(sel.ev.reason)}</span>"
            needed = sel.ceiling.products_needed_for_100k
            rows.append([
                f"<a href='/product?id={esc(sid)}'>{esc(sid)}</a>",
                ev_cell, p_cell,
                f"${sel.ceiling.ceiling_monthly:,.0f}",
                f"×{needed}" if needed else "—",
                note,
            ])
        body.append(table(["Product", "EV / $200 test", "p(win)", "Ceiling $/mo",
                           "→ $100k mo", "Why / blocker"], rows, num_cols={1, 2, 3}))
        body.append("<p class=mut>EV = p(win)·payoff − p(lose)·loss at the TRUE fee "
                    "stack (referral + payment + affiliate). It orders the queue; the "
                    "48h kill timer still decides what happens after money moves. "
                    "<b>×N</b> = products of this ceiling needed for a $100k month "
                    "(<code>scale</code> shows that month itemized).</p></div>")

    body.append("<h2>Ranked board</h2><div class=panel>")
    if scores:
        rows = []
        for s in scores:
            p = db.get_product(s.product_id)
            v = verdict(s.gates_passed, s.total)
            rows.append([
                f"<a href='/product?id={esc(s.product_id)}'>{esc(s.product_id)}</a>",
                esc(p.name if p else "—"),
                f"{s.total:.0f}", chip(v),
                f"~{s.window_days:.0f}d" if s.window_days else "—",
                esc(", ".join(s.gate_failures)) or "<span class=mut>clear</span>",
            ])
        body.append(table(["Product", "Name", "Score", "Verdict", "Window", "Gate failures"],
                          rows, num_cols={2}))
    else:
        body.append("<p class=mut>No scores yet — run <code>daily</code> after importing data.</p>")
    body.append("</div>")
    return page("Overview", "".join(body), "/")


UPLOAD_DIR = "uploads"
_MAX_UPLOAD = 200 * 1024 * 1024      # matches restyle.MAX_BASE_MB


def parse_multipart(body: bytes, content_type: str) -> dict:
    """Minimal multipart/form-data parser for one small form + one file.

    Written out rather than using `cgi.FieldStorage`, which is deprecated in 3.11 and
    gone in 3.13. Scope is deliberately narrow: this serves a local single-user
    dashboard, not the open internet.

    Returns {field: str} plus {"__file__": (filename, bytes)} when a file part exists.
    """
    out: dict = {}
    marker = "boundary="
    if marker not in content_type:
        return out
    boundary = content_type.split(marker, 1)[1].strip().strip('"')
    sep = b"--" + boundary.encode()

    for part in body.split(sep):
        if not part or part in (b"--\r\n", b"--", b"\r\n"):
            continue
        head, _, data = part.partition(b"\r\n\r\n")
        if not _:
            continue
        data = data.rstrip(b"\r\n")
        headers = head.decode("utf-8", "replace")
        disp = next((l for l in headers.splitlines()
                     if l.lower().startswith("content-disposition")), "")
        if 'name="' not in disp:
            continue
        name = disp.split('name="', 1)[1].split('"', 1)[0]
        if 'filename="' in disp:
            filename = disp.split('filename="', 1)[1].split('"', 1)[0]
            if filename and data:
                out["__file__"] = (filename, data)
        else:
            out[name] = data.decode("utf-8", "replace")
    return out


def save_upload(filename: str, data: bytes, directory: str = UPLOAD_DIR) -> str:
    """Write an uploaded clip to disk under a safe name. Returns the path."""
    import re as _re
    from pathlib import Path as _Path

    # Never trust a client-supplied filename: strip directories and anything that
    # isn't a plain name character, so a crafted name can't escape the directory.
    base = _Path(filename).name
    safe = _re.sub(r"[^A-Za-z0-9._-]", "_", base)[:80] or "upload.mp4"
    target = _Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    dest = target / safe
    n = 1
    while dest.exists():                       # never silently overwrite a base clip
        dest = target / f"{_Path(safe).stem}-{n}{_Path(safe).suffix}"
        n += 1
    dest.write_bytes(data)
    return str(dest.resolve())


def page_restyle(db: Database, job_id: str = "", msg: str = "") -> str:
    """Upload your own footage and restyle everything around the product."""
    from ..creative import restyle as rs

    if job_id:
        job = rs.load(db, int(job_id)) if job_id.isdigit() else None
        if job is None:
            return page("Restyle", "<h1>No such restyle job</h1>"
                        "<p><a href='/restyle'>← back</a></p>", "/restyle")
        body = [f"<h1>Restyle #{job.id}</h1>",
                f"<p class=mut>{esc(job.product_id)} · base "
                f"<code>{esc(job.base_name)}</code> · <b>{esc(job.status)}</b></p>"]
        body.append("<div class=panel><p class=label>What changes</p><ul>"
                    + "".join(f"<li><b>{esc(k)}</b> → {esc(v)}</li>"
                              for k, v in job.changes.items())
                    + (f"<li><b>actor</b> → {esc(job.actor_slug)}</li>"
                       if job.actor_slug else "")
                    + "</ul></div>")
        body.append("<div class=panel><p class=label>Preserved exactly</p><ul>"
                    + "".join(f"<li>{esc(p)}</li>" for p in rs.PRESERVED)
                    + "</ul></div>")
        body.append("<div class=panel><p class=label>Assembled prompt — read before "
                    "you spend</p><pre>" + esc(rs.build_prompt(job)) + "</pre></div>")
        if job.status == "draft":
            body.append(f"<p><a href='/restyle/approve?id={job.id}'>Approve this job →"
                        "</a>  <span class=mut>(approving spends nothing; generation is "
                        "a separate confirmed step)</span></p>")
        else:
            body.append("<blockquote>Approved. Generate from the CLI, where the spend "
                        f"confirmation lives: <code>restyle generate {job.id} --confirm"
                        "</code></blockquote>")
        body.append("<p><a href='/restyle'>← all restyle jobs</a></p>")
        return page(f"Restyle #{job.id}", "".join(body), "/restyle")

    products = db.all_products()
    body = ["<h1>Restyle</h1>",
            "<p>Film the real product yourself. AI changes the person, the wall and the "
            "room — <b>your product and how it moves stay exactly as you shot them.</b></p>"
            "<p class=mut>Real weight and real hands are what fully-generated video gets "
            "wrong. This keeps them.</p>"]

    if msg:
        body.append(f"<blockquote>{esc(msg)}</blockquote>")

    if not products:
        body.append("<div class=panel><p>Add a product first — a restyle attaches to "
                    "the product it is selling.</p><pre><code>python -m tt_engine.cli "
                    "add --name \"Doorway Pull Up Bar\" --category fitness --price 34.99"
                    "</code></pre></div>")
        return page("Restyle", "".join(body), "/restyle")

    opts = "".join(f"<option value='{esc(p.id)}'>{esc(p.name[:52])}</option>"
                   for p in products)
    try:
        from ..creative.persona import load_personas
        actors = load_personas()
    except Exception:
        actors = []
    actor_opts = "<option value=''>— no actor swap —</option>" + "".join(
        f"<option value='{esc(a.slug)}'>{esc(a.name)}</option>" for a in actors)

    body.append(
        "<div class=panel><p class=label>New restyle</p>"
        "<form class='calc wide' method=post action='/restyle/new' "
        "enctype='multipart/form-data'>"
        f"<label>product<select name=product_id>{opts}</select></label>"
        "<label>your video<input type=file name=video accept='video/*' required></label>"
        f"<label>actor<select name=actor>{actor_opts}</select></label>"
        "<label>wall<input name=wall placeholder='soft sage green, matte'></label>"
        "<label>room<input name=room placeholder='sunlit bedroom doorway'></label>"
        "<label>wardrobe<input name=wardrobe placeholder='grey hoodie'></label>"
        "<label>lighting<input name=lighting placeholder='morning window light'></label>"
        "<label class=check><input type=checkbox name=own value='1' required>"
        "<span>This is my own footage</span></label>"
        "<button type=submit>Create draft</button>"
        "</form>"
        "<p class=mut>Creating a draft spends nothing. You read the assembled prompt, "
        "approve it, and only then confirm generation.</p></div>")

    body.append("<blockquote><b>The base video must be yours.</b> Restyling someone "
                "else's ad is copying their copyrighted footage and often a real "
                "person's likeness — swapping the actor and the wall does not change "
                "that. <b>The product is never restylable</b> either: changing it "
                "misrepresents what the buyer receives.</blockquote>")

    jobs = db.restyle_jobs()
    if jobs:
        rows = [[f"<a href='/restyle?id={j['id']}'>#{j['id']}</a>",
                 esc(j["product_id"][:28]),
                 f"<code>{esc(Path(j['base_video']).name[:26])}</code>",
                 esc(", ".join(sorted(j["changes"])) or "—"),
                 f"<span class='chip {'TEST' if j['status'] != 'draft' else 'info'}'>"
                 f"{esc(j['status'])}</span>"] for j in jobs]
        body.append("<h2>Your restyle jobs</h2><div class=panel>"
                    + table(["job", "product", "base clip", "changes", "status"], rows)
                    + "</div>")

    body.append("<h2>Filming a base clip worth restyling</h2><div class=panel>"
                + md_to_html(rs.render_guide().split("## Shoot", 1)[1]
                             .split("## Then", 1)[0].replace("  ", ""))
                + "</div>")
    return page("Restyle", "".join(body), "/restyle")


def page_profit(db: Database, target: float = 400_000.0) -> str:
    """The profit target, the levers, and the portfolio math behind 'always profitable'."""
    from .. import profit as pf
    from ..creative import spend

    clip = spend.unit_cost()
    blended = pf.plan_profit(target, 24, pf.BLENDED_MARGIN)
    organic = pf.plan_profit(target, 24, pf.ORGANIC_MARGIN)
    plan = pf.screening_plan(1180.0, clip)

    body = [f"<h1>${target:,.0f} profit</h1>",
            "<p class=mut>What the target actually requires, and the four levers that "
            "decide whether it happens.</p>"]

    body.append("<blockquote><b>No product-testing business is profitable on every "
                "test.</b> You are paying to discover which products sell, and discovery "
                "costs money on the ones that don't. What is achievable is <b>portfolio "
                "profitability</b>: make the losses cheap, the attempts many, the wins "
                "big, and the kills fast — then one winner pays for every loser that "
                "found it. That is a solvable problem, and it is what this page "
                "computes.</blockquote>")

    # ── The margin lever, stated as the headline it is ────────────────────────
    saved = blended.revenue_total - organic.revenue_total
    body.append("<div class=kpis>"
                + kpi(f"${organic.revenue_total/1e6:.2f}M", "revenue at 35% margin")
                + kpi(f"${blended.revenue_total/1e6:.2f}M", "revenue at 16% margin")
                + kpi(f"${saved/1e6:.2f}M", "less to build")
                + kpi(f"~{organic.orders_per_day:.0f}/day", "orders at 35%")
                + "</div>")

    body.append("<div class=panel><p class=label>Same profit, two margins</p>"
                + table(["", "blended 16%", "organic-first 35%"], [
                    ["monthly revenue needed",
                     f"${blended.monthly_revenue:,.0f}", f"${organic.monthly_revenue:,.0f}"],
                    ["cumulative revenue",
                     f"${blended.revenue_total:,.0f}", f"${organic.revenue_total:,.0f}"],
                    ["orders / day",
                     f"~{blended.orders_per_day:.0f}", f"~{organic.orders_per_day:.0f}"],
                    ["concurrent winners",
                     f"~{blended.winners_needed}", f"~{organic.winners_needed}"],
                ], num_cols={1, 2})
                + "<p class=mut><b>Margin is not a detail — it is most of the mountain.</b> "
                "Making your own content instead of paying creators or affiliates is the "
                "single largest lever in the business, and it is entirely under your "
                "control. It is what the AI creator roster is for.</p></div>")

    # ── Shots on goal: the honest version of "always profitable" ──────────────
    counts = [1, 3, 5, 7, 10, 14, 20]
    bars = []
    for n in counts:
        p = pf.p_at_least_one(pf.P_WIN_COLD, n)
        cls = "good" if p >= 0.90 else ("warn" if p >= 0.65 else "bad")
        bars.append(
            f"<div class=oddsrow><span class=oddsn>{n} tests</span>"
            f"<div class=bar><i class={cls} style='width:{p*100:.0f}%'></i></div>"
            f"<span class='oddsp {cls}'>{p:.0%}</span></div>")
    body.append("<h2>Shots on goal</h2><div class=panel>"
                + f"<p class=label>P(at least one winner) at a {pf.P_WIN_COLD:.0%} hit rate</p>"
                + "".join(bars)
                + "<p class=mut>One test is a coin flip you lose four times out of five. "
                "Fourteen cheap tests make a winner ~95% likely. The strategy is not to "
                "pick better than everyone else — it is to <b>afford more attempts</b> "
                "than they can.</p></div>")

    # ── Screening: how you afford those attempts ──────────────────────────────
    body.append("<h2>How you afford more attempts</h2><div class=panel>")
    if plan.clip_cost is None:
        body.append("<p>Generation cost is <b>UNPRICED</b>. Set "
                    "<code>TT_GENERATION_UNIT_COST</code> to your real per-clip cost and "
                    "this computes how many candidates your budget can screen before "
                    "paying for traffic.</p>")
    else:
        body.append(table(["", "cold — pay to find out", "organic screen first"], [
            ["candidates reached", f"{plan.baseline_tests}",
             f"<b>{plan.candidates_screened}</b>"],
            ["paid tests", f"{plan.baseline_tests}", f"{plan.paid_tests}"],
            ["cost to reject a loser", f"~${pf.KILLED_TEST_LOSS:.0f}",
             f"<b>~${plan.screen_cost/max(1, plan.candidates_screened):.2f}</b>"],
            ["P(at least one winner)", f"{plan.baseline_p_any:.0%}",
             f"<b class=good>{plan.p_any_winner:.0%}</b>"],
        ], num_cols={1, 2}))
        body.append(f"<p class=mut>Same ${plan.budget:,.0f}. "
                    f"<b>{plan.improvement:+.0%}</b> on the odds of finding a winner — "
                    "by rejecting losers for the price of four clips instead of a full "
                    "paid test, then paying only to amplify what already earned views.</p>")
    body.append("</div>")

    body.append("<h2>The levers, ranked</h2>")
    for lever in pf.levers(target, 24):
        body.append(f"<div class=panel><p class=label>{esc(lever.name)}</p>"
                    f"<p><b>{esc(lever.effect)}</b></p>"
                    f"<p class=mut>{esc(lever.detail)}</p>"
                    f"<p class=fix><b>DO</b> {esc(lever.how)}</p></div>")

    body.append("<blockquote><b>What this does not promise.</b> Not that any individual "
                "test profits — most will not. Not that month one profits — it is planned "
                f"to lose about $247. Not that ${target:,.0f} arrives in 24 months; it is a "
                "target that tells you what scale is required, not a forecast that it "
                "happens. The hit rate and screening rates are <b>assumptions</b> — measure "
                "them against your first 20 candidates and replace them.</blockquote>")
    body.append("<p class=mut>Full detail: <code>python -m tt_engine.cli profit</code></p>")
    return page("Profit", "".join(body), "/profit")


def page_catalog(db: Database, category: str = "") -> str:
    """Your supplier's catalog, ranked on supply economics — a research shortlist."""
    from ..sourcing import catalog as cat

    picks = cat.rank(db, top=60, category=category)
    have_demand = {p.id for p in db.all_products() if db.metrics_for(p.id)}

    body = ["<h1>Catalog</h1>",
            "<p>Your supplier's products, ranked on cost, shipping speed and US "
            "warehouse.</p>"
            "<p class=mut><b>This does not tell you what sells.</b> A supplier list "
            "knows prices, not demand — there is no demand term here. Treat it as a "
            "research shortlist, not a list of things to test.</p>"]

    if not picks:
        body.append(
            "<div class=panel><p class=label>Nothing imported yet</p>"
            "<p>Export your catalog from your supplier's own dashboard (CJ, Zendrop, "
            "AutoDS and Spocket all offer CSV export), then:</p>"
            "<pre><code>python -m tt_engine.cli catalog import catalog.csv "
            "--source cj</code></pre>"
            "<p class=mut>Columns are matched case-insensitively across the common "
            "spellings. Anything unmatched can be remapped with "
            "<code>--map \"Their Header=cost\"</code>. Rows without a parseable cost "
            "are reported, never silently dropped — the engine will not invent a "
            "landed cost.</p></div>")
        return page("Catalog", "".join(body), "/catalog")

    researched = len([c for c in picks if c.product.id in have_demand])
    us = len([c for c in picks if c.supplier.us_warehouse])
    fast = len([c for c in picks if c.supplier.ship_days <= 5])
    body.append("<div class=kpis>"
                + kpi(f"{len(picks)}", "candidates")
                + kpi(f"{us}", "US warehouse")
                + kpi(f"{fast}", "ship ≤5 days")
                + kpi(f"{researched}/{len(picks)}", "have demand data")
                + "</div>")

    if researched < len(picks):
        body.append(f"<blockquote><b>{len(picks) - researched} of {len(picks)} have no "
                    "demand data.</b> Until they do, none can reach a TEST verdict — "
                    "that gate is deliberate. A cheap product with a fat theoretical "
                    "margin and no demand is the most common way a new store dies. "
                    "Pick three, research real demand on each, then import what you "
                    "find.</blockquote>")

    cats = sorted({p.category for p in db.all_products() if p.category})
    if cats:
        links = " · ".join(
            f"<a href='/catalog?category={esc(c)}'>{esc(c)}</a>"
            if c != category else f"<b>{esc(c)}</b>" for c in cats)
        allc = "<b>all</b>" if not category else "<a href='/catalog'>all</a>"
        body.append(f"<div class=panel><p class=label>Category</p>{allc} · {links}</div>")

    rows = []
    for c in picks:
        demand = ("<span class='chip TEST'>has demand data</span>"
                  if c.product.id in have_demand
                  else "<span class='chip WATCH'>needs research</span>")
        flags = ("<br>".join(f"<span class=bad>⚠ {esc(b)}</span>" for b in c.blockers)
                 or "<span class=mut>" + esc("; ".join(c.reasons)) + "</span>")
        rows.append([
            f"<b>{c.supply_score:.1f}</b>",
            f"<a href='/product?id={esc(c.product.id)}'>{esc(c.product.name[:52])}</a>"
            f"<br><span class=mut>{esc(c.product.category)}</span>",
            f"${c.landed:.2f}",
            f"${c.target_price:.2f}",
            f"{c.supplier.ship_days:.0f}d"
            + (" <span class='chip TEST'>US</span>" if c.supplier.us_warehouse else ""),
            demand,
            flags,
        ])
    body.append("<div class=panel>" + table(
        ["supply", "product", "landed", "target price", "ship", "demand", "read"],
        rows, num_cols={0, 2, 3}) + "</div>")

    body.append("<p class=mut>Target price is landed × 3.5 — the multiple that leaves "
                "room for the fee stack plus a CAC. It is a sanity check on whether the "
                "product can support paid traffic at all, not a pricing recommendation; "
                "price off the margin floor in <code>scorecard</code> once real demand "
                "data is in.</p>")

    # Prohibited items are excluded from the ranking (they cannot be listed at all),
    # but shown here so the exclusion is transparent — not a silent drop.
    banned = cat.prohibited_products(db)
    if banned:
        rows = [[esc(p.name[:52]), esc(p.category),
                 f"<span class='chip KILL'>cannot be listed</span>", esc(why)]
                for p, why in banned]
        body.append("<h2>Excluded — prohibited category</h2>"
                    "<div class='panel sev sev-critical'>"
                    "<p class=mut>These have supplier quotes but are on TikTok Shop's "
                    "<b>permanently-prohibited</b> list. This is a compliance wall, not a "
                    "MOQ or shipping issue — no margin makes them sellable. They are kept "
                    "out of the ranking above.</p>"
                    + table(["product", "category", "status", "why"], rows) + "</div>")
    return page("Catalog", "".join(body), "/catalog")


def _how_block(step_id: str) -> str:
    """Instructions for one step, collapsed by default — the checklist stays scannable
    and the how-to is one click away, rather than a wall of text on every row."""
    from ..howto import how_to
    steps, done = how_to(step_id)
    if not steps:
        return ""
    items = "".join(f"<li>{esc(s)}</li>" for s in steps)
    done_line = (f"<p class=how-done><b>done when</b>{esc(done)}</p>" if done else "")
    return ("<details class=how><summary>How to do this</summary>"
            f"<div class=how-body><ol>{items}</ol>{done_line}</div></details>")


_SEV_CLASS = {"critical": "KILL", "warning": "WATCH", "info": "info", "good": "TEST"}


def page_shop(db: Database, pid: str = "") -> Optional[str]:
    """Make the shop: the one-time setup only the operator can do, and a copy-ready
    listing kit per product. Nothing here submits anything — you paste it in."""
    from ..economics.calculator import FEE_RATE, MARGIN_FLOOR, MARGIN_TARGET
    from ..shop import EXAMPLE_COMMISSION, SHOP_SETUP, build_listing

    if pid:
        kit = build_listing(db, pid)
        if kit is None:
            return None
        body = [f"<h1>Listing kit — {esc(kit.product.name)}</h1>",
                "<p class=mut>Everything that goes into the TikTok Shop listing, ready "
                "to copy. Fill every <b>[bracket]</b> from the sample in your hands and "
                "the supplier's spec sheet — never from a guess. A guessed fact is how "
                "“not as described” returns start.</p>"]
        if kit.blockers:
            body.append("<div class='panel sev sev-critical'><p><b>Don't list yet</b></p>"
                        + "".join(f"<p class=mut>{esc(b)}</p>" for b in kit.blockers)
                        + "</div>")
        body.append("<h2>Title — pick one</h2><div class=panel>"
                    + "".join(f"<pre>{esc(t)}</pre>" for t in kit.titles)
                    + "<p class=mut>Put the words a buyer would search for first.</p>"
                    "</div>")
        body.append("<h2>Selling points</h2><div class=panel><pre>"
                    + esc("\n".join(kit.selling_points)) + "</pre></div>")
        body.append(f"<h2>Description</h2><div class=panel><pre>{esc(kit.description)}"
                    "</pre></div>")
        body.append("<h2>Price</h2><div class=panel>")
        if kit.price is None:
            body.append("<p>No landed cost yet, so no honest price.</p><p>"
                        + cmd_code(f"python -m tt_engine.cli add-supplier {pid} "
                                   "--cost X --ship-cost Y --ship-days N") + "</p>")
        else:
            pr = kit.price
            body.append(f"<p class=mut>Landed cost ${pr.landed:.2f} · referral fee "
                        f"{FEE_RATE:.0%}</p>")
            # Short labels so the table fits a phone without sideways scrolling.
            body.append(table(
                ["Margin", "Price", f"+{EXAMPLE_COMMISSION:.0%} to creators"],
                [[f"Floor {MARGIN_FLOOR:.0%}", f"${pr.floor:.2f}",
                  f"${pr.floor_with_aff:.2f}"],
                 [f"Target {MARGIN_TARGET:.0%}", f"${pr.target:.2f}",
                  f"${pr.target_with_aff:.2f}"]], num_cols={1, 2}))
            body.append("".join(f"<p class=mut>• {esc(n)}</p>" for n in pr.notes))
        body.append("</div>")
        body.append("<h2>Photos — shoot these on the real sample</h2><div class=panel><ol>"
                    + "".join(f"<li><b>{esc(shot)}</b> — {esc(why)}</li>"
                              for shot, why in kit.photos)
                    + "</ol><p class=mut>Listing video: the real demo clip from the "
                    "production runbook — it's already shot.</p></div>")
        body.append("<h2>Fields only you can fill</h2><div class=panel>"
                    "<ul style='list-style:none;padding-left:4px'>"
                    + "".join(f"<li>☐ {esc(f)}</li>" for f in kit.you_fill)
                    + "</ul></div>")
        if kit.flagged:
            body.append("<div class='panel sev sev-warning'><p><b>Rewrite before "
                        "publishing</b></p>"
                        + "".join(f"<p class=mut>{esc(c.summary)} → “{esc(c.text)}”</p>"
                                  for c in kit.flagged) + "</div>")
        body.append(f"<p class=mut><a href='/product?id={esc(pid)}'>← back to the "
                    f"product</a> · <a href='/shop'>all listings</a> · terminal: "
                    f"<code>python -m tt_engine.cli shop {esc(pid)}</code></p>")
        return page(f"Listing — {kit.product.name}", "".join(body), "/shop")

    body = ["<h1>Shop</h1>",
            "<p>The engine can't open the shop for you, and won't: the application is "
            "your ID, your EIN and your bank account. What it does is draft everything "
            "that goes <i>into</i> the shop, so you only paste and check.</p>",
            "<h2>One-time setup — only you can do these</h2><div class=panel><ol>"]
    body += [f"<li><b>{esc(step)}</b> — {esc(how)}</li>" for step, how in SHOP_SETUP]
    body.append("</ol></div><h2>Listing kits</h2>")
    products = db.all_products()
    if not products:
        body.append(empty_state("🏷", "No products yet. Paste a few in and each one "
                                "gets a listing kit here.",
                                "<a href='/search'>Add products →</a>"))
    else:
        rows = []
        for prod in products:
            kit = build_listing(db, prod.id)
            state = ("<span class=good>ready to list</span>" if kit.ready else
                     f"<span class=mut>{esc(kit.blockers[0])}</span>")
            rows.append([f"<a href='/shop?id={esc(prod.id)}'>{esc(prod.name)}</a>",
                         esc(prod.category), state])
        body.append("<div class=panel>" + table(["Product", "Category", "Status"], rows)
                    + "</div>")
    return page("Shop", "".join(body), "/shop")


def page_audit(db: Database) -> str:
    """The auditor agent: every deterministic check, ranked, with the fix command."""
    from ..agent import audit
    from ..agent.auditor import _RANK

    report = audit(db)
    sev_counts = {s: len([f for f in report.findings if f.severity == s])
                  for s in ("critical", "warning", "info", "good")}

    body = ["<h1>Audit</h1>",
            "<p class=mut>Every check the engine can run against your real data, worst "
            "first. The checks are plain arithmetic, so they can't be wrong about a "
            "number. The AI comment at the top only adds priority — it can never "
            "remove a problem.</p>"]

    body.append("<div class=kpis>"
                + kpi(f"{report.score}", "readiness")
                + kpi(f"{sev_counts['critical']}", "critical")
                + kpi(f"{sev_counts['warning']}", "warning")
                + kpi(f"{len(report.findings)}", "checks reporting")
                + "</div>")

    if report.judgment:
        label = ("Claude's read" if report.judgment_mode == "llm"
                 else "Priority read (offline — deterministic ordering)")
        body.append(f"<div class=panel><p class=label>{esc(label)}</p><pre "
                    f"class=judgment>{esc(report.judgment)}</pre></div>")

    ordered = sorted(report.findings, key=lambda f: (_RANK[f.severity], f.domain))
    by_domain: dict[str, list] = {}
    for f in ordered:
        by_domain.setdefault(f.domain, []).append(f)

    for domain, items in by_domain.items():
        body.append(f"<div class=phasehead><h2 style='margin:0'>{esc(domain)}</h2>"
                    f"<span class=n>{len(items)}</span></div>")
        for f in items:
            cls = _SEV_CLASS.get(f.severity, "info")
            # Whole-card severity rail so criticals/warnings are scannable without
            # reading the badge (bug #14).
            body.append(f"<div class='panel sev sev-{esc(f.severity)}'>"
                        f"<div class=finding><p><span class='chip {cls}'>"
                        f"{esc(f.severity)}</span> <b>{esc(f.title)}</b></p>"
                        f"<p class=mut>{esc(f.detail)}</p>")
            if f.money:
                body.append(f"<p class=cost><b>Costs if ignored:</b> {esc(f.money)}</p>")
            if f.fix:
                body.append(f"<p class=fix><b>Fix:</b> {cmd_code(f.fix)}</p>")
            body.append("</div></div>")

    if not report.criticals:
        body.append("<blockquote>No criticals — nothing is actively bleeding. That is "
                    "not the same as a product being likely to work; that part is still "
                    "the market's call.</blockquote>")
    body.append("<p class=mut>Same report in the terminal: "
                "<code>python -m tt_engine.cli audit</code></p>")
    return page("Audit", "".join(body), "/audit")


def page_launch(db: Database) -> str:
    """Day one to day thirty, in time order, with the money attached — and the live
    state of every guard that stands between you and an accidental spend."""
    from ..capital import plan_capital
    from ..creative import spend

    plan = plan_capital(capital=2000.0, test_budget=150.0,
                        daily_ad_spend=15.0, daily_cogs=7.0)
    unit, ceiling = spend.unit_cost(), spend.spend_ceiling()

    body = ["<h1>Launch — the first 30 days</h1>",
            "<p class=mut>The playbook groups the work by topic. This is the same work "
            "in time order, with the budget attached and the long-lead items pulled to "
            "the front. Full detail: <code>python -m tt_engine.cli launch</code></p>"]

    body.append("<div class=kpis>"
                + kpi(f"${plan.deployable:,.0f}", "deployable")
                + kpi(f"{plan.max_concurrent_tests}", "concurrent tests")
                + kpi(f"{plan.runway_months:.1f}mo", "runway")
                + kpi("$150", "per test")
                + "</div>")

    if plan.warnings:
        body.append("<div class=panel><p class=label>Capital warnings</p><ul>"
                    + "".join(f"<li>{esc(w)}</li>" for w in plan.warnings)
                    + "</ul></div>")

    # ── The money split ───────────────────────────────────────────────────────
    split = [("Reserve", 300, "Never spent. It is what makes month two exist."),
             ("Payout float", 310, "In transit — TikTok holds payouts ~14 days."),
             ("Tools, month one", 150, "Market data + generation subscriptions."),
             ("Samples", 60, "Three products, ~$20 each. Mandatory."),
             ("Product tests", 1180, "~7 at $150. The only money that buys information.")]
    rows = [[n, f"${a:,}", note] for n, a, note in split]
    body.append("<div class=panel><p class=label>How the $2,000 splits</p>"
                + table(["bucket", "amount", "rule"], rows)
                + "<p class=mut>Sized by running <code>capital</code> until it returns "
                "zero warnings. At $250/test the same $2,000 drops to a 1.5-month "
                "runway. You are buying attempts, not outcomes.</p></div>")

    # ── Spend guards: the live state of what protects you ─────────────────────
    guards = [
        ["Batch size cap", f"{spend.MAX_BATCH} clips", "armed",
         "Refuses above it — a 3,000-variation typo would be 3,000 paid jobs."],
        ["Unit cost", f"${unit:,.2f}/clip" if unit else "UNSET",
         "armed" if unit else "unset",
         "Set TT_GENERATION_UNIT_COST so the confirm prompt shows dollars, not just "
         "a warning that money moves."],
        ["Per-batch ceiling", f"${ceiling:,.2f}" if ceiling else "UNSET",
         "armed" if ceiling else "unset",
         "Set TT_MAX_BATCH_SPEND. Refuses an over-ceiling batch even with --confirm."],
        ["Double-spend guard", "always on", "armed",
         "Re-generating a spec that already has a job is refused — it would pay twice "
         "and overwrite the first job id."],
        ["Duplicate-post guard", "always on", "armed",
         "An already-posted asset cannot be posted again."],
        ["Job recovery", "always on", "armed",
         "Jobs are charged at submit. <code>creative-recover</code> collects assets you "
         "already paid for but never received."],
    ]
    grows = [[g[0], g[1],
              f'<span class="chip {"TEST" if g[2] == "armed" else "WATCH"}">{g[2]}</span>',
              g[3]] for g in guards]
    body.append("<div class=panel><p class=label>Spend guards</p>"
                + table(["guard", "setting", "state", "what it stops"], grows)
                + "</div>")

    orphans = [c for c in db.all_creatives()
               if c.status == "generating" and c.meta.get("job_id")]
    if orphans:
        body.append(f"<blockquote><b>{len(orphans)} job(s) submitted and paid for have "
                    "not landed.</b> They are tracked with their job ids. Run "
                    "<code>python -m tt_engine.cli creative-recover</code> to collect "
                    "them — do not re-generate, that pays twice.</blockquote>")

    # ── The sequence ──────────────────────────────────────────────────────────
    phases = [
        ("Day 1", "$0 out", "Paperwork, and the applications that take days",
         ["Deposit the $2,000 into a dedicated business account — not personal",
          "Get an EIN — free, instant, IRS.gov, one sitting (it times out)",
          "Decide the structure — sole prop is fastest, LLC separates your assets",
          "Apply for TikTok Shop Seller — the long pole, 1–3 business days",
          "Create a TikTok Ads Manager account (separate login)",
          "Open a supplier account — CJ, Zendrop, or AutoDS. Free",
          "Start the bookkeeping sheet, before the first transaction",
          "Tonight: read the prohibited-items list and the AI-disclosure rule"]),
        ("Days 2–4", "~$40 data", "Find three candidates",
         ["Get real market data in — import a CSV, or scout by hand for free",
          "Rank it: <code>daily</code> → <code>find --top 5</code> → <code>scorecard</code>",
          "Choose exactly three. Not one (no information), not ten (no focus)"]),
        ("Days 3–7", "~$60 samples", "Quotes out, samples ordered",
         ["Real landed-cost quote for each — <code>add-supplier</code>. No guesses",
          "Order all three samples TODAY — they take 5–10 days and gate everything",
          "Check the supplier against the shipping SLA — <code>health</code>"]),
        ("Days 5–10", "~$110 tools", "Build creative while the samples ship",
         ["Psychology pass on real comments — <code>psych</code>",
          "Pick your actor from the roster — one face per account",
          "Wire generation, then set the spend guards above before you confirm anything",
          "Draft specs and READ them, then <code>--confirm</code>. ~1 usable clip in 4",
          "Phone test every clip: arm's length, muted, full speed"]),
        ("Days 10–12", "decision point", "Samples arrive — a real gate",
         ["Hold each product. Does it do what the video is about to claim?",
          "Kill anything that disappoints you in your hands, before any ad money",
          "Create the listing; price off the margin floor, not vibes"]),
        ("Days 12–20", "$150 per product", "The first real test",
         ["Verify Pixel + Events API are firing BEFORE spending a dollar",
          "Launch small and spread — a few hooks, small per-ad-set budgets",
          "Log spend and revenue every single day — <code>log-test</code>",
          "At 48h let <code>validate</code> decide. Do not override it"]),
        ("Days 20–30", "from the test budget", "Iterate, then compound",
         ["Killed → next candidate, no mourning period",
          "Scaled → raise 20–30% at a time, re-validating after each raise",
          "Diversify creative before scaling hard — fatigue kills a single creative"]),
    ]
    # Sticky jump-list so the 7 phases are reachable without scrolling blind.
    body.append(toc([(f"phase-{i}", when) for i, (when, *_ ) in enumerate(phases)]))
    for i, (when, cost, title, items) in enumerate(phases):
        body.append(f"<div class=phasehead id='phase-{i}'><h2 style='margin:0'>"
                    f"{esc(title)}</h2>"
                    f"<span class=n>{esc(when)} · {esc(cost)}</span></div>")
        body.append("<div class=panel><ul>"
                    + "".join(f"<li>{i}</li>" for i in items) + "</ul></div>")

    body.append("<blockquote><b>Month one is EV-negative by design</b> (~−$385 at this "
                "size). You are buying real cost data on three real products, a working "
                "pipeline, reps at killing losers fast, and an option on a winner. Most "
                "first tests lose — that is the base rate, not a verdict on you. "
                "<code>scale</code> prices the $100k month at $41,783 of working capital: "
                "$2,000 buys the first rung of the ladder, and each rung is funded by the "
                "one below it.</blockquote>")
    return page("Launch", "".join(body), "/launch")


def page_playbook(db: Database) -> str:
    """The zero-to-hero checklist: every step of the business, in order, with a live
    completion state. Auto steps flip themselves from DB state; manual steps toggle via
    a plain link (no money moves here — checking a box is always safe and reversible)."""
    phases = progress(db)
    done, total = overall(db)
    where = current_phase(db)

    body = ["<h1>Zero-to-hero playbook</h1>"]
    body.append("<div class=kpis>" + kpi(f"{done}/{total}", "steps complete")
                + kpi(where.name if where else "complete", "you are here")
                + "</div>")
    pct = int(100 * done / total) if total else 0
    body.append(f"<div class=panel><div class=bar><i style='width:{pct}%'></i></div>"
                f"<p class=mut>{pct}% of the whole business checklist — legal setup "
                "through scaling a winner. Auto steps (marked <code>auto</code>) check "
                "themselves off the moment the DB shows the work; manual steps "
                "(marked <code>manual</code>) you tick yourself once done off-engine.</p></div>")

    # A sticky jump-list — 13 phases is a lot of blind scrolling otherwise. The label
    # is the leading number of each phase name (e.g. "0", "1", …) to stay compact.
    body.append(toc([(f"pb-{i}", p.name.split("—")[0].strip().split(" ")[0] or p.name[:6])
                     for i, p in enumerate(phases)]))
    for i, p in enumerate(phases):
        ppct = int(100 * p.done_count / p.total) if p.total else 0
        body.append(f"<div class=phasehead id='pb-{i}'><h2 style='margin:0'>"
                    f"{esc(p.name)}</h2>"
                    f"<span class=n>{p.done_count}/{p.total}</span></div>")
        body.append(f"<div class=panel><div class=bar><i style='width:{ppct}%'></i></div>")
        for step, is_done in p.steps:
            if step.auto:
                box = "<div class=box>✓</div>" if is_done else "<div class=box>·</div>"
            else:
                nxt = 0 if is_done else 1
                box = (f"<div class=box><a href='/playbook/toggle?id={esc(step.id)}"
                       f"&amp;done={nxt}' title='toggle'>{'✓' if is_done else ''}</a></div>")
            cmd = (f"<div class=cmd><code>{esc(step.command)}</code></div>"
                  if step.command else "")
            src = "auto" if step.auto else "manual"
            cites = ""
            if step.sources:
                links = " · ".join(
                    f"<a href='{esc(u)}' target=_blank rel=noopener>source</a>"
                    if i == 0 else f"<a href='{esc(u)}' target=_blank rel=noopener>[{i+1}]</a>"
                    for i, u in enumerate(step.sources)
                )
                cites = f"<div class='cmd mut'>{links}</div>"
            body.append(
                f"<div class='pbstep{' done' if is_done else ''}'>{box}"
                f"<div class=body><b>{esc(step.title)}</b><span class=src>{src}</span>"
                f"<div class=mut>{esc(step.detail)}</div>{cmd}{cites}"
                f"{_how_block(step.id)}</div></div>"
            )
        body.append("</div>")

    sources = all_sources()
    if sources:
        body.append(f"<h2>Sources (verified {VERIFIED_DATE})</h2><div class=panel>")
        body.append("<p class=mut>Concrete facts above (fees, thresholds, SLAs, windows) "
                    "were pulled from these — re-check before relying on anything money- "
                    "or compliance-critical, platforms change terms without much "
                    "notice.</p><ul>")
        body.extend(
            f"<li><a href='{esc(u)}' target=_blank rel=noopener>{esc(u)}</a></li>"
            for u in sources
        )
        body.append("</ul></div>")
    return page("Playbook", "".join(body), "/playbook")


def playbook_toggle(db: Database, step_id: str, done: bool) -> Optional[str]:
    """Apply a manual toggle from the dashboard. Returns None for an unknown/auto step
    (nothing to toggle), else the step id that was set."""
    step = next((s for s in STEPS if s.id == step_id), None)
    if step is None or step.auto is not None:
        return None
    db.set_playbook_step(step_id, done)
    return step_id


def page_product(db: Database, pid: str) -> Optional[str]:
    product = db.get_product(pid)
    if product is None:
        return None
    body = [f"<h1>{esc(product.name)} <span class=mut>({esc(pid)})</span></h1>"]

    step = next_step(db, product)
    body.append(f"<blockquote><b>Next:</b> {esc(step.action)}"
                + (f"<br><code>{esc(step.command)}</code>" if step.command else "")
                + "</blockquote>")
    body.append(f"<p><a href='/shop?id={esc(pid)}'>🏷 Listing kit for this product →</a> "
                "<span class=mut>title, selling points, price, photo list — ready to "
                "paste into TikTok Shop.</span></p>")

    sr = pipeline.score_stored(db, pid)
    if sr is not None:
        # Lifecycle + confidence + trend — the at-a-glance read above the full scorecard.
        metrics = db.metrics_for(pid)
        units = [float(m.units) for m in metrics][-35:]
        body.append("<div class=panel>"
                    f"<p>{stage_chip(sr.lifecycle.stage)} "
                    f"<span class=mut>{esc('; '.join(sr.lifecycle.reasons[:1]))}</span></p>"
                    f"<p><b>Units/day (last {len(units)}d)</b><br>{sparkline(units)}</p>"
                    f"<p><b>Data confidence: {sr.confidence.score:.0%} "
                    f"({sr.confidence.band})</b>{meter(sr.confidence.score, 'confidence')}"
                    + ("".join(f"<div class=mut>• {esc(r)}</div>"
                               for r in sr.confidence.reasons) or
                       "<div class=mut>no data-quality gaps</div>")
                    + "</p></div>")
        # Selection math: what this product is WORTH funding, and what it can carry.
        sel = sr.selection
        fit_html = ""
        if sel.fit:
            fit_html = (f"<p>{esc(sel.fit.summary)}</p>"
                        + "".join(f"<div class=mut>✋ never: {esc(n)}</div>"
                                  for n in sel.fit.never_for)
                        + f"<p class=mut><code>ai-plan {esc(pid)}</code> prints the "
                        "persona's full advertising plan; "
                        f"<code>production {esc(pid)}</code> prints the step-by-step "
                        "video runbook (actor → frames → animate → voice → assemble).</p>")
        body.append("<div class=panel><p><b>Selection math</b></p>"
                    f"<p>{esc(sel.ev.summary)}</p>"
                    f"<p class=mut>{esc(sel.ceiling.summary)}</p>"
                    + "".join(f"<div class=mut>⚠ {esc(n)}</div>"
                              for n in sel.ceiling.notes)
                    + fit_html
                    + "</div>")
        body.append(f"<div class=panel>{md_to_html(render_scorecard(sr))}</div>")
    else:
        body.append("<div class=panel><p class=mut>No metrics yet — nothing to score.</p></div>")

    suppliers = db.suppliers_for(pid)
    if suppliers:
        from ..sourcing import rank_suppliers
        ranked = rank_suppliers(suppliers)
        body.append("<h2>Suppliers (best first)</h2><div class=panel>")
        rows = []
        for i, ss in enumerate(ranked):
            s = ss.supplier
            rows.append([("★ " if i == 0 else "") + esc(s.name or s.ref),
                         f"${s.cost:.2f}+${s.ship_cost:.2f}", f"{s.ship_days:.0f}d",
                         "US" if s.us_warehouse else "—", f"{ss.total:.0f}/100"])
        body.append(table(["Supplier", "Landed", "Ship", "Warehouse", "Score"], rows,
                          num_cols={1, 2, 4}))
        body.append("<p class=mut>★ = recommended (composite of cost, speed, reliability "
                    "— the same ranking `packet` uses). Need a US/fast supplier? See the "
                    "<a href='/ideas'>sourcing guide</a> (or <code>sourcing-guide</code>) "
                    "— the score rewards a US warehouse + sub-5-day shipping.</p></div>")
    else:
        body.append("<h2>Suppliers</h2><div class=panel><p class=mut>No supplier quote "
                    "yet — economics can't score without a real landed cost. Find a "
                    "US/fast supplier (<a href='/ideas'>sourcing guide</a>), order a "
                    "sample, then <code>add-supplier " + esc(pid) + " --cost X "
                    "--ship-cost Y --ship-days N --us-warehouse</code>.</p></div>")

    # ── Video specs: the 3 editable parts, reviewed before any spend ────────────
    specs = db.video_specs(pid)
    body.append("<h2>Video specs — edit before you generate</h2><div class=panel>")
    body.append("<p class=mut>Every generation is 3 separately-editable parts — "
                "actor · product · prompt. Fix any part here (via the shown command) "
                "and review the assembled result BEFORE generating, so a bad prompt "
                "costs no credits. New: <code>draft new " + esc(pid)
                + " --actor &lt;slug&gt;</code></p>")
    body.append(f"<p><a href='/actors/variants?product={esc(pid)}'>"
                "＋ Test demographics: one spec per actor →</a> "
                "<span class=mut>the legit way to target different people (old/young, "
                "etc.) — the same concept across YOUR roster, your own content.</span>"
                "</p>")
    if specs:
        from ..creative import resolve_actor
        rows = []
        for sp in specs:
            actor = resolve_actor(sp["actor_slug"])
            rows.append([f"#{sp['id']}",
                         esc(actor.name if actor else sp["actor_slug"] or "(default)"),
                         esc(sp["shot_mode"]), esc(sp["status"]),
                         esc(sp["prompt"][:70] + ("…" if len(sp["prompt"]) > 70 else ""))])
        body.append(table(["Spec", "Actor", "Mode", "Status", "Prompt (editable)"], rows))
        body.append("<p class=mut>Edit: <code>draft set &lt;id&gt; --prompt \"...\"</code> "
                    "(or <code>--actor</code> / <code>--mode</code>) · review: "
                    "<code>draft show &lt;id&gt;</code> · approve: <code>draft approve "
                    "&lt;id&gt;</code> · then generate the fixed version: "
                    "<code>draft generate &lt;id&gt; --confirm</code> (the only step "
                    "that spends credits).</p>")
    else:
        body.append("<p class=mut>No specs yet for this product.</p>")
    body.append("</div>")

    creatives = db.creatives_for(pid)
    if creatives:
        body.append("<h2>Creatives</h2><div class=panel>")
        rows = []
        for c in creatives:
            disc = c.meta.get("aigc_disclosure")
            if c.status == "posted":
                post = "<span class=good>posted</span>"
            elif c.status in ("exported", "ready") and disc:
                # Post from the app — a deliberate 2-step (confirm before it goes public).
                post = f"<a href='/publish?id={esc(c.id)}'>Post ▶</a>"
            else:
                post = "<span class=mut>export first</span>"
            rows.append([esc(c.id), esc(c.format), esc(c.hook[:52]), esc(c.status),
                         ("✓" if disc else "<span class=bad>missing</span>"), post])
        body.append(table(["ID", "Format", "Hook", "Status", "AIGC", "Post"], rows))
        body.append("<p class=mut>Posting uses TikTok's OFFICIAL Content Posting API "
                    "with your per-post permission — never a gray-market auto-poster. "
                    "Only exported, disclosure-carrying assets can post.</p></div>")

    tests = db.tests_for_product(pid)
    if tests:
        body.append("<h2>Live test telemetry</h2><div class=panel>")
        rows = [[esc(t.date), f"${t.spend:.2f}",
                 f"${t.spend * (t.roas or 0):.2f}", f"{t.roas or 0:.2f}"]
                for t in sorted(tests, key=lambda t: t.date)]
        body.append(table(["Date", "Spend", "Revenue", "ROAS"], rows, num_cols={1, 2, 3}))
        body.append("</div>")
    # ── Leads from this product ────────────────────────────────────────────────
    from ..expand import AXES, expand as _expand
    exp = _expand(db, pid)
    if exp and exp.leads:
        body.append("<h2>More products from this one</h2><div class=panel>"
                    "<p>The person who buys this buys other things too. These are the "
                    "obvious next places to look — <b>leads, not verified products</b>. "
                    "Each still needs real demand and a real cost before it counts.</p>")
        if exp.actor:
            body.append(f"<p class=mut>All of these would live on "
                        f"<b>{esc(exp.actor)}</b>'s account — same audience, same lane."
                        "</p>")
        by_axis: dict[str, list] = {}
        for l in exp.leads:
            by_axis.setdefault(l.axis, []).append(l)
        rows = []
        for axis, items in by_axis.items():
            for i, l in enumerate(items):
                rows.append([
                    (f"<b>{esc(axis)}</b><br><span class=mut style='font-size:13px'>"
                     f"{esc(AXES.get(axis, ''))}</span>") if i == 0 else "",
                    esc(l.prompt),
                    f"<span class=mut>{esc(l.why)}</span>",
                ])
        body.append(table(["type", "look for", "why they buy it"], rows))
        body.append("<p class=mut>Found one that's real? Add it on "
                    "<a href='/search'>Search</a> — paste box at the top.</p></div>")

    return page(pid, "".join(body), "/")


def page_actors(db: Database, use_slug: str = "") -> str:
    """The actor roster as a hub: every AI creator you've built, each on its own
    account. Click one to create a video with them — pick a product and the engine
    starts an editable spec (actor + product + prompt) you fix before generating."""
    from ..creative.persona import (
        lane_report, load_personas, persona_by_slug, validate_persona,
    )
    roster = load_personas()
    body = ["<h1>Actors</h1>",
            "<p class=mut>Each actor is one AI person with one TikTok account. "
            "Click an actor to see their face, rooms and voice — or to start a video "
            "with them.</p>"]
    if not roster:
        body.append(empty_state("🎭", "No actors yet.",
                    "<span class=mut>Copy <code>docs/persona/CREATOR.md</code> to add "
                    "one.</span>"))
        return page("Actors", "".join(body), "/actors")

    chosen = persona_by_slug(use_slug) if use_slug else None

    if chosen is None:
        # ── The one thing people get wrong about a roster ──────────────────────
        from ..sourcing.catalog import is_prohibited
        lanes = lane_report(roster, [p.category for p in db.all_products()
                                     if not is_prohibited(p)[0]])
        body.append(
            "<div class=panel><p class=label>One actor sells MANY products — but all "
            "from one world</p>"
            "<p>TikTok learns who an account is for. An account that posts a dog vest, "
            "then guitar straps, then blue-light glasses never lets the algorithm settle "
            "on an audience, and reach drops. So each actor owns a <b>lane</b> (a kind of "
            "person they talk to) and can sell <b>any number of products inside it</b>.</p>"
            "<p class=mut>Maya can do a candle, a mug and a scalp massager — all "
            "\"home &amp; calm\". A power drill belongs to a different actor.</p></div>")

        body.append("<div class=grid>")
        for p in roster:
            ready = not validate_persona(p)
            status = ("<span class='chip TEST'>ready</span>" if ready
                      else "<span class='chip WATCH'>needs setup</span>")
            lane = (f"<span class=lane>{esc(p.niche)}</span>" if p.niche
                    else "<span class=lane>no lane set</span>")
            covers = ", ".join(p.covers) or "—"
            body.append(
                f"<div class=card><div class=crow>"
                f"{avatar(p)}"
                f"<div><div class=nm>{esc(p.name)}</div>"
                f"<div class=mut style='font-size:12px'>{esc(p.handle or 'no account set')}"
                f"</div></div></div>"
                f"<p style='margin:2px 0 8px'>{lane}</p>"
                f"<p class=mut style='min-height:32px;font-size:13px'>"
                f"Sells: {esc(covers)}</p>"
                f"<p>{status} &nbsp; <a href='/actors?use={esc(p.slug)}'>"
                "<b>Open " + esc(p.name) + " →</b></a></p></div>")
        body.append("</div>")

        # Which product types have nobody to sell them.
        if lanes["uncovered"]:
            body.append(
                "<div class='panel sev sev-warning'><p class=label>Product types with no "
                "actor</p><p>You have products in these categories but no actor whose "
                "lane covers them: <b>" + esc(", ".join(lanes["uncovered"])) + "</b>.</p>"
                "<p class=mut>Either add the category to an existing actor's "
                "<code>covers:</code> line (if it genuinely fits their world), or make a "
                "new actor for it. Don't quietly hand it to whoever is free — that is "
                "the mixed-account problem above.</p></div>")
        if lanes["actors_without_lane"]:
            names = ", ".join(a.name for a in lanes["actors_without_lane"])
            body.append(
                f"<div class='panel sev sev-warning'><p class=label>Actors with no lane"
                f"</p><p><b>{esc(names)}</b> "
                f"{'has' if len(lanes['actors_without_lane']) == 1 else 'have'} no "
                "<code>niche:</code> / <code>covers:</code> set, so the engine can't "
                "route products to them.</p>"
                "<p class=mut>Add two lines to their bible:<br>"
                "<code>- niche: home &amp; everyday calm</code><br>"
                "<code>- covers: home, beauty, wellness</code></p></div>")
        return page("Actors", "".join(body), "/actors")

    # A specific actor chosen — the FULL character profile: look, rooms, voice, and
    # the create-a-spec picker. Everything that defines the character, in one place.
    p = chosen
    warns = validate_persona(p)
    lane = (f"<span class=lane>{esc(p.niche)}</span>" if p.niche
            else "<span class=lane>no lane set</span>")
    body.append(f"<div class=crow style='margin:8px 0 4px;gap:16px'>"
                f"{avatar(p, large=True)}"
                f"<div><div class=nm style='font-size:22px'>{esc(p.name)}</div>"
                f"<div class=mut>{esc(p.handle or 'no account set')}</div>"
                f"<div style='margin-top:6px'>{lane}</div></div></div>")

    # ── Their face (the real reference still) ──────────────────────────────────
    body.append("<h2>Their face</h2><div class=panel>")
    if p.avatar:
        body.append(f"<p class=mut>Using <code>{esc(Path(p.avatar).name)}</code>. This is "
                    "the photo shown on their card and profile — the same still you use "
                    "to train their Soul ID.</p>")
    else:
        body.append("<p>No photo yet, so cards show initials. Upload one real reference "
                    "still of this character and it becomes their face everywhere.</p>")
    body.append(
        "<form class='calc wide' method=post action='/actors/face' "
        "enctype='multipart/form-data'>"
        f"<input type=hidden name=actor value='{esc(p.slug)}'>"
        "<label>Photo<input type=file name=photo accept='image/*' required></label>"
        "<button type=submit>Save face</button></form>"
        "<p class=mut>Stored next to their bible in <code>docs/persona/</code>. Use a "
        "still of the character you generated — the app never invents a face.</p></div>")

    # ── What they sell (the lane) ──────────────────────────────────────────────
    body.append("<h2>What they sell</h2><div class=panel>")
    if p.covers:
        body.append("<p>Product types this account can carry: <b>"
                    + esc(", ".join(p.covers)) + "</b>.</p>"
                    "<p class=mut>Any number of products inside that list is fine — that "
                    "is the point of a lane. A product from outside it should go to a "
                    "different actor, or get one of their own.</p>")
    else:
        body.append("<p>No lane set, so the engine can't route products here.</p>"
                    "<p class=mut>Add to their bible:<br>"
                    "<code>- niche: home &amp; everyday calm</code><br>"
                    "<code>- covers: home, beauty, wellness</code></p>")
    body.append("</div>")

    def field(label, value):
        return (f"<tr><td style='color:var(--faint);white-space:nowrap;"
                f"text-transform:uppercase;font-size:11px;letter-spacing:.05em'>"
                f"{esc(label)}</td><td>{value}</td></tr>")

    # ── Look (appearance) ───────────────────────────────────────────────────────
    body.append("<h2>What they look like</h2><div class=panel><table><tbody>")
    body.append(field("master", esc(p.master_description) or
                      "<span class=warn>not set</span>"))
    if p.forbidden:
        body.append(field("never changes", esc("; ".join(p.forbidden))))
    for slot, outfit in sorted(p.outfits.items()):
        body.append(field(slot.replace("outfit-", "outfit "), esc(outfit)))
    if p.jewelry:
        body.append(field("jewelry", esc(p.jewelry)))
    body.append("</tbody></table></div>")

    # ── Their rooms ─────────────────────────────────────────────────────────────
    body.append("<h2>Their rooms</h2><div class=panel>")
    if p.settings:
        body.append("<p>" + " · ".join(f"<code>{esc(s)}</code>" for s in p.settings)
                    + "</p><p class=mut>Their videos never leave these rooms (scene "
                    "coherence keeps it from looking generated).</p>")
    else:
        body.append("<p class=warn>No rooms set — add a <code>## settings</code> list.</p>")
    body.append("</div>")

    # ── Voice + lip-sync (the operator's concern) ───────────────────────────────
    body.append("<h2>Their voice &amp; lip-sync</h2><div class=panel>")
    body.append("<table><tbody>")
    body.append(field("voice", esc(p.voice_description) or
                      "<span class=warn>describe it in the bible</span>"))
    body.append(field("reference clip", (f"<code>{esc(p.voice_reference)}</code>"
                      if p.voice_reference else
                      "<span class=warn>none — pin ONE ≤15s clip</span>")))
    body.append("</tbody></table>")
    body.append("<p><b>Voice is as important as the face</b> — a shifting voice reads "
                "as AI instantly. Pin ONE voice and reuse it forever: record or "
                "generate a single ≤15s clip. To make the mouth match (so it doesn't "
                "look AI), lip-sync THAT voice onto the generated clips with "
                "ElevenLabs <b>video-to-voice</b>; use <b>text-to-voice</b> (same "
                "voice) for any narration. The <code>production &lt;id&gt;</code> "
                "runbook spells out these exact steps per scene.</p></div>")

    # ── Edit / status ───────────────────────────────────────────────────────────
    fname = p.source_path.split("/")[-1] if p.source_path else f"{p.slug}.md"
    body.append("<div class=panel><p><b>Edit this character:</b> everything above lives "
                f"in <code>docs/persona/{esc(fname)}</code> — change the look, rooms, "
                "or voice there and the app updates live. New character: "
                "<code>persona new \"Name\"</code>.</p>")
    if warns:
        body.append("<p class=warn>Before production:</p><ul>"
                    + "".join(f"<li>{esc(w)}</li>" for w in warns) + "</ul>")
    else:
        body.append("<p class=good>✓ Production-ready.</p>")
    body.append("</div>")

    # ── Create a video with this actor ──────────────────────────────────────────
    body.append("<h2>Create a video with " + esc(p.name) + "</h2><div class=panel>"
                "<p class=mut>Pick a product — a new editable spec opens on that "
                "product's page.</p>")
    products = db.all_products()
    if products:
        scored = {s.product_id: s for s in db.board()}
        rows = []
        for pr in products:
            sc = scored.get(pr.id)
            v = verdict(sc.gates_passed, sc.total) if sc else "—"
            rows.append([
                f"<a href='/product?id={esc(pr.id)}'>{esc(pr.id)}</a>",
                esc(pr.name), esc(pr.category), chip(v) if sc else "—",
                f"<a href='/actors/new?actor={esc(chosen.slug)}&amp;product={esc(pr.id)}'>"
                "<b>＋ create spec</b></a>"])
        body.append(table(["Product", "Name", "Category", "Verdict", ""], rows))
    else:
        body.append("<p class=mut>No products yet — add or import some first.</p>")
    body.append(f"<p class=mut><a href='/actors'>← all actors</a></p></div>")
    return page("Actors", "".join(body), "/actors")


def page_publish(db: Database, creative_id: str, confirm: bool) -> str:
    """Post from the app — a deliberate 2-step so a public post is never one accidental
    click away. Step 1 (no confirm): a confirmation panel. Step 2 (confirm=1): the
    OFFICIAL-API post with your permission, then the honest result."""
    from .. import publishing
    c = db.get_creative(creative_id)
    if c is None:
        return page("Post", "<h1>Post</h1><p class=bad>No such creative.</p>", "/")
    prod = f"/product?id={esc(c.product_id)}"
    if not confirm:
        body = [
            "<h1>Post to TikTok?</h1>",
            f"<div class=panel><p>About to post <b>{esc(c.id)}</b> "
            f"({esc(c.format)}) publicly to your TikTok account, via the OFFICIAL "
            "Content Posting API — your per-post permission. The AIGC label travels "
            "with it.</p>",
            f"<p><a href='/publish?id={esc(c.id)}&amp;confirm=1'>"
            "<b>Yes, post it ▶</b></a>  ·  "
            f"<a href='{prod}'>Cancel</a></p>",
            "<p class=mut>This is TikTok's sanctioned API, not a gray-market "
            "auto-poster. Posting is public and hard to undo, so it takes this "
            "deliberate second step.</p></div>",
        ]
        return page("Post", "".join(body), "/")
    # Confirmed: attempt the sanctioned post.
    try:
        res = publishing.publish_creative(db, c.id, confirm=True)
        note = res.summary + (" — " + "; ".join(res.notes) if res.notes else "")
        cls = "good" if res.posted else "warn"
    except publishing.PostingNotWired as e:
        note, cls = str(e), "warn"
    except ValueError as e:
        note, cls = str(e), "bad"
    body = [f"<h1>Post — {esc(c.id)}</h1>",
            f"<div class=panel><p class={cls}>{esc(note)}</p>",
            f"<p class=mut>Back to <a href='{prod}'>the product</a>.</p></div>"]
    return page("Post", "".join(body), "/")


def page_how(db: Database) -> str:
    """How the engine works, drawn rather than described. Answers one question:
    what happens between "here is a product" and "spend money on this one"."""
    from ..economics.calculator import MARGIN_FLOOR
    from ..scoring.algorithm import DEFAULT_WEIGHTS
    from ..scoring.gates import COMMODITY_SATURATION_MAX, RETURN_RISK_RED_FLAG
    from ..validation import KILL_HOURS

    body = ["<h1>How the engine works</h1>",
            "<p>It answers one question: <b>which product should I spend money on?</b> "
            "It does that in four steps, and it will not skip any of them.</p>"]

    # ── The four steps, as a flow ──────────────────────────────────────────────
    steps = [
        ("1", "Get the facts", "You bring sales data and a real supplier price.",
         "Nothing is invented. No cost = no score."),
        ("2", "Check the deal-breakers", "Six things that kill a product outright.",
         "Fails any one → out, no matter how good it looks."),
        ("3", "Score what's left", "Six parts, 100 points total.",
         f"Needs {CONFIG.score_threshold:.0f}+ to be worth testing."),
        ("4", "Test with real money", "Small ad spend, logged daily.",
         f"{KILL_HOURS:.0f}h below break-even → killed."),
    ]
    cards = "".join(
        f"<div class=card style='flex:1 1 220px'>"
        f"<div style='display:flex;align-items:center;gap:10px;margin-bottom:8px'>"
        f"<span class=stepnum>{n}</span><b style='font-size:17px'>{esc(t)}</b></div>"
        f"<p style='margin:0 0 6px'>{esc(d)}</p>"
        f"<p class=mut style='margin:0;font-size:14.5px'>{esc(note)}</p></div>"
        for n, t, d, note in steps)
    body.append(f"<div style='display:flex;gap:14px;flex-wrap:wrap;margin:18px 0'>{cards}</div>")

    # ── Step 2: the gates ──────────────────────────────────────────────────────
    gates = [
        (f"Margin under {MARGIN_FLOOR*100:.0f}%",
         "There is no room for ads, fees and a refund. You'd pay to sell it."),
        ("No real supplier price",
         "Profit can't be worked out, so nothing else can be trusted."),
        (f"Returns at or above {RETURN_RISK_RED_FLAG*100:.0f}%",
         "Refunds eat the profit and wreck your shop's rating."),
        ("Branded or trademarked",
         "You'd get taken down for selling someone else's brand."),
        ("Banned category",
         "Vape, alcohol, weapons — TikTok will never let you list it."),
        (f"Everyone already sells it (saturation {COMMODITY_SATURATION_MAX:.0f}+)",
         "A crowded race to the bottom. You lose on price."),
    ]
    rows = "".join(
        f"<div class=gaterow><span class=gatex>✕</span>"
        f"<div><b>{esc(t)}</b><div class=mut style='font-size:14.5px'>{esc(w)}</div></div></div>"
        for t, w in gates)
    body.append("<h2>Step 2 — the six deal-breakers</h2>"
                "<p>Any <b>one</b> of these and the product is out. A great score can "
                "never override them, because these are the things that lose money no "
                "matter how well the video does.</p>"
                f"<div class='panel sev sev-critical'>{rows}</div>")

    # ── Step 3: the score, as bars ─────────────────────────────────────────────
    plain = {
        "viral_demo": ("Is it fun to watch?", "Does it show well in a short video"),
        "market_demand": ("Are people buying it?", "Real sales, and growing"),
        "competition_timing": ("Am I early?", "Few sellers so far, ads still fresh"),
        "economics": ("Does the money work?", "Margin after every fee"),
        "content_potential": ("Can I make lots of videos?", "Enough angles to keep posting"),
        "brand_potential": ("Could this become a brand?", "Something to build on, not a one-off"),
    }
    total = sum(DEFAULT_WEIGHTS.values())
    bars = ""
    for key, pts in sorted(DEFAULT_WEIGHTS.items(), key=lambda kv: -kv[1]):
        title, sub = plain.get(key, (key, ""))
        pct = 100 * pts / total
        bars += (f"<div class=scorerow>"
                 f"<div class=scorelab><b>{esc(title)}</b>"
                 f"<div class=mut style='font-size:14px'>{esc(sub)}</div></div>"
                 f"<div class=bar style='margin:0'><i style='width:{pct:.0f}%'></i></div>"
                 f"<span class=scorepts>{pts:.0f} pts</span></div>")
    body.append(f"<h2>Step 3 — the score out of {total:.0f}</h2>"
                "<p>Six questions. Each is worth points, and the points reflect how much "
                "that question actually predicts a winner.</p>"
                f"<div class=panel>{bars}"
                f"<p class=mut style='margin:14px 0 0'>A product needs "
                f"<b>{CONFIG.score_threshold:.0f} or more</b> — and it must have already "
                "passed all six deal-breakers.</p></div>")

    # ── Step 4: the kill rule ──────────────────────────────────────────────────
    body.append(f"<h2>Step 4 — the {KILL_HOURS:.0f}-hour rule</h2>"
                "<div class=panel>"
                "<p>Once a product is live, you log what you spent and what it made, "
                "every day. If it stays below break-even for "
                f"<b>{KILL_HOURS:.0f} hours straight, it is dead</b> and you stop.</p>"
                "<p class=mut>This is the rule that protects the budget. It fires while "
                "you still feel hopeful — that is the entire point of writing it down "
                "before you start.</p></div>")

    body.append("<blockquote><b>What the engine will never do:</b> invent a price, "
                "guess a margin, spend money on its own, or tell you a product will "
                "work. It narrows a big list down to a few worth risking money on. "
                "The market decides the rest.</blockquote>")
    return page("How it works", "".join(body), "/how")


def page_ideas(db: Database) -> str:
    """Product options — a menu of researched directions to validate, with the honest
    'not guaranteed winners' framing and the validation gate."""
    from .. import discovery, product_ideas
    from ..sourcing.guide import render as sourcing_render
    body = ["<h1>Product options</h1>",
            "<blockquote>Options, not one product at a time — a spread of archetypes "
            "that fit the model. These are <b>directions to validate with real data</b>, "
            "not guaranteed winners. Pick 2–3 that fit you, confirm demand + margin, "
            "then run them through the engine (<code>import-csv</code> → "
            "<code>daily</code> → <code>scorecard</code>).</blockquote>"]
    # How finding actually works + the scout workflow (the thing operators misread).
    body.append("<h2>How finding works &amp; where to scout</h2>")
    body.append(f"<div class=panel>{md_to_html(discovery.render())}</div>")
    body.append("<h2>Where to source (US / fast handling)</h2>")
    body.append(f"<div class=panel>{md_to_html(sourcing_render())}</div>")
    body.append("<h2>Product option menu</h2>")
    body.append(f"<div class=panel>{md_to_html(product_ideas.render())}</div>")
    body.append("<div class=panel><h2>Sources (verified 2026-07)</h2><ul>"
                + "".join(f"<li><a href='{esc(u)}' target=_blank rel=noopener>{esc(u)}"
                          "</a></li>" for u in product_ideas.SOURCES) + "</ul></div>")
    return page("Ideas", "".join(body), "/ideas")


def page_organic(db: Database) -> str:
    """Everything about organic marketing: the algorithm signals + the plays, plus the
    authenticity guide (they're the same job — native-feeling content that gets watched)."""
    from .. import organic_marketing
    from ..creative.realism import render_authenticity_guide
    body = ["<h1>Organic marketing</h1>"]
    body.append(f"<div class=panel>{md_to_html(organic_marketing.render())}</div>")
    body.append("<h2>Make the AI video look authentic</h2>")
    body.append(f"<div class=panel>{md_to_html(render_authenticity_guide())}</div>")
    body.append("<div class=panel><h2>Sources (verified 2026-07)</h2><ul>"
                + "".join(f"<li><a href='{esc(u)}' target=_blank rel=noopener>{esc(u)}"
                          "</a></li>" for u in organic_marketing.SOURCES) + "</ul></div>")
    return page("Organic", "".join(body), "/organic")


def page_styles(db: Database) -> str:
    """One tab per product TYPE: how clothing, gadgets, beauty, pet, home, hobby,
    accessories, toys, and wellness each get their own hooks, demo grammar, camera,
    rooms, and slideshow lead — sameness across categories is an AI tell."""
    from ..creative.category_styles import all_styles

    products = db.all_products()
    by_cat: dict[str, list] = {}
    for p in products:
        from ..creative.category_styles import style_for
        by_cat.setdefault(style_for(p.category).key, []).append(p)

    body = ["<h1>Category styles</h1>",
            "<blockquote>Every product type films differently — a try-on, a gadget "
            "demo, and a pet unboxing must not look like the same account made "
            "them. These styles drive the hooks, video prompts, and slideshows "
            "automatically: <code>creative-pack</code>, <code>production</code>, and "
            "<code>slideshows</code> all read them from the product's category. The "
            "AIGC label stays on every post regardless of style.</blockquote>"]

    for st in all_styles():
        mine = by_cat.get(st.key, [])
        live = (" · ".join(f"<a href='/product?id={esc(p.id)}'>{esc(p.id)}</a>"
                           for p in mine) if mine
                else "<span class=mut>no products in this category yet</span>")
        hook_samples = "".join(
            f"<li>[{esc(t)}] {esc(tmpl.replace('{name}', 'product').replace('{pain}', 'the pain'))}</li>"
            for t, tmpl in st.hook_templates[:4])
        body.append(f"<h2>{esc(st.label)}</h2><div class=panel>")
        body.append(f"<p><b>Your products:</b> {live}</p>")
        body.append(table(["What", "This category's way"], [
            ["Demo grammar", esc(st.demo_grammar)],
            ["Demo camera", esc(st.camera_demo) or "<span class=mut>engine default</span>"],
            ["Product handling", esc(st.interaction) or "<span class=mut>engine default</span>"],
            ["Rooms", esc(", ".join(st.setting_bias)) or "<span class=mut>any of the persona's rooms</span>"],
            ["Slideshow demo slide", esc(st.slideshow_lead) or "<span class=mut>rotating pool</span>"],
            ["Honest proof", esc(st.proof)],
        ]))
        if st.wardrobe_rule == "product-is-outfit":
            body.append("<p><b>Wardrobe rule:</b> the product IS the outfit — the "
                        "persona's pinned wardrobe steps aside for the garment "
                        "being sold (jewelry continuity stays).</p>")
        if st.garment_swap:
            body.append("<p><b>Fit-check method:</b> upload your real clothing "
                        "photo(s) — front/back angles — and the model is synthesized "
                        "wearing your EXACT garment (not a hallucination), in short "
                        "~8s try-on clips. <code>production &lt;id&gt;</code> on a "
                        "clothing product prints the full fit-check runbook.</p>")
        if st.dedicated_account:
            body.append(f"<p><b>Posting:</b> {esc(st.dedicated_account)}.</p>")
        if hook_samples:
            body.append(f"<p><b>Native hook angles:</b></p><ul>{hook_samples}</ul>")
        body.append("</div>")
    return page("Category styles", "".join(body), "/styles")


# ── Performance and research: judged on contribution profit, never on views ─────
_DECISION_TONE = {"kill": "KILL", "fix": "WATCH", "watch": "info", "scale": "TEST"}
_VERDICT_TONE = {"TEST": "TEST", "WATCH": "WATCH", "FIX FIRST": "WATCH", "SKIP": "KILL"}


def _usd(v: Optional[float]) -> str:
    if v is None:
        return "—"
    return f"-${-v:,.2f}" if v < 0 else f"${v:,.2f}"


def _rate(v: Optional[float], digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:.{digits}f}%"


def _signed(v: Optional[float]) -> str:
    """Profit in green when it's positive, red when it isn't."""
    if v is None:
        return "<span class=mut>unknown</span>"
    return f"<span class={'good' if v > 0 else 'bad'}>{esc(_usd(v))}</span>"


def _count(v: Optional[float]) -> str:
    return "—" if v is None else f"{v:,.0f}"


def _ratio(v: Optional[float]) -> str:
    return "—" if v is None or v == float("inf") else f"{v:.2f}"


def _inline(text: str) -> str:
    """Escape, then show the `backticked` commands the engine writes as code."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


def page_performance(db: Database, today: Optional[str] = None) -> str:
    from ..performance.learning import learn
    from ..performance.ledger import ACTIVE_DAYS, kpis, portfolio
    results = portfolio(db)
    body = ["<h1>Performance</h1>",
            "<p class=mut>Every product and every video is judged on contribution profit: "
            "the revenue left after product cost, TikTok's fees, creator commission and "
            "refunds, minus what the ads cost. Views and likes don't count until they "
            "turn into orders that pay.</p>"]
    if not results:
        body.append(empty_state(
            "📈", "No ad results yet. In Ads Manager, export the GMV Max creative report "
                  "as CSV and import it here. Put each video's brief id (like "
                  "<code>P-XXXX-C01-H1</code>) in its title so results link back to the "
                  "concept that made it.",
            cmd_code("python -m tt_engine.cli import-ads report.csv --product P-XXXX")))
        body.append("<p class=mut>Or log a day by hand: "
                    + cmd_code("python -m tt_engine.cli log-test P-XXXX --spend 20 "
                               "--revenue 70 --orders 2")
                    + "</p>")
        return page("Performance", "".join(body), "/performance")

    k = kpis(results, today)
    f = k.funnel
    body.append("<div class=kpis>"
                + kpi(_usd(k.contribution), "contribution profit")
                + kpi(_usd(f.spend), "ad spend")
                + kpi(_usd(f.revenue), "revenue")
                + kpi(_ratio(f.roas), "ROAS")
                + kpi(_usd(f.cpa), f"cost per order · {_count(f.orders)} orders")
                + "</div>")
    body.append("<div class=kpis>"
                + kpi(str(k.products_tested), "products tested")
                + kpi(str(k.active_campaigns), f"active (spend in last {ACTIVE_DAYS} days)")
                + kpi(_rate(f.ctr, 2), "click-through rate")
                + kpi(_rate(f.cvr), "conversion rate")
                + kpi(_rate(k.refund_rate), "refund rate")
                + "</div>")
    if k.unknown_economics:
        body.append(f"<p class=warn>{k.unknown_economics} product(s) have no landed cost, "
                    "so their profit can't be judged and isn't in the total. Add a "
                    "supplier quote: "
                    + cmd_code("python -m tt_engine.cli add-supplier P-XXXX --cost 9 "
                               "--ship-cost 2 --ship-days 5") + "</p>")

    rows = []
    for r in results:
        p = r.product
        rows.append([
            f"<a href='/research?id={esc(p.id)}'>{esc(p.name)}</a>"
            f"<br><span class=mut>{esc(p.id)}</span>",
            chip(r.decision.label, _DECISION_TONE.get(r.decision.decision, "")),
            esc(_usd(r.funnel.spend)), esc(_count(r.funnel.orders)),
            esc(_ratio(r.funnel.roas)), esc(_ratio(r.breakeven)),
            _signed(r.contribution),
            _inline("; ".join(r.decision.reasons)),
        ])
    body.append("<h2>Products</h2><div class=panel>"
                + table(["Product", "Call", "Spend", "Orders", "ROAS", "Break-even",
                         "Profit", "Why"], rows, num_cols={2, 3, 4, 5, 6})
                + "<p class=mut>Break-even ROAS is the revenue per ad dollar where profit is "
                  "zero after cost, fees, commission and refunds. Below it, every sale "
                  "loses money however good the views look.</p></div>")

    body.append("<h2>Best videos</h2><div class=panel>")
    if k.best_videos:
        vrows = []
        for r, v in k.best_videos:
            vrows.append([
                f"<b>{esc(v.creative.id)}</b><br><span class=mut>{esc(v.label)}</span>",
                esc(_usd(v.funnel.spend)),
                esc(_count(v.funnel.orders)), esc(_rate(v.funnel.ctr, 2)),
                esc(_ratio(v.funnel.roas)), _signed(v.contribution),
                chip(v.decision.label, _DECISION_TONE.get(v.decision.decision, "")),
            ])
        body.append(table(["Video", "Spend", "Orders", "CTR", "ROAS", "Profit", "Call"],
                          vrows, num_cols={1, 2, 3, 4, 5}))
    else:
        body.append("<p class=mut>No video has enough spend or an order yet to rank.</p>")
    body.append("<p class=mut>Every video for one product: "
                + cmd_code("python -m tt_engine.cli videos P-XXXX") + "</p></div>")

    lessons = learn(db, results=results)
    body.append("<h2>What's working</h2><div class=panel>")
    best = [(key, lessons.best(key)) for key in ("style", "hook_type", "angle", "presenter")]
    best = [(key, s) for key, s in best if s is not None]
    if best:
        body.append(table(["Choice", "Best so far", "Evidence"], [
            [esc(key.replace("_", " ")), f"<b>{esc(s.value)}</b>", esc(s.line)]
            for key, s in best]))
        body.append("<p class=mut>Small samples are pulled toward your average, so one "
                    "lucky video can't crown a style. Ranked on profit per $100 of spend, "
                    "never on views.</p>")
    else:
        body.append("<p class=mut>Not enough tagged results to say yet (each choice needs "
                    "$50+ of spend before it counts). Briefs from "
                    + cmd_code("python -m tt_engine.cli concepts P-XXXX --save")
                    + " are tagged already.</p>")
    body.append("</div>")
    body.append("<p class=mut><b>Recommendations only.</b> The engine never changes "
                "budgets, campaigns or listings. You make every change yourself in Ads "
                "Manager and Seller Center.</p>")
    return page("Performance", "".join(body), "/performance")


def _dossier_html(d) -> str:
    p = d.product
    tone = _VERDICT_TONE.get(d.verdict, "")
    out = [f"<h1>{esc(p.name)}</h1>",
           f"<p>{chip(d.verdict, tone)} <b>{d.score:.0f}/100</b> · "
           f"{_inline(d.verdict_reason)}</p>"]
    if d.confidence:
        out.append(f"<p class=mut>Data quality: {_inline(d.confidence)}</p>")
    if d.popular_not_profitable:
        out.append("<p class=warn><b>Popular, not profitable.</b> It sells, but at this "
                   "cost and price it doesn't leave enough after fees, commission and "
                   "refunds. More views won't fix the margin.</p>")
    rows = [[str(c.n), esc(c.name), esc(c.mark.strip()), esc(c.source), _inline(c.evidence)]
            for c in d.criteria]
    out.append("<h2>The 12 criteria</h2><div class=panel>"
               + table(["#", "Criterion", "Points", "Source", "Evidence"], rows,
                       num_cols={0, 2})
               + f"<p class=mut>Verified: {d.verified_points:.0f} of {d.score:.0f} points "
                 "rest on your own numbers (quotes, prices, measured results). The rest "
                 "are estimates.</p></div>")
    facts = [("Estimated demand", d.demand), ("Competition", d.competition),
             ("Profit margin", d.margin), ("Selling price", d.price),
             ("Sourcing cost", d.sourcing), ("Target audience", d.audience)]
    out.append("<h2>The numbers</h2><div class=panel>"
               + table(["Output", "Value and source"],
                       [[esc(k), _inline(v or "—")] for k, v in facts]) + "</div>")

    def bullets(title: str, items: list[str], empty: str) -> str:
        inner = ("<ul>" + "".join(f"<li>{_inline(i)}</li>" for i in items) + "</ul>"
                 if items else f"<p class=mut>{empty}</p>")
        return f"<div class=panel><p class=label>{esc(title)}</p>{inner}</div>"

    out.append(bullets("Advertising angles", d.angles,
                       f"None on file. Add the product's facts with "
                       f"<code>concepts {esc(p.id)} --problem ...</code>"))
    out.append(bullets("Video hooks to test", [f"“{h}”" for h in d.hooks], "None yet."))
    out.append(bullets("Main competitors", d.competitors,
                       f"None noted. Log one with <code>teardown {esc(p.id)} ...</code>"))
    out.append(bullets("Risks", d.risks, "None found in the data on file."))
    out.append("<p class=mut>Product page: "
               f"<a href='/product?id={esc(p.id)}'>{esc(p.id)}</a> · all products: "
               "<a href='/research'>Research</a></p>")
    return "".join(out)


def page_research(db: Database, pid: str = "") -> Optional[str]:
    from ..research.dossier import all_dossiers, build_dossier
    if pid:
        d = build_dossier(db, pid)
        if d is None:
            return None
        return page(f"Research · {d.product.name}", _dossier_html(d), "/research")

    ds = all_dossiers(db)
    body = ["<h1>Research</h1>",
            "<p class=mut>Products ranked from strongest to weakest opportunity on the 12 "
            "research criteria. The goal is products worth testing, not the ones that are "
            "most viral: a product has to leave contribution profit after its cost, "
            "fees, commission and refunds. <b>Verified</b> is how many of the points rest "
            "on your own numbers (quotes, prices, measured results). Market data from "
            "research tools is a third-party estimate.</p>"]
    if not ds:
        body.append(empty_state(
            "🔍", "No products yet. Import a research export (Kalodata, FastMoss or "
                  "EchoTik CSV) or paste a few in.",
            cmd_code("python -m tt_engine.cli import-csv exports/kalodata.csv")))
        return page("Research", "".join(body), "/research")

    counts: dict[str, int] = {}
    for d in ds:
        counts[d.verdict] = counts.get(d.verdict, 0) + 1
    body.append("<div class=kpis>"
                + "".join(kpi(str(counts[v]), v.lower())
                          for v in ("TEST", "WATCH", "FIX FIRST", "SKIP", "NO DATA")
                          if counts.get(v))
                + "</div>")
    rows = []
    for i, d in enumerate(ds, start=1):
        p = d.product
        cm = "—" if d.contribution_margin is None else f"{d.contribution_margin:.0%}"
        flag = (" <span class=warn>· popular, not profitable</span>"
                if d.popular_not_profitable else "")
        rows.append([str(i), chip(d.verdict, _VERDICT_TONE.get(d.verdict, "")),
                     f"<a href='/research?id={esc(p.id)}'>{esc(p.name)}</a>{flag}"
                     f"<br><span class=mut>{esc(p.id)}</span>",
                     f"{d.score:.1f}", f"{d.verified_points:.1f}", cm,
                     _inline(d.verdict_reason)])
    body.append("<div class=panel>"
                + table(["#", "Verdict", "Product", "Score", "Verified", "Margin", "Why"],
                        rows, num_cols={0, 3, 4, 5})
                + "<p class=mut>Margin is contribution margin: what's left of the price "
                  "after product cost, fees, commission and refunds, before ads. "
                  "Click a product for its full dossier.</p></div>")
    return page("Research", "".join(body), "/research")


def page_advertising(db: Database) -> str:
    body = ["<h1>Advertising</h1>"]

    # ── Higgsfield configuration status ─────────────────────────────────────────
    hf_ok = CONFIG.higgsfield_available
    soul_ok = bool(CONFIG.higgsfield_soul_id)
    llm_ok = CONFIG.llm_available
    body.append("<h2>Creative pipeline configuration</h2><div class=panel>")
    body.append(table(["Setting", "Status", "What it does"], [
        ["<code>HIGGSFIELD_API_KEY</code> + <code>higgsfield-client</code> SDK",
         "<span class=good>configured</span>" if hf_ok
         else "<span class=warn>not set — dry-run mode</span>",
         "Scripted generation via the official SDK. Unset/not installed = plans only."],
        ["<code>HIGGSFIELD_SOUL_ID</code>",
         f"<code>{esc(CONFIG.higgsfield_soul_id)}</code>" if soul_ok
         else "<span class=warn>not set</span>",
         "ONE persona per store, reused across every ad."],
        ["<code>ANTHROPIC_API_KEY</code>",
         "<span class=good>configured</span>" if llm_ok
         else "<span class=warn>offline fallback</span>",
         "Psychology + hooks/scripts quality (LLM pass vs deterministic)."],
    ]))
    body.append(f"<p class=mut>Set these in <code>.env</code> next to the repo, then "
                f"restart the server. Alternative: running this from a Claude Code "
                f"session with the Higgsfield MCP connected "
                f"(<code>{esc(CONFIG.higgsfield_mcp_url)}</code>, browser OAuth, no API "
                f"key needed) — just ask the agent to generate the batch directly. "
                f"Either way, generation always requires an explicit "
                f"<code>creative &lt;id&gt; --confirm</code> in the terminal — the "
                f"dashboard never spends money.</p></div>")

    # ── AI creator program: the persona IS the ad engine ───────────────────────
    from ..creative.ai_creator import BOOST_DAYS, BOOST_TOP_N, POSTS_PER_DAY
    from ..creative.persona import load_persona, validate_persona
    bible = load_persona()
    bible_warn = validate_persona(bible)
    body.append("<h2>AI creator program — the persona is the ad engine</h2>"
                "<div class=panel>")
    if bible:
        status = ("<span class=good>production-ready</span>" if not bible_warn
                  else f"<span class=warn>{len(bible_warn)} gap(s) — run "
                       "<code>persona</code></span>")
    else:
        status = ("<span class=warn>missing — the shipped template is "
                  "<code>docs/persona/CREATOR.md</code></span>")
    body.append("<p><b>Creator bible:</b> "
                + (f"{esc(bible.name)} · {esc(bible.summary)} · " if bible else "")
                + status + "</p>")
    body.append(f"<p>One labeled persona (Soul ID), ~{POSTS_PER_DAY} posts/day, and a "
                "Spark loop: post organically for 48h, boost the top "
                f"{BOOST_TOP_N} posts for {BOOST_DAYS} days on the standard test "
                "budget, then let <code>validate</code>'s 48h kill timer decide. "
                "Every persona-driven sale keeps the affiliate commission a UGC "
                "creator would have earned.</p>"
                "<p><b>The honesty line the program runs on:</b> the persona may "
                "carry hooks, in-hand demos, styling, and replies — it may NEVER "
                "fabricate outcome proof (a generated 'result' is fabricated "
                "evidence; the AIGC label discloses the method, not that the "
                "outcome never happened). Outcome products get real affiliate "
                "footage; the persona frames it.</p>"
                "<p class=mut>Every product's <b>AI-creator fit</b> is scored on its "
                "page and folded into the EV test queue — the engine now selects "
                "FOR this distribution. <code>ai-plan &lt;id&gt;</code> prints the "
                "full per-product plan (fit, format mix, Spark loop, lane "
                "economics).</p></div>")

    # ── Actor roster: multiple actors, one account each ─────────────────────────
    from ..creative.persona import load_personas, validate_persona
    roster = load_personas()
    body.append("<h2>Actor roster — one account each</h2><div class=panel>")
    body.append(f"<p>{len(roster)} actor(s). Run a roster of ~10–12 personas, each "
                "posting from its OWN dedicated account — that multiplies shots at "
                "reach AND spreads the posting cadence so no single account looks "
                "automated. Add actors as <code>docs/persona/*.md</code> files.</p>")
    if roster:
        rows = [[esc(p.slug), esc(p.name), esc(p.account or "(no account set)"),
                 "<span class=good>ready</span>" if not validate_persona(p)
                 else f"<span class=warn>{len(validate_persona(p))} gap(s)</span>"]
                for p in roster]
        body.append(table(["Slug", "Name", "Account", "Bible"], rows))
        body.append("<p class=mut>Reference an actor in a video spec: "
                    "<code>draft new &lt;product&gt; --actor &lt;slug&gt;</code>.</p>")
    body.append("</div>")

    # ── Shot mode: the fallback ladder for when AI struggles ────────────────────
    from ..creative.realism import SHOT_MODES, shot_mode_spec
    cur_mode = db.get_setting("shot_mode", "full")
    body.append("<h2>Shot mode — the fallback when AI struggles</h2><div class=panel>"
                "<p>The face is the #1 AI failure and lip-sync the #2. If your "
                "generations look off, don't fight them — drop a tier and shoot "
                "AROUND them. Faceless (chest-down / hands / POV) removes both hard "
                "classes and often reads MORE real. Same product, label still on.</p>")
    rows = []
    for m in SHOT_MODES:
        spec = shot_mode_spec(m)
        on = (m == cur_mode)
        pick = (f"<b>current ✓</b>" if on
                else f"<a href='/shot-mode?set={m}'>use this</a>")
        rows.append([esc(spec["label"]), esc(spec["when"]), pick])
    body.append(table(["Mode", "When to use it", ""], rows))
    body.append("<p class=mut>Applies to <code>production</code> and fit-check "
                "runbooks; override per-run with <code>--mode</code>. Every mode "
                "keeps the AIGC label.</p></div>")

    # ── Account health / shadowban avoidance ────────────────────────────────────
    from .. import account_safety
    body.append("<h2>Account health — will a bot get us shadowbanned?</h2>"
                "<div class=panel>")
    body.append("<p><b>Not for LABELED AI content — but yes for automated account "
                "operation.</b> TikTok restricts reach for auto-posting via unofficial "
                "tools, bought/faked engagement, inhuman cadence, and coordinated "
                "accounts — not for AI videos that carry the disclosure. This engine "
                "never touches your account: it plans, <b>you</b> post from the app. "
                "Keep the human operation inside these lines.</p>")
    rows = [[esc(r.rule), esc(r.why)] for r in account_safety.RULES]
    body.append(table(["Do this", "Why (the signal it avoids)"], rows))
    body.append("<p class=mut><b>If reach suddenly drops:</b> "
                + esc(" · ".join(account_safety.REDUCED_REACH_PLAYBOOK[:4]))
                + f". Safe cadence ~1–{account_safety.SAFE_POSTS_PER_DAY} posts/day "
                "per established account; warm new accounts up first. "
                "<code>account-safety</code> prints the full guide.</p></div>")

    # ── Creative batches per product ───────────────────────────────────────────
    body.append("<h2>Creative batches</h2><div class=panel>")
    any_creatives = False
    rows = []
    for p in db.all_products():
        creatives = [c for c in db.creatives_for(p.id) if c.format != "Manual"]
        if not creatives:
            continue
        any_creatives = True
        by_status: dict[str, int] = {}
        for c in creatives:
            by_status[c.status] = by_status.get(c.status, 0) + 1
        missing = sum(1 for c in creatives if not c.meta.get("aigc_disclosure"))
        rows.append([
            f"<a href='/product?id={esc(p.id)}'>{esc(p.id)}</a>",
            str(len(creatives)),
            esc(", ".join(f"{n} {s}" for s, n in sorted(by_status.items()))),
            (f"<span class=bad>{missing} missing</span>" if missing
             else "<span class=good>all present</span>"),
        ])
    if any_creatives:
        body.append(table(["Product", "Creatives", "Status", "AIGC disclosure"], rows,
                          num_cols={1}))
    else:
        body.append("<p class=mut>No creative batches yet. When a product hits TEST, run "
                    "<code>creative &lt;id&gt;</code> (dry-run is free).</p>")
    body.append("</div>")

    # ── Live ad tests vs break-even ────────────────────────────────────────────
    body.append("<h2>Live ad tests</h2><div class=panel>")
    rows = []
    for p in db.all_products():
        tests = db.tests_for_product(p.id)
        if not tests:
            continue
        summary = summarize_tests(p.id, tests)
        from ..economics.product import breakeven_for
        be = breakeven_for(db, p.id) if db.suppliers_for(p.id) else float("inf")
        hours, _ = hours_below_breakeven(tests, be)
        timer = (f"<span class=bad>{hours:.0f}h / {KILL_HOURS:.0f}h</span>" if hours
                 else "<span class=good>clear</span>")
        roas = summary.avg_roas or 0
        roas_cell = (f"<span class={'good' if roas >= be else 'bad'}>{roas:.2f}</span>"
                     if be != float("inf") else f"{roas:.2f}")
        rows.append([f"<a href='/product?id={esc(p.id)}'>{esc(p.id)}</a>",
                     f"${summary.spend:.0f}", roas_cell,
                     f"{be:.2f}" if be != float("inf") else "—", timer])
    if rows:
        body.append(table(["Product", "Spend", "Avg ROAS", "Break-even", "48h kill timer"],
                          rows, num_cols={1, 2, 3}))
    else:
        body.append("<p class=mut>No live tests. Log daily with "
                    "<code>log-test &lt;id&gt; --spend X --revenue Y</code>.</p>")
    body.append("</div>")
    return page("Advertising", "".join(body), "/advertising")


def page_budget(db: Database, q: dict) -> str:
    body = ["<h1>Budget</h1>"]

    # ── current burn from logged tests ─────────────────────────────────────────
    week_ago = (_date.today() - timedelta(days=7)).isoformat()
    burn = 0.0
    for p in db.all_products():
        burn += sum(t.spend for t in db.tests_for_product(p.id) if t.date >= week_ago)
    body.append("<div class=kpis>" + kpi(f"${burn:,.0f}", "ad spend logged, last 7 days")
                + "</div>")

    # ── month one: initial cash + expected profit ──────────────────────────────
    from ..capital import plan_month_one
    m1_tests = _i(q, "m1_tests", 2)
    m1_budget = _f(q, "m1_budget", 200.0)
    m1_prob = _f(q, "m1_prob", 0.20)
    m1_margin = _f(q, "m1_margin", 0.50)
    body.append("<h2>Month one — initial cash & honest expected profit</h2>"
                "<div class=panel><form class=calc method=get action=/budget>"
                f"<label>Ad tests<input name=m1_tests value='{m1_tests}'></label>"
                f"<label>$ per test<input name=m1_budget value='{m1_budget:g}'></label>"
                f"<label>Winner prob (0–1)<input name=m1_prob value='{m1_prob:g}'></label>"
                f"<label>True margin (0–1)<input name=m1_margin value='{m1_margin:g}'></label>"
                "<button>Recalculate</button></form>")
    try:
        m1 = plan_month_one(tests=m1_tests, test_budget=m1_budget,
                            winner_prob=m1_prob, true_margin=m1_margin)
        body.append(f"<pre>{esc(m1.summary)}</pre>")
    except ValueError as e:
        body.append(f"<p class=bad>{esc(str(e))}</p>")
    body.append("<p class=mut>The expected value is negative by design — month one buys "
                "data, reps, and the option on a winner. Anyone promising month-one "
                "profit is selling something.</p></div>")

    # ── capital / cash-flow calculator ─────────────────────────────────────────
    cap = _f(q, "capital", 5000.0)
    tb = _f(q, "test_budget", 300.0)
    lag = _f(q, "payout_lag", 14.0)
    dad = _f(q, "daily_ad", 50.0)
    dcogs = _f(q, "daily_cogs", 30.0)
    fixed = _f(q, "monthly_fixed", 0.0)
    plan = plan_capital(capital=cap, test_budget=tb, payout_lag_days=lag,
                        daily_ad_spend=dad, daily_cogs=dcogs, monthly_fixed=fixed)
    body.append("<h2>Capital &amp; cash flow (TikTok Shop)</h2><div class=panel>"
                "<form class=calc method=get action=/budget>"
                f"<label>Capital $<input name=capital value='{cap:g}'></label>"
                f"<label>Test budget $<input name=test_budget value='{tb:g}'></label>"
                f"<label>Payout lag (days)<input name=payout_lag value='{lag:g}'></label>"
                f"<label>Daily ad $<input name=daily_ad value='{dad:g}'></label>"
                f"<label>Daily COGS $<input name=daily_cogs value='{dcogs:g}'></label>"
                f"<label>Monthly fixed $<input name=monthly_fixed value='{fixed:g}'></label>"
                "<button>Recalculate</button></form>"
                f"<pre>{esc(plan.summary)}</pre>"
                "<p class=mut>Tracking only — the spend decision stays yours.</p></div>")

    # ── Etsy POD listings calculator ───────────────────────────────────────────
    tgt = _f(q, "pod_target", 1000.0)
    pps = _f(q, "pod_profit", 8.0)
    spl = _f(q, "pod_spl", 0.3)
    cur = _i(q, "pod_current", 0)
    hrs = _f(q, "pod_hours", 5.0)
    mins = _f(q, "pod_minutes", 30.0)
    body.append("<h2>Etsy print-on-demand — how many listings?</h2><div class=panel>"
                "<form class=calc method=get action=/budget>"
                f"<label>Target profit $/mo<input name=pod_target value='{tgt:g}'></label>"
                f"<label>Profit per sale $<input name=pod_profit value='{pps:g}'></label>"
                f"<label>Sales / listing / mo<input name=pod_spl value='{spl:g}'></label>"
                f"<label>Listings live now<input name=pod_current value='{cur}'></label>"
                f"<label>Hours per week<input name=pod_hours value='{hrs:g}'></label>"
                f"<label>Min per listing<input name=pod_minutes value='{mins:g}'></label>"
                "<button>Recalculate</button></form>")
    try:
        pod = plan_pod(target_monthly_profit=tgt, profit_per_sale=pps,
                       sales_per_listing_month=spl, current_listings=cur,
                       hours_per_week=hrs, minutes_per_listing=mins)
        body.append(f"<pre>{esc(pod.summary)}</pre>")
    except ValueError as e:
        body.append(f"<p class=bad>{esc(str(e))}</p>")
    body.append("<p class=mut>Profit per sale = sale price − POD base cost − Etsy fees "
                "(~9.5% incl. payment) − any ads. Measure your real sales/listing after "
                "30 days and re-plan.</p></div>")
    return page("Budget", "".join(body), "/budget")


def page_creators(db: Database) -> str:
    body = ["<h1>UGC &amp; affiliate creators</h1>",
            "<blockquote>The playbook: open an affiliate plan with 15–25% commission, "
            "invite 30–50 small creators (5k–100k) in your niche, send free samples to "
            "the 10 best responders, and iterate on whoever converts. The relationship "
            "stays human — the engine only preps the materials.</blockquote>"]

    body.append("<h2>Where to find creators</h2><div class=panel>")
    rows = [[f'<a href="{href}" target=_blank rel=noopener>{esc(name)}</a>', esc(note)]
            for name, href, note in CREATOR_LINKS]
    body.append(table(["Marketplace", "What it's for"], rows))
    body.append("</div>")

    ready = [s for s in db.board() if s.gates_passed and s.total >= CONFIG.score_threshold]
    body.append("<h2>What to send them</h2><div class=panel>")
    if ready:
        body.append("<p>TEST-ready products to pitch right now:</p><ul>")
        for s in ready:
            p = db.get_product(s.product_id)
            body.append(f"<li><a href='/product?id={esc(s.product_id)}'>"
                        f"{esc(p.name if p else s.product_id)}</a> — build the outreach "
                        f"packet: <code>python -m tt_engine.cli packet {esc(s.product_id)}"
                        f"</code></li>")
        body.append("</ul>")
    else:
        body.append("<p class=mut>No TEST-ready products yet — creator outreach starts "
                    "once something clears the gates at 80+.</p>")
    body.append("<p class=mut>The packet gives you the psychology spine, hooks, and the "
                "offer math — paste those into your creator brief so every video leads "
                "with the trigger that converts.</p></div>")
    return page("Creators", "".join(body), "/creators")


def page_million(db: Database, q: dict) -> str:
    from ..roadmap import SOURCES, VERIFIED_DATE as RM_DATE, plan_million

    body = ["<h1>Road to $1M — the honest math</h1>",
            "<blockquote>Two different targets: <b>$1M revenue</b> (lifetime GMV — hard but "
            "reached by survivors) vs <b>$1M profit</b> (take-home — roughly top-1% "
            "execution). This computes what your target actually requires and places it in "
            "the real seller distribution. It sells nothing.</blockquote>"]

    goal = _f(q, "goal", 1_000_000.0)
    gtype = (q.get("type") or ["revenue"])[0]
    if gtype not in ("revenue", "profit"):
        gtype = "revenue"
    months = _i(q, "months", 24)
    aov = _f(q, "aov", 45.0)
    margin = _f(q, "margin", 0.16)
    pod = _i(q, "pod_listings", 0)

    body.append("<div class=panel><form class=calc method=get action=/million>"
                f"<label>Goal $<input name=goal value='{goal:.0f}'></label>"
                "<label>Type<input name=type value='" + esc(gtype) + "'></label>"
                f"<label>Horizon (months)<input name=months value='{months}'></label>"
                f"<label>AOV $<input name=aov value='{aov:g}'></label>"
                f"<label>Net margin (0–1)<input name=margin value='{margin:g}'></label>"
                f"<label>Etsy POD listings<input name=pod_listings value='{pod}'></label>"
                "<button>Recalculate</button></form>"
                "<p class=mut>Type = <code>revenue</code> or <code>profit</code>. Net margin "
                "~0.16 blended, ~0.35 organic-first (your own content, no affiliate cut).</p>"
                "</div>")

    try:
        plan = plan_million(goal_amount=goal, goal_type=gtype, horizon_months=months,
                            aov=aov, net_margin=margin, pod_listings=pod)
    except ValueError as e:
        body.append(f"<p class=bad>{esc(str(e))}</p>")
        return page("Road to $1M", "".join(body), "/million")

    body.append("<div class=kpis>"
                + kpi(f"${plan.monthly_revenue_needed:,.0f}", "revenue / month needed")
                + kpi(f"{plan.orders_per_day:.0f}", "orders / day")
                + kpi(str(plan.winners_needed), "winning products at scale")
                + kpi(f"${plan.monthly_ad_budget:,.0f}", "implied ad budget / mo")
                + "</div>")
    body.append(f"<div class=panel><p><b>Reality check:</b> {esc(plan.percentile)}</p>")
    if plan.notes:
        body.append("<ul>" + "".join(f"<li>{esc(n)}</li>" for n in plan.notes) + "</ul>")
    body.append("</div>")

    # milestone ladder
    body.append("<h2>Milestone ladder — survive the early rungs first</h2><div class=panel>")
    for m in plan.milestones:
        goalflag = (" <span class='chip TEST'>YOUR GOAL</span>" if m.is_goal else "")
        body.append(
            f"<div class=step><b>${m.monthly_revenue:,.0f}/mo — {esc(m.name)}</b>{goalflag}"
            f"<div class=mut>{esc(m.detail)}</div>"
            f"<div class=mut><i>odds: {esc(m.odds)}</i></div></div>"
        )
    body.append("</div>")

    # ── the $100k month, itemized ──────────────────────────────────────────────
    from ..roadmap import plan_scale
    scale_rev = _f(q, "scale_rev", 100_000.0)
    body.append("<h2>The $100k month, itemized</h2>")
    try:
        sp = plan_scale(monthly_revenue=scale_rev, aov=aov, net_margin=margin)
    except ValueError as e:
        body.append(f"<p class=bad>{esc(str(e))}</p>")
    else:
        body.append("<div class=kpis>"
                    + kpi(f"${sp.monthly_profit:,.0f}", "take-home / mo")
                    + kpi(str(sp.winners_needed), "concurrent winners")
                    + kpi(f"{sp.videos_per_week}", "videos / week")
                    + kpi(f"${sp.working_capital:,.0f}", "working capital to run it")
                    + "</div>")
        body.append("<div class=panel>")
        body.append(table(["Line item", "$/mo"], [
            ["Ad budget (fronted at 3.0× blended ROAS)", f"${sp.monthly_ad_budget:,.0f}"],
            ["COGS float (TikTok payout lag ~14d)", f"${sp.cogs_float:,.0f}"],
            ["Contingency (15%)", f"${sp.contingency:,.0f}"],
            ["<b>Working capital total</b>", f"<b>${sp.working_capital:,.0f}</b>"],
        ], num_cols={1}))
        body.append(f"<p class=mut>~{sp.orders_per_day:.0f} orders/day at "
                    f"${sp.aov:.0f} AOV · ~{sp.affiliates_target}+ active affiliates "
                    "(top-seller pattern). Change <code>scale_rev</code>, "
                    "<code>aov</code> or <code>margin</code> in the form above to "
                    "re-itemize.</p>")
        body.append("<ul>" + "".join(f"<li>{esc(n)}</li>" for n in sp.notes) + "</ul>")
        body.append("</div>")

    # the odds, plainly
    body.append("<h2>The odds, stated plainly</h2><div class=panel><ul>"
                "<li>Over half of all TikTok Shops are inactive; fewer than 10% of new "
                "sellers survive year one.</li>"
                "<li>Only ~1.5% of dropshipping stores ever earn more than $50k total; "
                "~1–5% build a sustainable business.</li>"
                "<li>The top 1% of US sellers drive ~60% of GMV; the median seller does "
                "~$1,150/mo. The distribution is brutally top-heavy.</li>"
                "<li>This engine doesn't beat those odds by magic — it compresses time and "
                "enforces discipline (real landed cost, the 45% margin gate, the 48h kill "
                "timer, tuned scoring). The near-certain payoff is the skill and the "
                "system; the $1M is the low-probability upside. Build for the former.</li>"
                "</ul></div>")

    body.append(f"<h2>Sources (verified {RM_DATE})</h2><div class=panel><ul>")
    body.extend(f"<li><a href='{esc(u)}' target=_blank rel=noopener>{esc(u)}</a></li>"
                for u in SOURCES)
    body.append("</ul></div>")
    return page("Road to $1M", "".join(body), "/million")


def page_search(db: Database, q: dict) -> str:
    query = (q.get("q") or [""])[0].strip()
    cat = (q.get("category") or [""])[0].strip()
    min_p = _f(q, "min_price", 0.0)
    max_p = _f(q, "max_price", 0.0)

    from ..sourcing.catalog import TARGET_MULTIPLE

    # A real dropdown of the categories that actually exist in the data — the old
    # free-text field couldn't tell you "home" was the only value present.
    cats = sorted({p.category for p in db.all_products() if p.category})
    cat_opts = "<option value=''>all categories</option>" + "".join(
        f"<option value='{esc(c)}'{' selected' if c == cat else ''}>{esc(c)}</option>"
        for c in cats)

    body = ["<h1>Search products</h1>",
            "<div class=panel><p class=label>Add products fast</p>"
            "<p>Scroll TikTok Creative Center or Amazon yourself, copy what you see, "
            "and paste it here — one product per line. Messy is fine.</p>"
            "<form method=post action='/paste'>"
            "<textarea name=blob rows=7 class=pastebox placeholder=\"Doorway Pull Up "
            "Bar $34.99 fitness&#10;Scalp Massager - $12.99 (beauty)&#10;Blue Light "
            "Glasses  19.99\"></textarea>"
            "<div style='margin-top:10px'><button class=btn type=submit>Add these "
            "products</button></div></form>"
            "<p class=mut>Adding costs nothing. Anything it can't read is reported, "
            "never silently dropped.</p></div>",
            "<div class=panel><form class=calc method=get action=/search>"
            f"<label>Keyword<input type=text name=q value='{esc(query)}'></label>"
            f"<label>Category<select name=category>{cat_opts}</select></label>"
            f"<label>Min price $<input name=min_price value='{min_p:g}'></label>"
            f"<label>Max price $<input name=max_price value='{max_p:g}'></label>"
            "<button type=submit>Search</button></form>"
            "<p class=mut>Searches everything you have imported or added. It does not scrape "
            "TikTok or Amazon — feed it exports and it searches those.</p></div>"]

    def _price_cell(p, metrics):
        """Observed market price if we have demand data; otherwise the supplier-derived
        target price (same formula as Catalog) so the two views agree, marked '~' and
        explained so it is never confused with a real observation."""
        if metrics:
            return f"${metrics[-1].price:.2f}", metrics[-1].price
        sup = db.suppliers_for(p.id)
        if sup:
            best = min(sup, key=lambda s: s.cost + s.ship_cost)
            tgt = round((best.cost + best.ship_cost) * TARGET_MULTIPLE, 2)
            return (f"<span class=mut title='target price from supplier landed cost — "
                    f"no observed demand data yet'>~${tgt:.2f}</span>", tgt)
        return "—", None

    rows = []
    for p in db.all_products():
        if query and query.lower() not in p.name.lower() and query.lower() not in p.id.lower():
            continue
        if cat and p.category.lower() != cat.lower():
            continue
        metrics = db.metrics_for(p.id)
        price_html, price = _price_cell(p, metrics)
        if min_p and (price is None or price < min_p):
            continue
        if max_p and (price is None or price > max_p):
            continue
        score = db.latest_score(p.id)
        sr = pipeline.score_stored(db, p.id) if metrics else None
        units = [float(m.units) for m in metrics][-35:]
        rows.append((score.total if score else -1, [
            f"<a href='/product?id={esc(p.id)}'>{esc(p.id)}</a>",
            esc(p.name), esc(p.category),
            price_html,
            f"{score.total:.0f}" if score else "—",
            chip(verdict(score.gates_passed, score.total)) if score else "—",
            stage_chip(sr.lifecycle.stage) if sr else "—",
            sparkline(units, width=120, height=28) if len(units) >= 2 else "—",
        ]))
    rows.sort(key=lambda r: r[0], reverse=True)

    added = (q.get("added") or [""])[0]
    if added.isdigit():
        skipped = (q.get("skipped") or ["0"])[0]
        extra = (f" {skipped} line(s) couldn't be read." if skipped.isdigit()
                 and int(skipped) else "")
        body.insert(1, f"<blockquote><b>Added {esc(added)} product(s).</b>{esc(extra)} "
                       "Next: get a real supplier cost for each, then check the "
                       "scorecard.</blockquote>")
    body.append(f"<h2>{len(rows)} result(s)</h2><div class=panel>")
    if rows:
        body.append(table(["Product", "Name", "Category", "Price", "Score", "Verdict",
                           "Lifecycle", "Trend"], [r for _, r in rows], num_cols={3, 4}))
        body.append("<p class=mut>Prices marked <span class=mut>~</span> are target "
                    "prices derived from supplier cost (no observed demand yet) — the "
                    "same number the Catalog shows; plain prices are observed.</p>")
    else:
        body.append(empty_state("🔍", "Nothing matches those filters.",
                    "<a class=btn href='/search'>Clear filters</a>"))
    body.append("</div>")
    return page("Search", "".join(body), "/search")


_SUGGESTED_QUESTIONS = [
    "What should I do next?",
    "Which product should I test first and why?",
    "What's my true profit after all fees?",
    "Where do I source with fast shipping?",
    "When do I kill a test?",
    "How do I find products that will sell?",
]


def page_assistant(db: Database, q: dict) -> str:
    from ..assistant import answer as assistant_answer

    question = (q.get("q") or [""])[0].strip()
    body = ["<h1>Assistant</h1>",
            "<p>Ask anything about your products, your numbers, or what to do next. "
            "Answers come from your real data — it never makes numbers up, and it never "
            "runs anything for you.</p>",
            "<div class=panel><form class=calc method=get action=/assistant>"
            f"<label style='flex:1;min-width:320px'>Question"
            f"<input type=text name=q value='{esc(question)}' style='width:100%' "
            f"placeholder='Ask about your board, next steps, fees, sourcing…'></label>"
            "<button type=submit>Ask</button></form>",
            "<p class=mut suggest>Try: "
            + " · ".join(
                f"<a href='/assistant?q={esc(s.replace(' ', '+'))}' "
                f"data-q=\"{esc(s)}\">{esc(s)}</a>"
                for s in _SUGGESTED_QUESTIONS)
            + "</p>"]

    if not CONFIG.llm_available:
        body.append("<p class=mut>ℹ️ <code>ANTHROPIC_API_KEY</code> isn't set, so answers "
                    "come from <b>offline routing</b> — it matches your question to the "
                    "relevant live data and knowledge sections. Set the key in "
                    "<code>.env</code> for conversational answers grounded in the same "
                    "data.</p>")
    body.append("</div>")

    if question:
        result = assistant_answer(db, question)
        mode = ("<span class='chip TEST'>LLM</span>" if result.mode == "llm"
                else "<span class='chip info'>offline routing</span>")
        body.append(f"<h2>Answer {mode}</h2>"
                    f"<div class=panel>{md_to_html(result.text)}</div>")
        if result.mode == "offline":
            body.append("<p class=mut>Set <code>ANTHROPIC_API_KEY</code> in "
                        "<code>.env</code> for conversational answers grounded in the "
                        "same data.</p>")
    return page("Assistant", "".join(body), "/assistant")


# ── HTTP plumbing ────────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    db_path: str = CONFIG.db_path

    def do_GET(self):  # noqa: N802 (http.server API)
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            with Database(self.db_path) as db:
                if url.path == "/":
                    html = page_overview(db)
                elif url.path == "/product":
                    pid = (q.get("id") or [""])[0]
                    html = page_product(db, pid)
                    if html is None:
                        return self._send(404, page("Not found",
                                                    f"<h1>No product {esc(pid)}</h1>"))
                elif url.path == "/restyle":
                    html = page_restyle(db, (q.get("id") or [""])[0],
                                        (q.get("msg") or [""])[0])
                elif url.path == "/restyle/approve":
                    jid = (q.get("id") or [""])[0]
                    if jid.isdigit():
                        db.update_restyle_job(int(jid), status="approved")
                    return self._redirect(f"/restyle?id={jid}")
                elif url.path == "/shop":
                    pid = (q.get("id") or [""])[0]
                    html = page_shop(db, pid)
                    if html is None:
                        return self._send(404, page("Not found",
                                                    f"<h1>No product {esc(pid)}</h1>"))
                elif url.path == "/profit":
                    html = page_profit(db)
                elif url.path == "/performance":
                    html = page_performance(db)
                elif url.path == "/research":
                    pid = (q.get("id") or [""])[0]
                    html = page_research(db, pid)
                    if html is None:
                        return self._send(404, page("Not found",
                                                    f"<h1>No product {esc(pid)}</h1>"))
                elif url.path == "/catalog":
                    html = page_catalog(db, (q.get("category") or [""])[0])
                elif url.path == "/audit":
                    html = page_audit(db)
                elif url.path == "/launch":
                    html = page_launch(db)
                elif url.path == "/playbook":
                    html = page_playbook(db)
                elif url.path == "/playbook/toggle":
                    step_id = (q.get("id") or [""])[0]
                    done = (q.get("done") or ["1"])[0] == "1"
                    playbook_toggle(db, step_id, done)  # unknown/auto ids are a silent no-op
                    return self._redirect("/playbook")
                elif url.path == "/autopilot/run":
                    from .. import autopilot
                    autopilot.run(db)               # propose + policy-auto only; no spend
                    return self._redirect("/")
                elif url.path == "/autopilot/approve":
                    from .. import autopilot
                    aid = (q.get("id") or ["0"])[0]
                    item = db.autopilot_action(int(aid)) if aid.isdigit() else None
                    # Browser approval is for INTERNAL steps and product-selection
                    # DECISIONS (both are free) — anything that spends money stays a
                    # deliberate CLI step (design invariant: dashboard never spends).
                    if (item and item["kind"] in ("internal", "decision")
                            and item["status"] == "pending"):
                        try:
                            autopilot.approve(db, item["id"])
                        except ValueError:
                            pass
                    return self._redirect("/")
                elif url.path == "/autopilot/reject":
                    from .. import autopilot
                    aid = (q.get("id") or ["0"])[0]
                    if aid.isdigit():
                        try:
                            autopilot.reject(db, int(aid))
                        except ValueError:
                            pass
                    return self._redirect("/")
                elif url.path == "/advertising":
                    html = page_advertising(db)
                elif url.path == "/shot-mode":
                    from ..creative.realism import SHOT_MODES
                    m = (q.get("set") or [""])[0]
                    if m in SHOT_MODES:
                        db.set_setting("shot_mode", m)     # free toggle, no spend
                    return self._redirect("/advertising")
                elif url.path == "/publish":
                    html = page_publish(db, (q.get("id") or [""])[0],
                                        (q.get("confirm") or [""])[0] == "1")
                elif url.path == "/face":
                    return self._send_face((q.get("actor") or [""])[0])
                elif url.path == "/actors":
                    html = page_actors(db, (q.get("use") or [""])[0])
                elif url.path == "/actors/new":
                    from ..creative import create_spec
                    actor = (q.get("actor") or [""])[0]
                    prod = (q.get("product") or [""])[0]
                    sid = create_spec(db, prod, actor_slug=actor)
                    if sid is None:
                        return self._redirect("/actors")
                    return self._redirect(f"/product?id={prod}")
                elif url.path == "/actors/variants":
                    from ..creative import create_variants
                    prod = (q.get("product") or [""])[0]
                    create_variants(db, prod)          # one spec per roster actor
                    return self._redirect(f"/product?id={prod}" if prod else "/actors")
                elif url.path == "/how":
                    html = page_how(db)
                elif url.path == "/ideas":
                    html = page_ideas(db)
                elif url.path == "/organic":
                    html = page_organic(db)
                elif url.path == "/styles":
                    html = page_styles(db)
                elif url.path == "/budget":
                    html = page_budget(db, q)
                elif url.path == "/creators":
                    html = page_creators(db)
                elif url.path == "/million":
                    html = page_million(db, q)
                elif url.path == "/search":
                    html = page_search(db, q)
                elif url.path == "/assistant":
                    html = page_assistant(db, q)
                else:
                    return self._send(404, page("Not found", "<h1>404</h1>"))
            self._send(200, html)
        except Exception as e:  # show the error instead of a hung tab (local tool)
            self._send(500, page("Error", f"<h1>Error</h1><pre>{esc(repr(e))}</pre>"))

    def do_POST(self):  # noqa: N802 (http.server API)
        """Only the restyle upload posts. Creating a draft never spends money —
        generation stays a separate, explicitly confirmed CLI step."""
        from urllib.parse import quote
        url = urlparse(self.path)
        if url.path == "/actors/face":
            return self._post_actor_face()
        if url.path == "/paste":
            return self._post_paste()
        if url.path != "/restyle/new":
            return self._send(404, page("Not found", "<h1>404</h1>"))
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > _MAX_UPLOAD:
            return self._redirect("/restyle?msg=" + quote(
                f"upload must be between 1 byte and {_MAX_UPLOAD // (1024*1024)}MB"))
        form = parse_multipart(self.rfile.read(length),
                               self.headers.get("Content-Type", ""))
        if "__file__" not in form:
            return self._redirect("/restyle?msg=" + quote("no video file received"))

        filename, data = form["__file__"]
        changes = {k: form.get(k, "").strip()
                   for k in ("wall", "room", "wardrobe", "lighting", "mood")
                   if form.get(k, "").strip()}
        try:
            from ..creative import restyle as rs
            path = save_upload(filename, data)
            with Database(self.db_path) as db:
                jid = rs.create_restyle(
                    db, form.get("product_id", ""), path, changes,
                    actor_slug=form.get("actor", ""),
                    i_own_this_footage=form.get("own") == "1")
            return self._redirect(f"/restyle?id={jid}")
        except Exception as e:
            return self._redirect("/restyle?msg=" + quote(f"{type(e).__name__}: {e}"))

    _IMG_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                  ".webp": "image/webp"}

    def _post_paste(self) -> None:
        """Bulk-add pasted products. Free — it only writes rows, never spends."""
        from urllib.parse import parse_qs as _pq, quote, unquote_plus
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 2 * 1024 * 1024:
            return self._redirect("/search")
        raw = self.rfile.read(length).decode("utf-8", "replace")
        blob = (_pq(raw).get("blob") or [""])[0]
        if not blob.strip():
            return self._redirect("/search")
        from ..paste import paste_products
        with Database(self.db_path) as db:
            res = paste_products(db, blob)
        return self._redirect(f"/search?added={len(res.added)}"
                              f"&skipped={len(res.skipped)}")

    def _post_actor_face(self) -> None:
        """Save an actor's reference photo beside their bible, named after it, so
        `load_persona` picks it up automatically on the next read."""
        from urllib.parse import quote
        from ..creative.persona import persona_by_slug
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 20 * 1024 * 1024:
            return self._redirect("/actors?msg=" + quote("photo must be under 20MB"))
        form = parse_multipart(self.rfile.read(length),
                               self.headers.get("Content-Type", ""))
        slug = form.get("actor", "")
        p = persona_by_slug(slug) if slug else None
        if p is None or "__file__" not in form:
            return self._redirect("/actors")
        filename, data = form["__file__"]
        suffix = Path(filename).suffix.lower()
        if suffix not in self._IMG_TYPES:
            return self._redirect(f"/actors?use={quote(slug)}")
        # Named after the bible so _find_avatar resolves it with no config.
        dest = Path(p.source_path).with_suffix(suffix)
        for other in self._IMG_TYPES:            # one face per actor — replace, not stack
            stale = Path(p.source_path).with_suffix(other)
            if stale.exists() and stale != dest:
                stale.unlink()
        dest.write_bytes(data)
        return self._redirect(f"/actors?use={quote(slug)}")

    def _send_face(self, slug: str) -> None:
        """Serve an actor's reference photo. Only ever serves the exact path recorded
        on a known persona — the slug is looked up, never joined into a path, so a
        crafted `actor=` can't reach an arbitrary file."""
        from ..creative.persona import persona_by_slug
        p = persona_by_slug(slug) if slug else None
        if p is None or not p.avatar:
            return self._send(404, page("Not found", "<h1>No photo</h1>"))
        path = Path(p.avatar)
        ctype = self._IMG_TYPES.get(path.suffix.lower())
        if ctype is None or not path.exists():
            return self._send(404, page("Not found", "<h1>No photo</h1>"))
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location: str) -> None:
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()

    def _send(self, code: int, html: str) -> None:
        data = html.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # quiet by default
        pass


def make_server(db_path: str, host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"db_path": db_path})
    return ThreadingHTTPServer((host, port), handler)


def run(db_path: str, host: str = "127.0.0.1", port: int = 8787) -> None:
    srv = make_server(db_path, host, port)
    print(f"ENGINE dashboard → http://{host}:{srv.server_address[1]}  (Ctrl-C to stop)")
    print(f"DB: {db_path}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.server_close()
