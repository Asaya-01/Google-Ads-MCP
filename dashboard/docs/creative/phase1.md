# Creative tab: Phase 1

Branch `dashboard-creative`. Not merged into the live dashboard. The tab sits behind the flag `features.creative`, which is off by default; the preview service turns it on for itself only (`FEATURES_ON=creative`).

## What it adds

A **Creative** entry after *Marketing*, with sub-tabs (`#creative?sub=…`):

| Sub-tab | Phase | What it shows |
|---|---|---|
| Overview | 1 | Format table, each creative's quadrant in a grid / table / scatter, group summary (lines, concentration, Bleeding ₹), dimension pivot, Custom Reports |
| Elemental, Audience | 2 | see [phase2.md](phase2.md) |
| Competitor | 3 | built, see [phase3.md](phase3.md) |
| Launch Decay | 4 | built, see [phase3.md](phase3.md) |

Overview uses the shared date bar, comparison and BAU / Sale switch. On first opening it picks the kind of day the window ends on (like-for-like); "All days" still works and shows a "Mixes sale and BAU days" warning.

- **Account selector:** Asaya Sales / Asaya Top Funnel. The two accounts are never blended into one quadrant. Creative has its own selector instead of the Marketing tab's Performance / Awareness switch, because Top Funnel campaigns are prospecting campaigns judged on their own goal, not "awareness".
- **Stage selector:** Sales: TOF / MOF / BOF / Catalog, using `taxonomy.meta_stage` (the Marketing tab's order: the Catalog rule first, then `MOF_` / `BOF_` at the start of the ad name, then the campaign name). Top Funnel: each campaign.
- **Group by:** Creative (default) or Ad.
- **Filters:** chips (`Spend > 1` by default), "+ Add filter" on spend, impressions, purchases, ROAS, CTR, hook rate, name or campaign (contains / doesn't contain).
- **Grid cards:** thumbnail, format, quadrant (with the reason on hover), fatigue flame, "Active in X/Y ads", age, stages, metrics with %Δ, spend sparkline. Click a card for the detail panel: every metric, copy and copy variants, the other stages and accounts it runs in, and its ads with a link to Ads Manager.
- **Play:** the play button on a video card (and in its detail panel) plays the ad. `/api/creative/play/<ad id>` asks Meta at that moment: the video file when the token may read it, else Meta's own ad preview (Facebook feed, Instagram feed or Story). Nothing is stored; the signed links are kept in memory for 15 minutes.
- **Table:** thumbnail, trend line, heatmap per column, sortable headers. Sorting by a rate hides not-judged creatives unless "Show not-judged" is ticked.
- **Scatter:** one per account + stage (Top Funnel: per campaign), spend × ROAS (or cost per result), with the target line and the spend split drawn in.
- **Format table:** columns can be switched off and dragged into a new order (kept per browser). Top Funnel shows cost per ATC / LPV / ThruPlay instead of ROAS, each only from its own goal's campaigns.
- **Custom Reports:** a left panel to save the current view (account, stage, grouping, view, filters, sort), rename, star (per person), delete and copy a share link (`#creative?report=<id>`). The dates stay the ones in the bar.

## How it runs

- **Job:** `python -m app.creative.job` (Cloud Run job `asaya-d2c-creative`, 07:34 and 13:34 IST). Each run, each step on its own (one failing step never stops the rest):
  1. ad × day insights for the last 7 days plus up to 21 missing days of the 90-day history → `cache/creative/meta/<day>.json` (raw responses gzipped under `raw/creative/<run date>/`);
  2. ad objects with their creative (video id, image hash, asset feed, product set, copy) for new and recently active ads → `cache/creative/objects.json`;
  3. thumbnails (480 px), up to 600 new ones a run, biggest spend first → `cache/creative/thumbs/<creative id>.jpg`;
  4. unique reach per ad over 7 / 14 / 30 days → `cache/creative/reach.json`;
  5. age, gender, placement and device breakdowns for the last 30 days → `cache/creative/breakdowns_v2/` (the Audience sub-tab);
  6. `pages/creative.json` and `status/creative.json`.
- **Meta reads:** read-only, allowlisted accounts only, through the same retry / day-by-day / background-report path as the D2C pull (`app/meta.py`). No attribution window is sent, so numbers use each ad set's own setting (shown in the header, e.g. "7-day click, 1-day view, 1-day engaged view").
- **Web service:** `/api/creative/view` sums the picked days and places the quadrants (`app/creative/engine.py`) on each request; `/api/creative/thumb/<id>` serves thumbnails; `/api/creative/reports` stores Custom Reports. `/api/creative/play/<ad id>` finds an ad's video. All need the flag on and a signed-in allowlisted user.
- **No AI in Phase 1.** Every number comes from the computed tables.

## What it never touches

- The live service `asaya-d2c-dashboard` (the script deploys a separate `asaya-d2c-dashboard-creative`).
- The refresh, live, retention and plus jobs.
- `cache/meta/`, and every page the D-1, Marketing or Today tabs read. It writes only under `cache/creative/`, `raw/creative/`, `pages/creative.json` and `status/creative.json` (a test checks the code for other paths).
- BigQuery (nothing in Phase 1; competitor snapshots later went to append-only bucket files instead, see phase3.md).
- Google Ads, and any write to Meta.

## Setup (once)

1. Firestore access for Custom Reports. The service account already reads the sign-in allowlist from Firestore; saving reports needs write access too:

```bash
gcloud projects add-iam-policy-binding asaya-data-room-487110 --member serviceAccount:d2c-dashboard@asaya-data-room-487110.iam.gserviceaccount.com --role roles/datastore.user
```

   Collections used: `creative_reports` and `creative_audit` (who created, renamed, starred, changed or deleted which report, and when).

2. Deploy from the branch:

```bash
git checkout dashboard-creative && git pull origin dashboard-creative && ./dashboard/deploy_creative.sh
```

3. Add the preview URL to the OAuth client. The script prints the origin and the redirect URI.

4. Run the job a few times to fill the history (about three weeks per run; 90 days takes four runs):

```bash
gcloud run jobs execute asaya-d2c-creative --region asia-south1 --wait
```

5. Switch back to the live branch before the next live deploy:

```bash
git checkout claude/vigilant-edison-bfbypb
```

**Turning it off:** delete the preview service, or remove `FEATURES_ON=creative` from it. The live dashboard never shows the tab unless `config/flags.json` in the bucket sets `"creative": true` and the live service runs this branch.

## Rules (config.json → creative)

- **Sales:** ROAS against the fixed stage benchmark (TOF 1.0, MOF 2.7, BOF 3.5, Catalog 2.7). Eligible = spend ≥ 2 × the stage's CPA for the window, or ≥ 3 purchases.
- **Top Funnel:** each campaign against its own cost per result for the window (ATC campaigns: cost per ATC; LPV: cost per LPV; VideoViews: cost per ThruPlay), plus an optional ceiling per campaign (`tf_ceilings`). Eligible = ≥ 20 results, or spend ≥ 20 × the campaign's cost per result. Never ROAS.
- **Not judged:** Learning (first ad launched < 72 h before the window ends) and Not enough data.
- **Split:** median spend of the eligible, non-learning creatives in the group.
- **Quadrants:** Winner (high spend, on target), Scale (low, on target), Bleeding (high, off target: *Refresh* when ROAS ≥ 0.8 × benchmark / cost per result ≤ 1.25 × the line, or fatigued; else *Cut*), Retire (low, off target).
- **Hard rule:** spend ≥ 3 × the group's CPA (cost per result) with none → Retire.
- **Fatigue:** frequency (7-day, the creative's biggest-spend ad) ≥ 2.5 and hook rate or CTR down ≥ 20%, or CPA / cost per result up ≥ 25%, against the comparison.
- **Metrics:** sums divided by sums at the level shown. Hook rate = 3-second plays (`actions: video_view`) ÷ impressions, never `video_play_actions`. Hold = ThruPlays ÷ 3-second plays. CTR = link clicks ÷ impressions. Conversion rate = purchases ÷ link clicks.
- **Reach and Amazon campaigns** are left out, with the rest of the dashboard's regex.

## Data model

- **Creative identity**, in order:
  1. the creative's video id or image hash (also inside `object_story_spec`);
  2. the sorted asset list of a dynamic / Advantage+ creative with several assets;
  3. a catalog ad's product set;
  4. the ad name without its placement prefix and stage token.
  - Partnership ads that Meta hides from the API (`PRIVACY_CHECK_FAIL`) fall to step 4.
- **Name parse** (`app/creative/names.py`): placement prefix, stage token, SKUs (`+` joins), creator, angle / concept (mapped through `creative.names.concepts`), format and count, UGC, Collab, language, geo (from the campaign name), offer (`B2@699`, `Buy3@999` → Bundle/Tiered Savings with units and price), launch date (trailing DDMMYY).
- **Page** (`pages/creative.json`):
  - ads with their tags;
  - creatives;
  - groups ("units": account + stage, or a Top Funnel campaign);
  - ad × day rows in columns;
  - 7 / 14 / 30-day reach;
  - per-day Meta spend per account, for the Data health tie-out.
  - The browser gets everything except the day rows and reach; the service sums those.

## Data health

A "Creative data" section on Data health shows:
- the job's last run and any failed step;
- days cached of the 90;
- how each creative was identified;
- Creative's Meta spend (judged + Reach / Amazon) against the Meta spend the other tabs use, day by day for the last 30 days.

## Decisions taken in Phase 0

- **Stage order:** the existing `taxonomy.meta_stage` order (Catalog first), so a Catalog ad is never counted as TOF here and Catalog on the Marketing tab.
- **Top Funnel goals:** the campaign token `VIDEOVIEWS` counts as the video-views goal (Top Funnel names use it; the D2C taxonomy only knew `VV` / `THRUPLAY`).
- **Competitors (Phase 3):** no Playwright scraping of facebook.com (Meta's terms). The job will try the Ad Library API (`ads_archive`) first. Outside the EU it gives commercial ads only through Meta's own connector, so the fallback is a connector-based sync of the newest ads per brand, with a link to the Ad Library instead of hosted media.
- **AI cost cap** (Phase 2): ₹2,500 a month, converted at `creative.ai.usd_inr`.

## Testing

`pytest tests/creative` covers:
- the seven naming examples;
- creative identity, including the shapes seen in Phase 0, as scrubbed fixtures in `tests/fixtures/creative/`;
- the metric formulas;
- the quadrants: gates, hard rule, learning, per-campaign Top Funnel lines, Refresh vs Cut, fatigue;
- the Top Funnel goal columns;
- the job's day plan;
- Custom Reports with their audit trail;
- the routes behind the flag;
- the check that the job never writes the D2C Meta cache.

The offline preview can carry the tab:

```bash
STORE_DIR=/tmp/store python -m app.creative.job --rebuild   # after copying cache/creative/ there
python -m app.preview --inputs DIR --d1 YYYY-MM-DD --out preview.html --creative /tmp/store/pages/creative.json
```

## One creative over its stages (`app/creative/families.py`)

Meta gives a video a new id each time it is uploaded, so the TOF, MOF and BOF copies of one video used to be three creatives. Creative ids are now joined when their ads have the same name apart from the placement prefix and stage token ("- Copy" ignored), end in a launch date, and are the same format. Catalogue ads and names without a date are never joined by name. The names decide it: a different date or a typo keeps two apart. Stage totals and the Formats sums don't change, only how many creatives they are counted as.

| Stage picked | What is shown |
|---|---|
| All stages | one row per creative: sums over its stages, rates as sum ÷ sum. It keeps each stage's own label ("TOF · Winner"), because each stage has its own target; it has no overall label. Opening it lists every stage |
| TOF / MOF / BOF / Catalog | only that stage's spend, results and label |

A label filter or count under All stages includes a creative that has the label in any stage. Scatter stays one chart per stage. In Top Funnel, a creative that ran for different goals shows no overall cost per result. The two accounts are never added together.

The main id is the one with the most spend; the others are in `creatives[id].members`. Tags saved under any of them still count, and the tagging job doesn't pay for a second copy.
