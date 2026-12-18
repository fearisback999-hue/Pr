# TikTok Shop Product Intelligence Engine

A detection-first operating system for finding, validating, launching, and scaling
ecommerce products on TikTok Shop. Built to the **Master Build Brief** — read
[`docs/THESIS.md`](docs/THESIS.md) (Part 0) before changing anything; it shapes every
design decision here.

> **The honest framing:** No system predicts winners. This one *shifts odds and
> compresses time* — it detects steep sales acceleration while competition is still
> low, scores the opportunity, and assembles the attack packet so you can move before
> the window closes. The data feeds are rented (anyone can buy them). The durable edge
> is **detection speed, creative throughput, fast fulfillment, and a scoring model
> tuned to your own results** (Part 13).

---

## What it does (the pipeline)

```
   data feeds            detection            scoring            enrichment           output
 ┌────────────┐      ┌──────────────┐    ┌─────────────┐    ┌──────────────┐    ┌──────────────┐
 │ Kalodata   │      │ momentum     │    │ 100-pt algo │    │ economics    │    │ opportunity  │
 │ EchoTik    │ ───▶ │ saturation   │──▶ │ 6 subscores │──▶ │ psychology   │──▶ │ report +     │
 │ (+ mock)   │      │ trigger      │    │ hard gates  │    │ sourcing     │    │ attack       │
 └────────────┘      │ window est.  │    └─────────────┘    │ creative kit │    │ packets      │
                     └──────────────┘                       └──────────────┘    └──────────────┘
```

