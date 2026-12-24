# Creative tab, phases 3 and 4: Competitor and Launch Decay

Not built yet: the Reports sub-tab (weekly audit and briefs).

## Launch Decay (`app/creative/decay.py`, `static/creative_more.js`)

`POST /api/creative/decay`. One line is a creative in one stage (Top Funnel: one campaign).

| Block | Rule |
|---|---|
| Launch | first day with spend there. Creatives made before the kept history starts are left out: their real start isn't in the data |
| Decay day | first day, from day 8, whose recent average (sum ÷ sum) is 20% worse than the creative's own first 7 days. The average is 3 days wide, up to 7 until enough results would be expected in it, so one quiet day isn't decay |
| Enough to follow | results in the first 7 days: 5 purchases, 20 add to carts, 50 landing page views or link clicks, 100 ThruPlays or 3-second views |
| Stage fell too | the whole stage dropped by as much between the same dates (end of a sale) |
| Share still holding | Kaplan-Meier, so creatives that are young or stopped count only for the days they ran |
| Launch weeks | of the launches that ever had enough data, the share that were Winner or Scale over the 7 days ending on day 7 / 14 / 21 / 30, by today's settings |
| Cut list | the picked dates' quadrants and fatigue, only creatives that spent in the last two days of the data |

Cut list actions: Retire, or Bleeding · Cut → **Pause**. Bleeding · Refresh, or on target but fatigued → **Refresh hook** when the hook rate is what is weak, else **Iterate visual**. Scale without fatigue → **Move budget here**. Advice only: nothing is written to Meta. Top Funnel is judged on cost per result, never ROAS.

## Competitor (`app/creative/competitors.py`)

**Where the ads come from.** Two sources give the same document:

1. `ads_archive` (Meta's API) with the dashboard's token, tried by the Creative job once a week, daily once it works. Outside the EU Meta may refuse or return nothing for ordinary ads. The answer is noted in `status/creative_competitors.json` and shown on the tab and in Data health. An empty answer is never read as "no live ads".
2. `/sync-competitors` in Claude Code (`.claude/commands/`): about 96 read-only connector calls, then `tools/competitors_from_session.py` collects the raw answers from the session transcript into one file. Upload it on the tab ("Upload a sync").

The dashboard itself never scrapes facebook.com and keeps no copies of competitors' pictures or videos.

**Playing their ads in the page (optional, off by default).** Meta gives no media for other brands' ads and forbids framing its pages (`X-Frame-Options: DENY`), so in-page playback needs a third party: `app/creative/ad_media.py` asks [ScrapeCreators](https://docs.scrapecreators.com/v1/facebook/adLibrary/ad) for one ad, by its public id, when someone presses Watch ad.

- **Not in use:** the team decided against this service (24 Dec 2026). Without its key the tab doesn't mention it: there is no Format filter, Watch ad opens Meta's page, and each brand has links to its live videos and images in Meta's own Ad Library, which has no carousel filter.
- **Turn on:** put the account's key in Secret Manager as `scrapecreators-api-key`. **Turn off:** disable that secret's versions. No redeploy either way. Without it, Watch ad opens the ad's Meta page in a small window (a new tab on phones).
- **Formats:** Video / Image / Carousel / Catalogue in the Format filter come from the same service. **Find the format of … ads** reads each shown brand's live ads, newest first, one credit a page and at most 4 pages a brand; it also brings the cards' pictures. An ad with several versions counts as Video if any version is one. Formats are kept for good; watching an ad learns its format too.
- **Cost:** prepaid credits, one per ad watched or list page read. Links are kept (`creative/competitors/media/<page id>.json`) until Meta's signature on them nears its end, so replays are free. Nothing is looked up in the background.
- **Terms:** the service collects public Ad Library pages, which Meta's terms restrict, and its own terms leave that responsibility with the customer. Using it is the team's decision.

**Storage.** Each sync is kept under `creative/competitors/raw/` and never overwritten; `creative/competitors/ledger.json` is folded from them. This replaces the BigQuery table in the brief. Files hold competitors' data: never commit one.

**What the connector gives:** the live count, the newest 50 live ads (headline, launch time, link), listed inactive ads, and per theme how many live ads Meta's search finds. **Not given (by Meta):** picture, format, video length, body copy, button, landing page, partnership label, spend, impressions.

| Figure | Rule |
|---|---|
| New ads a day | newest-list size ÷ the days it spans, averaged over the last 14 days' syncs |
| Typical ad life | live ads ÷ new ads a day; true only if the live count is steady |
| Stopped | listed as inactive, or missing from a newer list that reaches back past its launch. Otherwise "Not seen since" |
| Survival 14 / 30 days | only ads whose fate at that age is known; shown from 10 ads up |
| Gap / Thin | no live Asaya ad for the theme / Asaya's share under half the brands' average |
| Pulse | launch pace 30%, 30-day survival 25%, format mix 15%, offers and claims covered 30%, each against the followed brands' median (= 50). Parts without data are dropped and the rest re-weighted; the tab lists them |

Brands and themes are in `config.json` → `creative.competitors` and `creative.competitor_themes`. A new theme has numbers from the next sync.

Inspiration Boards are shared, in the same store as saved reports (`creative_boards`), with an audit record of each change.
