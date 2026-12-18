# Fees, ads, data and AI tools: what we found (December 2026)

**How this was checked.** Web searches on 2026-12-18. The build environment couldn't
open TikTok's own pages (`ads.tiktok.com`, `seller-us.tiktok.com`), so facts from them
come from search results that quote them. Every source below is labeled:

- **Official:** the platform's or vendor's own page.
- **Third-party:** blogs, reviews and connector docs. These often disagree; where they
  do, this doc says so.

Prices and policies change often. Check the official page before you spend against any
number here.

## TikTok Shop fees (US)

| Item | Finding | Source | What the engine uses |
|---|---|---|---|
| Referral fee | 6% for most categories, 5% for a few. TikTok's category table still showed 6% in October 2026. | Official | `referral_rate` 6% (labeled "TikTok published") |
| Reported 8% | Several seller blogs say most non-food categories went to 8% on Aug 4, 2026. No TikTok notice found. | Third-party, unconfirmed | Check your settlement; if it's 8%, run `fees --set referral_rate=8` |
| Refund admin fee | On a refund, TikTok returns the referral fee minus 20% of it, capped at $5 per SKU. In effect since May 15, 2025. | Official (quoted), third-party agrees | `refund_admin_share` 20%, `refund_admin_cap` $5 |
| Payment processing | Most sources say it's included in the referral fee. One lists a separate 2%. | Conflicting | `other_fee_rate` 2%, labeled an estimate: a buffer you can remove |
| Sales tax on fees | Charged on referral fees for sellers registered in WV or TX since Nov 1, 2025. | Official | Not modeled |
| New-seller discount | 3% referral for 30 days for some new sellers. | Third-party | Not modeled (conservative) |