A product surfaces only if it scores **≥ 80/100 AND clears every hard gate**
(margin floor, return-risk, no trademark, allowed category, **not commodity-saturated**).
For each survivor the engine emits a **window estimate** ("good product, ~18 days of
runway") and, when configured, auto-builds the Higgsfield creative kit.

> **Niche over commodity (by design).** Generic me-too products — pimple patches, 40oz
> tumblers, phone stands — don't work: competition floods in the moment they pop and
> there's no defensible edge. So the engine **rejects** them. A crowded category
> (saturation ≥ 65) is a hard gate regardless of momentum or margins, and a
> **differentiation** sub-score pulls generic commodities below the bar even while their
> current competition is still low. What surfaces instead is defensible niche demand — a
> hobby tool, a problem-specific pet product, an aesthetic accessory — where you can
> actually own the window. In the sample feed, the pimple patches get KILLED as
> commodity-saturated while a sourdough scoring lame and a cowhide guitar strap are the
> ATTACK winners.

## Quick start

> Operating the engine day-to-day? Start with **[`docs/PROFIT_LOOP.md`](docs/PROFIT_LOOP.md)**:
> research, competitor teardowns, ad concepts, per-video results and the stop/fix/scale
> calls, all judged on contribution profit rather than views. What needs a key or a paid
> plan is in [`docs/SETUP_KEYS.md`](docs/SETUP_KEYS.md), and the fee and tool research
> (with sources) is in [`docs/TOOLS_RESEARCH.md`](docs/TOOLS_RESEARCH.md). The older
> Phase 1/Phase 2 runbook is [`docs/OPERATING.md`](docs/OPERATING.md). For the full
> company-level operating system (architecture, SOPs, decision trees, creator/ads/landing
> playbooks, compliance checklists, the 90-day roadmap), read
> **[`docs/OPERATING_SYSTEM.md`](docs/OPERATING_SYSTEM.md)**.

```bash
# 0. Brand new to this? The zero-to-hero checklist for the WHOLE business — entity/tax
#    setup, TikTok Shop + Etsy accounts, capital planning, sourcing, the engine's own
#    loop, paid traffic, creator outreach, scaling, ongoing compliance — in order.
python -m tt_engine.cli playbook
python -m tt_engine.cli playbook-check biz-structure   # check off a manual step once done

# 1. Seed a realistic sample dataset (no API keys needed — uses the mock feed)
python -m tt_engine.cli seed

# — or bring real data in by hand (Phase 1: no scrapers, CSV + manual entry only) —
python -m tt_engine.cli import-csv exports/kalodata.csv --source kalodata
python -m tt_engine.cli add --name "Cloud Slippers" --category home --id P-CLOUD
python -m tt_engine.cli add-metric P-CLOUD --units 120 --price 24.99
python -m tt_engine.cli add-supplier P-CLOUD --cost 4.50 --ship-cost 1.00  # REQUIRED to score economics

# 2. ⭐ Find the best winning products to move on now — ranked, with the "why"
python -m tt_engine.cli find --top 5

# (or) run the daily detection + scoring pass, then read one product's full scorecard
python -m tt_engine.cli daily
python -m tt_engine.cli scorecard P-CLOUD          # every sub-score + verdict KILL/WATCH/TEST

# 3. Run a live test: log spend/revenue daily; the 48h below-break-even timer flags KILL
python -m tt_engine.cli log-test P-CLOUD --spend 40 --revenue 30
python -m tt_engine.cli validate P-CLOUD
python -m tt_engine.cli log-result P-CLOUD --decision kill   # concluded → feeds Part 13

# Phase 2 — psychology, creative (Higgsfield MCP), feedback
python -m tt_engine.cli psych P-CLOUD --file comments.txt
python -m tt_engine.cli creative P-CLOUD                     # dry-run plan; --confirm to spend
python -m tt_engine.cli export-creatives P-CLOUD             # blocks assets missing AIGC disclosure
python -m tt_engine.cli report-monthly --month 2026-07       # recalibration suggestions only

# ⭐ The dashboard — everything on one site (playbook, board, scorecards,
#    advertising, budget + Etsy POD planner, creator marketplaces, next-step guide)
python -m tt_engine.cli serve                    # → http://127.0.0.1:8787
python -m tt_engine.cli serve --host 0.0.0.0     # reachable from other devices

# What to do next, per product (same guide the dashboard shows)
python -m tt_engine.cli next

# Etsy print-on-demand: how many listings to publish for a profit target
python -m tt_engine.cli pod --target 1000 --profit 8

# Road to $1M — the honest milestone math (revenue vs profit, with the real odds)
python -m tt_engine.cli roadmap                       # $1M revenue in 24 months
python -m tt_engine.cli roadmap --type profit --months 12   # the hard million

# Deep-dive one product: full market analysis, the creative pack, landing copy
python -m tt_engine.cli analyze P-CLOUD               # SWOT/risks/audience/offers, data-cited
python -m tt_engine.cli creative-pack P-CLOUD --out pack.md   # 50 hooks, 50 concepts, 40 scripts…
python -m tt_engine.cli landing P-CLOUD --out landing.md      # compliance-swept page copy
python -m tt_engine.cli search --q strap --min-price 20       # search your product DB

# ⭐ Select by expected DOLLARS, not points — EV queue, revenue ceilings, $100k math
python -m tt_engine.cli select                        # test queue ranked by EV at the TRUE fee stack
python -m tt_engine.cli scale                         # the $100k month itemized: winners, ads, working capital
python -m tt_engine.cli month-one                     # initial cash needed + honest expected P&L
python -m tt_engine.cli optimize P-CLOUD --price 24.99 --cost 4.50   # true-stack offer sweep

# ⭐ The AI creator program — ONE labeled persona is the ad engine
python -m tt_engine.cli persona                       # parse + validate the creator bible (docs/persona/CREATOR.md)
python -m tt_engine.cli ai-plan P-CLOUD               # fit, format mix, Spark loop, lane economics
python -m tt_engine.cli production P-CLOUD            # step-by-step video runbook: actor → frames → animate → voice
python -m tt_engine.cli slideshows P-CLOUD            # photo-mode carousels: the cheap-volume lever

# ⭐ Autopilot — automated, but every step is approval-gated
python -m tt_engine.cli autopilot run                 # propose every product's next step into a queue
python -m tt_engine.cli autopilot approve 3           # approval executes it (spend steps are NEVER auto)
python -m tt_engine.cli autopilot policy needs-score auto   # graduate a SAFE internal step to auto

# Ask the assistant anything — answered from your live DB + the engine's knowledge
python -m tt_engine.cli ask "which product should I fund first"

# Reports & ops
python -m tt_engine.cli weekly --out reports/out
python -m tt_engine.cli board
python -m tt_engine.cli export --out reports/out/board.csv
python -m tt_engine.cli capital --capital 5000 --test-budget 300 --daily-ad 50 --daily-cogs 30
python -m tt_engine.cli health --ship-days 4 --refund-rate 0.03
```

Everything above runs **offline** with deterministic logic. Wire in real data and the
Claude API by filling `.env` (see `.env.example`) and implementing the feed adapters'
`fetch()` methods.

## Finding *real* winners (the honest part)

`find` ranks the best attack-ready products from whatever feed it's given. Out of the box
that's the **sample feed** — so the results are illustrative, not real market finds (the
command says so in its banner). The engine doesn't conjure winners; it detects
acceleration in real velocity data. To find actual TikTok Shop winners:

1. Get a velocity source — **Kalodata** (Enterprise API) and/or **EchoTik** (cheaper,
   Growth-Velocity alerts). The data is *rented*: it's not your moat, your detection speed
   and feedback loop are (Part 0). **No API budget?** Export CSVs by hand from the vendor
   UI and `import-csv` them — same detection, scoring, and gates, zero integration work.
