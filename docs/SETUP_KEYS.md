# Keys, subscriptions and approvals

You don't need any key to run the engine. With none set, it still does CSV imports,
scoring, the dossier, competitor teardowns, the concept lab, results import, every
profit calculation, and the stop/fix/scale calls. The concept lab and the dossier never
call an AI model, so they cost nothing to run.

**Keeping keys safe**

- Put keys only in a file named `.env` next to the repo (copy `.env.example` to start).
  Git ignores `.env`. Run `git status` before every commit and make sure it isn't
  listed.
- Never paste a key into a chat, an issue, a screenshot or a commit message. If one
  leaks, revoke it on the vendor's site and make a new one.
- The engine never prints key values. The dashboard and `audit` only say whether a key
  is set.

## What each setting does today

| Setting | What it unlocks | Cost | Status |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | An AI pass for the psychology, hooks and scripts in `packet`, `find`, `weekly`, `psych`, `analyze` and the creative-pack commands. Without it they use built-in offline logic. | Pay per use (Anthropic Console) | Optional |
| `TT_GENERATION_UNIT_COST`, `TT_MAX_BATCH_SPEND` | Your real cost per generated clip, and a dollar ceiling per batch. The confirm prompt shows dollars, and a batch over the ceiling is refused even with `--confirm`. | Free | **Set these before any paid generation** |
| `HIGGSFIELD_API_KEY`, `HF_KEY`, `HIGGSFIELD_SOUL_ID` | The scripted generation path through the `higgsfield-client` SDK. **The SDK call isn't wired yet**, so `creative` plans the batch and stops. Generate in Higgsfield's own app, or through the Higgsfield MCP in a Claude session (browser sign-in, no key). | Higgsfield plan or credits | Not wired |
| `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_ACCESS_TOKEN` | TikTok's official Content Posting API. **The upload call isn't wired**, and posting always needs `--confirm` per post. Today: upload in the TikTok app, then `publish <id> --mark-posted`. | Free, but needs an approved TikTok developer app and your own sign-in | Not wired |
| `KALODATA_API_KEY`, `ECHOTIK_API_KEY` | Nothing yet. Both vendors sell API access on paid plans, and their endpoints come with the contract. The adapters refuse with instructions instead of guessing a URL. Use `import-csv`. | Kalodata Enterprise (custom pricing); EchoTik API calls come with its paid plans | Not wired |
| `PIPIADS_API_KEY`, `GOOGLE_TRENDS_API_KEY`, `CJ_DROPSHIPPING_API_KEY`, `ZENDROP_API_KEY`, `DASHBOARDLY_API_KEY` | Read into the config, but no command uses them. Leave them empty. | — | Unused |
| `TT_DB_PATH`, `TT_PRIMARY_FEED`, `TT_SCORE_THRESHOLD` | Where the database lives, which feed `daily` reads (only `mock` works; use `import-csv` for real data), and the TEST score bar (default 80). | Free | Config |

## Subscriptions worth paying for, in order

1. **One research tool** with CSV export (Kalodata, FastMoss or EchoTik). Entry plans
   run roughly $10–60 a month, depending on the tool and billing. Their sales numbers
   are estimates, and the engine labels them that way. Try the cheapest tier first and
   check how many days of history it exports.
2. **A video tool with commercial rights on your plan.** Free tiers are usually
   non-commercial or watermarked. TikTok's own Symphony Creative Studio is free inside
   Ads Manager. See `TOOLS_RESEARCH.md` for prices and terms.
3. **Nothing else until a product has orders and contribution profit.** API access,
   connectors and dashboards can wait.

## Accounts and approvals only you can do

The engine can't do any of these, and won't try:

- **TikTok Shop seller account** (Seller Center): business verification, bank account,
  and category approval for anything restricted.
- **TikTok Ads Manager** linked to the shop, with a payment method. You create every
  GMV Max campaign, set its budget and target ROI, and make every change.
- **Supplier accounts and sample orders.** You place and pay for them.
- **Creator outreach** through TikTok's Affiliate Center, which you send.
- **TikTok for Developers app review**, only if you later wire the Content Posting API.
- **TikTok Shop Partner Center app**, only if you later want settlement data by API.
  The Finance API is reported to leave out ad top-ups, so check your statements in
  Seller Center either way.

## Allowing the official pages in a cloud session

When this engine runs in a Claude Code cloud session, TikTok's own help pages
(`ads.tiktok.com`, `seller-us.tiktok.com`) may be blocked by the session's network
policy. That only matters for checking facts against the official page. Allowing those
two hosts in the environment's network settings lets the agent read them. The engine
itself never needs them.