Sources: [Referral Fees by Category](https://seller-us.tiktok.com/university/essay?knowledge_id=5988482086864682&lang=en) ·
[Referral Fee Updates 2024](https://seller-us.tiktok.com/university/essay?knowledge_id=5982454398175018&default_language=en) ·
[Sales tax on referral fees](https://seller-us.tiktok.com/university/essay?knowledge_id=1017269682849550&lang=en) ·
[Dropified fee guide](https://www.dropified.com/blog/tiktok-shop-fees/) ·
[Crosslist fee guide](https://crosslist.com/blog/tiktok-shop-fees) ·
[Be Bold Digital on the reported 8%](https://www.bebolddigital.com/news/tiktok-shop-8-percent-referral-fee)

## Creator commission

- The average US affiliate commission is about 13%: around 5% in electronics and up to
  30% in beauty. Open collaboration usually sits at 10–15%. *Third-party.*
- Shop Ads commission can be set from 1% to 80%. A target-collaboration rate for a
  creator overrides the open rate for that creator. *Official (help page last updated
  April 2025).*
- **Engine:** `affiliate_rate` 15% and `affiliate_share` 0% until creators drive orders.
  Set the share once they do.

Sources: [TikTok: affiliate commission rates for Shop Ads](https://ads.tiktok.com/help/article/about-setting-different-affiliate-commission-rates-for-tiktok-shop-ads) ·
[Hamster Garage commission benchmarks](https://www.hamstergarage.com/article/tiktok-shop-affiliate-commission-rates-fees-payouts)

## Ads: GMV Max

- **The only Shop ads campaign type.** Since July 2025, new TikTok Shop ads with the
  Sales objective run as GMV Max; older Shop ads show "Upgrade now". *Official help page
  plus consistent third-party.*
- **ROI protection.** TikTok issues ad credits when a day's ROI falls below 90% of the
  daily target and the campaign had more than 20 orders that day. Changing a Product GMV
  Max target ROI by hand cancels protection for that day, as do pausing or deleting the
  campaign. Max delivery and creative-boost spend are excluded. *Official.*
- **New shops.** TikTok recommends running 5–7 days on a set daily budget before
  switching to a target ROI. *Official.*
- **Affiliate videos.** GMV Max can use creators' posts once they authorize them (video
  source: Affiliate post). *Official.*
- **Per-video results.** Ads Manager has a Creative Hub for GMV Max. Through the API,
  the GMV Max report endpoint (`/gmv_max/report/get/`) reports by creative (`item_id`);
  the older integrated report can't. *Third-party connector docs; check TikTok's API
  reference.*
- **Heuristics you'll see that are not TikTok rules:** "$100–200 a day minimum", "you
  need 50+ creatives", "set your target 20% under the suggestion". *Third-party,
  unverified.*
- **Engine:** break-even ROAS is the floor for your target ROI (`pnl` prints it). The
  engine imports the creative report as CSV and never edits a campaign.

Sources: [About Product GMV Max](https://ads.tiktok.com/help/article/about-product-gmv-max) ·
[About ROI protection for GMV Max](https://ads.tiktok.com/help/article/about-roi-protection-for-gmv-max-campaigns) ·
[GMV Max blog (TikTok)](https://ads.tiktok.com/business/en/blog/gmv-max-automate-shop-roi) ·
[Supermetrics GMV Max reporting](https://docs.supermetrics.com/docs/tiktok-ads-smart-ads-and-gmv-max-campaign-reporting-august-10-2026) ·
[Fivetran thread on creative-level reporting](https://support.fivetran.com/hc/en-us/community/posts/35557978705687-Connector-Improvement-TikTok-Ads-Connector-Add-GMV-Max-Creative-Level-Reporting-Video-Level-Sales-Detail)

## Product research data

| Tool | API access | Plans (reported) | Notes |
|---|---|---|---|
| Kalodata | Enterprise plan or "Open Center"; custom pricing | Starter ~$59.9/mo, Professional ~$119.9/mo (one source) | About 365 days of history |
| FastMoss | API/MCP by contact; MCP per-call prices published | Basic $29 first month, then $49; Pro ~$89 | Basic: about 90 days of history |
| EchoTik | 10,000 API calls in Pro at $14.9/user/mo billed yearly; 30,000 in Enterprise | Basic ~$13.9/mo, or ~$9.90/mo yearly | Basic: last 30 days only |

- All three build estimates from public data. TikTok has no public API for market-wide
  Shop sales, so these numbers are always third-party estimates, and the engine labels
  them that way. *Third-party, much of it from the vendors' own blogs.*
- **TikTok Creative Center.** Top Products and Top Ads are free but desktop-only, and
  the full views need a login. There's no API; look at them yourself and log what you
  see with `teardown`. *Official help pages.*
- **Seller Center → Products → Product Opportunities** lists bestsellers and trending
  searches inside your own seller account. *Third-party guides.*
- **Google Trends API.** Alpha and by application only, announced July 2025. Reported
  still closed as of October 2026. *Official, plus third-party.*
- **Amazon PA-API 5.** Deprecated and replaced by the Creators API (OAuth 2.0, new
  credentials). The engine doesn't use it. *Official.*
- **TikTok Shop Partner API (Finance).** Statements and transactions endpoints exist
  (v202501). Ad top-ups are reported missing from it. It needs an approved partner app
  and isn't wired. *Third-party.*

Sources: [FastMoss on Kalodata alternatives](https://www.fastmoss.com/blog/kalodata-alternatives/) ·
[EchoTik on research tools](https://echotik.live/blog/best-tiktok-product-research-tools-2026/) ·
[ShortFormNation tool prices](https://www.shortformnation.com/blog/best-tiktok-shop-tools-for-brands-in-2026-the-definitive-guide) ·
[About Top Products](https://ads.tiktok.com/help/article/top-products) ·
[How to use Top Products](https://ads.tiktok.com/help/article/how-to-use-top-products) ·
[Google Trends API alpha](https://developers.google.com/search/apis/trends) ·
[PA-API 5 deprecation](https://affiliate-program.amazon.com/creatorsapi/docs/en-us/paapiv5-deprecation) ·
[Link My Books on missing ad top-ups](https://help.linkmybooks.com/en/articles/13169830-tiktok-shop-settlements-missing-in-link-my-books-top-up-ads-balance-using-gmv-payments)

## AI video tools

| Tool | Good for | Price (reported) | Commercial use |
|---|---|---|---|
| Veo 3.1 (Google) | Highest-rated quality | API $0.40/s with audio; Fast $0.10/s; Lite $0.05/s (720p) | Output is yours; generally available models are indemnified, preview models aren't. Check which one you're on. |
| Kling | Best value | From ~$8.80/mo | Paid plans only; free accounts are barred and watermarked. Read the terms (dated 2026-04-21). |
| Runway | Editing and camera control | $15 / $35 / $95 a month, credit-based | Check the plan terms |
| Adobe Firefly Video | Lowest licensing risk | Adobe plans | The one tool reviewers call commercially safe |
| Sora | — | — | Access disputed in 2026; don't build on it |
| TikTok Symphony Creative Studio | Ads made inside Ads Manager | Free to advertisers since May 2026 | Avatars use licensed actors; the AI label is required |

**AI presenters (UGC-style):** Arcads ~$110/mo (~10 videos), HeyGen Creator ~$29/mo
(the free tier is watermarked and non-commercial), Creatify ~$15/mo (sources conflict),
MakeUGC $29.50–59/mo (product-in-hand). Commercial rights come with paid plans only;
confirm the actor license covers paid social before you run ads.

**Voice:** ElevenLabs paid plans allow commercial use (terms dated 2026-02-12); free
output is non-commercial. Cloning a voice needs that person's explicit consent, and its
policy bans deceptive ads and false endorsements.

**Editing:** In CapCut, only assets marked "Commercial Use" may go in ads. Sounds from
its Commercial library are licensed for CapCut, TikTok and TikTok for Business only. Its
terms grant CapCut a broad license to content you upload.

Sources: [iTechGuides video generators](https://www.itechguides.com/ai-video-generators-for-creators/) ·
[DocumentaryTube API pricing](https://www.documentarytube.com/blog/which-ai-video-generation-api-to-use/) ·
[Kling payment policy](https://kling.ai/docs/payment-policy) ·
[Invideo: Kling vs Veo 3.1](https://invideo.io/blog/kling-3-vs-veo-3-1/) ·
[Stackmatix on Symphony](https://www.stackmatix.com/blog/tiktok-symphony-guide) ·
[iTechGuides AI UGC tools](https://www.itechguides.com/ai-ugc-video-generators-guide/) ·
[ElevenLabs terms](https://elevenlabs.io/terms-of-use) ·
[CapCut Materials License Agreement](https://www.capcut.com/clause/material-license-agreement)

## AI content rules

- AI-made ads are allowed if they're disclosed. In Ads Manager, switch on "This ad
  contains AI-generated content", or burn a clear disclaimer into the video.
  Undisclosed AI content can be rejected or restricted. An AI presenter counts as fully
  AI-generated. *Third-party, consistent; check TikTok's ad policy page.*
- On TikTok Shop, AI video is fine when it's labeled and shows the product as it really
  is: no AI-made results, sizes or features, and no copying a real person's face or
  voice. *Third-party.*
- **Engine:** every brief is marked for the AI label, AI presenters never pose as
  customers, the demo is real footage, and before/after is only allowed for a real
  change you film.

Sources: [Cinerads on TikTok's AI label](https://www.cinerads.com/blog/tiktok-ai-content-policy) ·
[Digital Applied on platform AI labels](https://www.digitalapplied.com/blog/ai-content-labeling-rules-advertisers-2026-reference) ·
[Pixelmatch on TikTok Shop AI labels](https://pixelmatch.art/blog/policy/tiktok-shop-ai-generated-content-label-requirements/)

## What this research changed in the engine

- Profit math covers the referral fee, a processing buffer, creator commission, refunds
  and the refund admin fee, with each number labeled published, yours, measured or
  estimate (`fees --notes`).
- Testing advice is built around GMV Max: target ROI no lower than break-even, and
  results imported per video from the creative report.
- Decisions account for sample size (`validate`), and the engine never edits a budget
  or campaign.
- The Kalodata and EchoTik adapters refuse instead of calling invented URLs, and CSV
  import is the working path.
