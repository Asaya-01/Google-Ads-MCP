# Creative tab: Phase 2

Branch `dashboard-creative`, on top of [Phase 1](phase1.md). It adds tags on every creative, the **Elemental** and **Audience** sub-tabs, a **Settings** panel, and the AI tagging job.

## Tags

Each creative has one value per dimension: hero product, category, creative format, video structure, body zone, hook, claim, offer, CTA, copy length, language, creator (`config.json` → `creative.tags.dimensions`), plus the video's length. Every tag keeps its source and confidence. Strongest first:

| Source | Shown as | What fills it |
|---|---|---|
| `manual` | Set by hand | "Edit tags" on a card or in the detail panel. Never overwritten; "Automatic" undoes it |
| `meta` | From Meta | CTA and copy length. Never guessed, not editable |
| `name_parse` | From the ad name | SKU, category (`sku_category`), creator, language, offer, and the words in `concept_tags` |
| `ai_vision` | AI · high / medium / low confidence | the tagging job |

A tag nothing could fill reads **Needs Asset Review** once the job has looked, **Not tagged yet** before that.

Manual tags are in Firestore `creative_tags`, settings in `creative_settings`; every change is logged in `creative_audit` (who, when, what). They need the same `roles/datastore.user` grant as Custom Reports.

On Overview, tags can be used in "By dimension" and through "+ Tag filter".

## The tagging job

`python -m app.creative.enrich`, Cloud Run job `asaya-d2c-creative-enrich`, 08:20 and 14:20 IST, own image (`creative_enrich/`). Up to 150 creatives or 50 minutes a run, biggest spend in the last 30 days first. A creative is done once, and again only if its media or copy changes. Catalogue ads are skipped (no fixed picture).

1. **Evidence.** The saved cover image and the copy. For a video, the file when Meta shares it with the dashboard's token or with a Page that token manages: frames at 0.2, 1.0, 1.9 and 2.8 s, one from the middle, the length, and a transcript made in the job by whisper.cpp (model `small`; free, nothing is sent out). The file is deleted straight away.
2. **Tagging.** One call to `creative.ai.tagging_model` with fixed allowed answers, only for the dimensions the name and Meta did not give. The model is not shown the ad's name or any performance number.

**Videos Meta doesn't share.** Partnership ads and posts from creators' own accounts usually come back without a file. They are tagged from cover and copy; hook, structure and language stay "Needs Asset Review" and length stays "Length not known". `--recheck` looks for those files again (after a Page is connected to the token, for example) and only pays for the ones it now finds.

**Spending.** Each call's tokens are priced from `creative.ai.prices` and added to `cache/creative/ai_spend.json` before the next call. No call starts if the month's total plus a reserve (`reserve_usd`) would pass the cap (₹2,500 by default, changed in Settings). At the cap the rest wait for the next month (IST) or a higher cap. If the saved settings can't be read, no AI call is made. The cap covers this job only, not Ask Claude.

Options: `--no-ai` (evidence only), `--recheck`, `--limit N`.

## Elemental

`app/creative/elemental.py`, on the same view as Overview, one account at a time, Video and Image apart. Only judged creatives count.

- **vs line** = actual ÷ expected, where expected applies each stage's line (Top Funnel: each campaign's) to the spend, impressions or plays the tag had there. ROAS uses the stage benchmark; other metrics use that group's own average over the creatives shown. For costs it is turned round, so above 1.00× is always better.
- **Score** = vs line as 0–100 of the best tag in the card, for tags with at least 3 judged creatives. **Winner** at 1.00× or above, else **Underperforming**.
- **Best combinations**: 2 and 3 tags together, at least 3 judged creatives, at or above their line. A triple made of exactly the same creatives as one of its pairs is left out.
- **Retention**: share of video starts reaching 25 / 50 / 75 / 95 / 100%, by structure and for the six biggest videos; hold rate and ThruPlay rate by structure and length.
- Top Funnel never shows ROAS, CPA or conversion rate. Cost per ATC / LPV / ThruPlay counts only campaigns run for that goal.

## Audience

`app/creative/audience.py`, from `pages/creative_audience.json`. Age, gender, placement and device, per account, stage or single creative. Meta's breakdowns are kept for the last 30 days; the tab says when picked days fall outside, and shows a change only when every comparison day is there. Score = segment ÷ best segment × 100 (turned round for costs); a segment needs 10 results to be scored (`audience_min_results`).

## Settings

ROAS benchmarks, gates, the AI cap, and the ad-name words that set tags. They apply to the Creative tab for everyone; the Marketing tab keeps its own.

## Web routes

All need the flag and a signed-in allowlisted user: `POST /api/creative/elemental`, `POST /api/creative/audience`, `GET|POST /api/creative/tags`, `GET /api/creative/transcript`, `GET|POST /api/creative/settings`.

## Deploy

```bash
git checkout dashboard-creative && git pull origin dashboard-creative && ./dashboard/deploy_creative.sh
```

The first run also builds the whisper base image (about 10 minutes, once). Then run `asaya-d2c-creative` (it re-reads the 30 days of breakdowns with landing page views and ThruPlays) and `asaya-d2c-creative-enrich`.