2. **CSV import is the working path today.** The Kalodata and EchoTik API adapters are
   not written: both vendors sell API access on paid plans whose endpoints come with
   the contract, so the engine refuses rather than guess a URL. Setting
   `TT_PRIMARY_FEED=kalodata` (or `echotik`) stops with instructions to use
   `import-csv`. Once you have API docs, implement the adapter's `fetch()` in
   `tt_engine/feeds/`: map the vendor's daily series onto `units / gmv / price / sellers
   / promo_videos / ads / avg_ad_age` and keep the "third-party estimate" label.
3. Everything a research tool reports is an estimate. The engine labels it that way;
   your supplier quote, your listing price and your measured results are what it
   treats as verified (see `dossier`).
4. Stack a **second** source and cross-confirm (`detection.cross_confirm`) before trusting
   a trigger — one rented feed can lag or be wrong.

What the engine guarantees is *discipline*, not magic: it only surfaces products with real
acceleration, low-but-rising saturation, runway left on the clock, healthy margins after
the 6% fee, and no compliance/return landmines — then ranks them by how good the bet is.
Most products you test will still lose money; that's structural (Appendix D).

## Build order (Part 14 — do not build it all at once)

| Phase | Status | What |
|---|---|---|
| **1 — Detection core** | ✅ built | one velocity source, momentum + saturation detector, ranked list with window estimates |
| **2 — Enrichment** | ✅ built | supplier-API economics, return-risk + psychology LLM passes |
| **3 — Creative** | ✅ built | Higgsfield brief / hooks / scripts / compliance pipeline (adapter stubbed) |
| **4 — Creator outreach** | ✅ built | affiliate funnel + outreach logistics (relationship stays human) |
| **5 — Feedback loop** | ✅ built | pipe your own results back in, recalibrate the Part-3 weights |

> ⚠️ **The builder's trap (Part 12):** building the engine *feels* like progress while
> it quietly lets you avoid the part that teaches you the business — talking to
> customers, eating losing tests, doing outreach. Run the store. The engine is the
> asset; the profitable brand is the low-probability upside on top.

## Layout

```
tt_engine/
  config.py          # env + tunables
  db/                # SQLite schema + models (Part 12 tables)
  feeds/             # data-feed adapters (mock + Kalodata/EchoTik stubs)   — Part 2
  detection/         # momentum, saturation, trigger, window, lifecycle, cross-confirm — Part 2
  analysis.py        # market analysis: SWOT/risks/audience/offers, every claim data-cited
  scoring/           # 100-pt algorithm, 6 subscores, hard gates            — Part 3
  psychology/        # LLM pass over reviews/comments                       — Part 4
  economics/         # landed cost, margin, break-even ROAS, max CAC, offer — Part 5
  sourcing/          # supplier scoring                                     — Part 6
  selection/         # EV test queue, revenue ceilings, "can it carry $100k?" math
  creative/          # hooks, scripts, brief, compliance, Higgsfield        — Part 7
                     #   + persona (creator bible parser), realism (naturalism v2 +
                     #   image prompts), production (keyframe-first Seedance runbook),
                     #   slideshow (photo-mode carousels), ai_creator (fit + Spark plan)
  autopilot.py       # approval-gated automation: propose → approve → execute (audit trail)
  distribution/      # affiliate / creator outreach funnel                  — Part 8
  validation/        # 30-day framework, kill/scale thresholds              — Part 9
  account/           # Shop Performance Score proxy + throttle warnings     — Part 10
  capital/           # payout float, runway, tests you can afford, Etsy POD planner — Part 11
  playbook.py        # zero-to-hero checklist for the WHOLE business, not just the engine
  roadmap.py         # Road to $1M — milestone math + the real seller-distribution odds
  feedback/          # outcome ingestion + weight recalibration             — Part 13
  reports/           # opportunity report, attack packets, scorecards, Appendix-A CSV
  web/               # the local dashboard (stdlib http.server, read-only)
  guide.py           # "what do I do next" — derives the next action from DB state
  llm/               # Claude API client (offline fallback)
  pipeline.py        # orchestration
  cli.py             # seed/daily/weekly/board/score/packet/validate/
                     #   recalibrate/plan/export/capital/health
scripts/             # cron wrappers
tests/               # 296 tests across every part + end-to-end smoke + CLI workflow
docs/THESIS.md       # Part 0 — the operating thesis (read first)
docs/PROFIT_LOOP.md  # the daily loop: research → concepts → results → stop/fix/scale
docs/SETUP_KEYS.md   # what needs a key, a subscription or your approval
docs/TOOLS_RESEARCH.md  # fees, GMV Max, research data and AI tools, with sources
docs/OPERATING.md    # the Phase 1/2 runbook
docs/OPERATING_SYSTEM.md  # the full company OS: SOPs, decision trees, creator/ads/LP playbooks
docs/persona/CREATOR.md   # the creator bible ("Maya") — parsed into every prompt
docs/research/AI_VIDEO_REALISM.md  # sourced research: Soul ID, keyframe-first, voice pinning
```

## Realistic expectations (Appendix D — reread when excited)

This engine improves your odds and saves time. It does **not** guarantee profit, and
most products you test will lose money. That is structural, not a bug: test many, most
fail, a few winners pay for the failures. The near-certain payoff is the skill and the
system. The profitable brand is the upside — won on execution, fulfillment, creative,
and capital far more than on which product you picked.
