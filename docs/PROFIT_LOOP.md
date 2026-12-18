# The profit loop: from product idea to a stop, fix or scale call

The goal is **contribution profit**: what's left of each sale after product cost,
TikTok's fees, creator commission and refunds, minus what the ads cost. Views are an
input, not the goal. A product with 100,000 views and no profit is a loss, and the engine
will say so.

Every command below runs offline against your own database. None of them spends money,
publishes anything, places orders or contacts anyone. Those steps happen in Seller
Center, Ads Manager and your supplier's site, and only when you do them.

Commands are written as `python -m tt_engine.cli <command>`. In PowerShell, run them
from the repo folder (`cd C:\Users\Hamma\Documents\Pr`). The dashboard
(`python -m tt_engine.cli serve`, then open the address it prints, normally
http://127.0.0.1:8787) shows the same numbers on **Engine → Research** and
**Money → Performance**.

## The loop at a glance

| Step | What you do | Commands |
|---|---|---|
| 1. Research | Bring in market data and a supplier quote, then rank | `import-csv`, `add-supplier`, `daily`, `dossier` |
| 2. Competitors | Write down what rival ads do, then find the gaps | `teardown`, `import-teardowns`, `intel` |
| 3. Concepts | Generate 10–20 labeled briefs for one product | `concepts --save` |
| 4. Film and post | Film the real demo, label AI, upload (you) | `concepts --saved` |
| 5. Results | Export the creative report and import it | `import-ads` |
| 6. Decide | Stop, fix, keep testing or scale, per product and per video | `performance`, `videos`, `validate` |
| 7. Learn | See which styles and hooks earn orders, then brief again | `learn`, `concepts` |

## 1. Research: find products worth testing

```powershell
python -m tt_engine.cli import-csv exports\kalodata.csv --source kalodata
python -m tt_engine.cli add-supplier P-XXXX --cost 4.50 --ship-cost 1.00 --ship-days 6 --us-warehouse
python -m tt_engine.cli daily
python -m tt_engine.cli dossier --top 10 --brief      # the ranking
python -m tt_engine.cli dossier P-XXXX                # one product, all twelve criteria
```

**Where the data comes from.** Research tools (Kalodata, FastMoss, EchoTik) sell
estimates built from public data. Export their CSV by hand and import it; if a column
isn't recognized, add `--map "Their Column=field"`. The engine never scrapes TikTok or
any other site, and the Kalodata and EchoTik API adapters are not connected (see
`SETUP_KEYS.md`).

**The supplier quote is not optional.** With no landed cost on file, the product can't
be judged on profit and its verdict is FIX FIRST. A guessed cost would decide real
money, so the engine refuses to guess.

**Reading the dossier.** Each product gets the 100-point score regrouped into twelve
criteria, and every line says where its number came from:

| # | Criterion | Max | Typical source |
|---|---|---|---|
| 1 | Demand | 10 | third-party estimate (research tool) |
| 2 | Trend momentum | 12 | third-party estimate |
| 3 | Competition | 13 | third-party estimate |
| 4 | Profit margin | 12 | your number (supplier quote, your fee settings) |
| 5 | Advertising potential | 28 | engine estimate |
| 6 | Viral potential | 7 | engine estimate (sharper once you paste reviews) |
| 7 | Audience | 10 | engine estimate until you set `--audience` |
| 8 | Pricing | 2 | third-party estimate, or your listing price |
| 9 | Shipping | check | your number (supplier ship days) |
| 10 | Supplier reliability | check | your number (supplier score, sample) |
| 11 | Return risk | 6 | engine estimate, then measured once orders exist |
| 12 | Compliance | check | your number (brand, category and keyword checks) |

The **Verified** column counts the points that rest on your own numbers or TikTok's
published fees. Everything else is an estimate, and the dossier says so. No sales
figure, conversion rate or supplier cost is ever invented. A missing number shows as
unknown.

**Verdicts, best first:** TEST (clears every gate and the score bar), WATCH (close; keep
collecting data), FIX FIRST (no landed cost, a margin under the 45% floor, or shipping
over 10 days), SKIP (compliance, a saturated market or return risk), NO DATA. A product
can sell well and still be marked **popular, not profitable** when its margin can't
carry ads.

## 2. Competitor ads: learn the pattern, never copy the ad

Watch competitor ads yourself, in the TikTok app or Creative Center, and write down
what you see. The engine never opens those links.

```powershell
python -m tt_engine.cli teardown P-XXXX --competitor "@someshop" --format comparison `
  --hook "Stop buying cheap straps" --hook-type contrarian `
  --problem "strap slips off mid-song" --visual "side-by-side drop test" `
  --objection "will it fit my guitar?" --weakness "never shows the clasp" `
  --running-days 21 --evidence "running 3 weeks, 40k likes"
python -m tt_engine.cli import-teardowns teardowns.csv --product P-XXXX --dry-run
python -m tt_engine.cli intel P-XXXX
python -m tt_engine.cli intel P-XXXX --check "Your hook line here"
```

`intel` summarizes the formats that keep running, the hooks that repeat, the problems
and objections, what competitors do badly, and the gaps you can own. `--check` warns
when a line is 80% or more similar to a competitor's, and the concept generator runs
the same check on every hook it writes.

## 3. Concepts: 10–20 labeled briefs per product

Give the engine the facts first. Anything you leave out stays a `[bracket]` for you to
fill in, never a made-up claim.

```powershell
python -m tt_engine.cli concepts P-XXXX --name "guitar strap" `
  --problem "my strap keeps slipping off" --benefit "locks on in one click" `
  --benefit "soft cowhide, no shoulder burn" --audience "gigging guitarists" `
  --ships-in-days 5
python -m tt_engine.cli concepts P-XXXX --n 15 --save
```

Each concept has a hook (three test versions), the problem, the demo, the benefits, an
honest reason to buy now (only one that is actually true, like a real offer or fast
shipping), a CTA, and notes. The nine styles are UGC demo, problem/solution, demo,
storytelling, educational, before/after, unboxing, comparison and trend.

Rules the generator keeps:

- **Before/after** only when you pass `--before-after` (a real change you'll film), and
  never for beauty or wellness products.
- **AI presenters** may present the product. They never claim to be customers and never
  give testimonials.
- The **demo is real footage** of the real product. AI never fakes a result, a size or
  a feature.
- Every brief is marked for TikTok's **AI-generated content label**.

`--save` stores each hook version as a brief with an id like `P-XXXX-C03-H2`. Saving is
free, and briefs already in production are never overwritten.

## 4. Film, label, upload (your part)

```powershell
python -m tt_engine.cli concepts P-XXXX --saved     # what's briefed, and what's filmed
```

1. Film the real demo for each concept.
2. **Put the brief id in the video's title or name** (for example
   `P-XXXX-C03-H2 strap test`). That is how results find their way back to the concept.
3. Turn on "This ad contains AI-generated content" (or TikTok's AI label) for anything
   AI touched.
4. In Ads Manager, run one Product GMV Max campaign per product. Set the target ROI no
   lower than the product's break-even ROAS (`pnl P-XXXX` prints both numbers). For a
   brand-new shop, TikTok's guidance is to run 5–7 days on a fixed daily budget before
   switching to a target ROI. Changing the target ROI by hand cancels that day's ROI
   protection.

## 5. Bring the results back

In Ads Manager, export the GMV Max creative report (one row per video per day) as CSV.

```powershell
python -m tt_engine.cli import-ads gmv_max_creative.csv --product P-XXXX --dry-run
python -m tt_engine.cli import-ads gmv_max_creative.csv --product P-XXXX
```

`--dry-run` shows which columns it matched and writes nothing. Re-importing the same
report overwrites those days instead of double-counting them. Use `--map "Column=field"`
for a header it guessed wrong. No report? Log a day by hand:

```powershell
python -m tt_engine.cli log-test P-XXXX --spend 20 --revenue 70 --orders 2 --clicks 60 --impressions 4000
```

## 6. Decide: stop, fix, keep testing or scale

```powershell
python -m tt_engine.cli performance        # every product, the KPIs and the best videos
python -m tt_engine.cli videos P-XXXX      # every video for one product
python -m tt_engine.cli validate P-XXXX    # the call, with the math
```

The dashboard's **Money → Performance** page shows the same numbers: products tested,
active campaigns, spend, revenue, contribution profit, ROAS, cost per order, CTR,
conversion rate, refund rate and the best videos.

| Call | When |
|---|---|
| **STOP** | Less than a 5% chance of beating the break-even cost per order, after spending at least one break-even cost per order. Or 48 hours below break-even with $50+ spent and the overall ROAS below break-even. Or refunds over 10%, or every order losing money before ads. |
| **FIX** | CTR under 1% over 2,000+ impressions (fix the hook). Conversion under 1% over 100+ clicks (fix the offer or listing). Refunds over 5%. ROAS within 15% of break-even. Or below break-even but not conclusive yet. |
| **KEEP TESTING** | Less than $50 spent, fewer than 10 orders, odds under 80%, or no clear winning video yet. |
| **SCALE (your call)** | An 80%+ chance of profit, 10+ orders, ROAS at least 15% above break-even, refunds at 3% or less (when known), a clear winning video, and nothing to fix. |

The odds account for sample size: two orders on $30 of spend don't count as proof. The
same rules run for every video, so you can cut one weak ad without killing the product.

**The engine never changes a budget or a campaign.** A SCALE call is a recommendation.
If you agree, raise the budget yourself, by no more than about 20% a day.

## 7. Learn, then brief again

```powershell
python -m tt_engine.cli learn             # across all products
python -m tt_engine.cli learn P-XXXX      # one product
python -m tt_engine.cli tag-video P-XXXX-V7301 --style demo --hook-type problem --presenter hands_only
```

`learn` ranks styles, hook types, angles and presenters by **profit per $100 of ad
spend**, never by views. Small samples are pulled toward your average so one lucky video
can't crown a style, and anything under $50 of spend is marked thin. Briefs saved from
`concepts` are tagged already. Tag anything else with `tag-video`. The next `concepts`
run uses what you've learned: winning videos get variations and the extra slots, and
losing styles go last.

## Money settings

```powershell
python -m tt_engine.cli fees --notes                    # every fee, where it comes from
python -m tt_engine.cli fees --set referral_rate=8      # if your settlement shows 8%
python -m tt_engine.cli fees --set affiliate_share=30   # once creators drive 30% of orders
python -m tt_engine.cli pnl P-XXXX --set-price 24.99    # your listing price
python -m tt_engine.cli pnl P-XXXX --roas 2             # profit at a given ROAS
```

The referral fee defaults to the 6% TikTok publishes. Several seller blogs report 8%
since August 2026, which TikTok hasn't confirmed, so check your first settlement
statement (Seller Center → Finance) and set the real rate. The refund rate starts from
a category estimate and switches to your measured rate as orders come in.

## Rhythm

- **Daily (10 minutes):** export and `import-ads`, open Performance, and act on STOP and
  FIX calls in Ads Manager.
- **Twice a week:** log 3–5 competitor teardowns and read `intel`.
- **Weekly:** `dossier --top 10`, sample the next TEST product, brief it with
  `concepts --save`, and run `learn`.
