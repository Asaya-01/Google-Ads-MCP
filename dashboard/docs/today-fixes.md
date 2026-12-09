# Today tab fixes (flag `today_fixes_v2`)

Additive only. With the flag off, the Today tab and the live job behave exactly
as before: the job makes no extra calls and the page carries no new keys. With
it on, the live page gains a `v2` block, the browser reads it, and every
existing key and number stays the same (`tests/test_today_v2.py` builds the
page both ways and compares).

## Switching it on and off

Defaults live in `config.json` → `features` (both off). The bucket file
`config/flags.json` overrides them within a minute, without a deploy:

```bash
echo '{"today_fixes_v2": true}' | gcloud storage cp - gs://asaya-data-room-487110-d2c-dashboard/config/flags.json
```

Write `false` (or delete the file) to switch it off.

## Admin (GoKwik upload only)

Uploading the GoKwik CSV changes what everyone sees on the day's checkout
panel, so it needs the admin role. The role is a field on the person's
access-list document in Firestore, never an email in this repository:

Grant it from Cloud Shell (the email lower-case, `@` written as `%40`):

```bash
curl -s -X PATCH -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" "https://firestore.googleapis.com/v1/projects/asaya-data-room-487110/databases/(default)/documents/dashboard_allowlist/name%40company.com?updateMask.fieldPaths=role" -d '{"fields":{"role":{"stringValue":"admin"}}}'
```

Remove it with the same command and `{"fields":{}}` as the body (the role field is cleared).
`python -m app.features admin …` does the same where the dashboard's Python
packages are installed (Cloud Shell does not have the Firestore library).

## What each fix shows

| Fix | What changes | Metric (registry id) |
|---|---|---|
| A1 | The hour table lists 00:00–23:00 IST. Its header stays in view while scrolling. (The data was already bucketed correctly: see `docs/atc-drilldown-audit.md` F1.) | – |
| A2 | Δ has its own column after each Today \| Comparison pair. Counts are shown as Δ %, rates as Δ pp. Colours follow the registry's direction. | – |
| A3 | Sessions with ATC (today, comparison) and ATC rate (today, comparison, Δ pp) in the hour table. | `atc`, `atc_rate` |
| A4 | The hour under way reads "partial · N min", in grey and never coloured. It is set against the comparison hour's same minutes: yesterday's own minutes (read from Shopify), or a pro-rata share of the hour for the typical day or a picked date. | – |
| A5 | A switch for the sales headline: **Total sales** (default, unchanged) \| **Order value placed**. It changes the headline card, the running-total chart and the table's sales column. The choice is kept in the URL (`#live?sales=placed`). | `order_value_placed` = Shopify Total sales without sales reversals: the order totals of orders created in the hour, before any return, cancellation or edit processed later. Checked against the orders API to the paisa. |
| A6 | The GoKwik card shows when the last load landed, turning amber after 60 minutes and red after 180 (`today_v2.gokwik`). When the automated load has no rows for today, an admin's CSV upload is shown instead, labelled "From CSV upload, HH:MM". It never mixes with the automated load. Two uploads on one day show the increase between them ("since last snapshot"). Uploads are stored in `private/atc/gokwik_csv/`, deduplicated by SHA-256. | `gk_conv_tagged`, `gk_method_to_order`, `gk_payment_to_method` |
| A7 | A Perf ATC rate tile. "Diagnose →" links appear once `atc_drilldown` is on. | `perf_atc_rate` = Perf sessions with an add-to-cart ÷ Perf Sessions (same sessions as Perf Sessions; saved on each run for same-time comparisons) |

## Hour by hour, today only (the team's sheet columns)

The table opens on **Today only**: one row per hour so far, in the sheet's
columns. **Against …** switches to the comparison table above.

| Column | Hour rows | So far row |
|---|---|---|
| Overall Sessions, ATC, Orders, Revenue, AOV, Sessions to ATC %, CVR % (on sessions) | Shopify, by hour | sums / rates of the hours |
| Perf. Sessions, CVR % (on perf) | Shopify sessions by hour × UTM source × campaign, with the Perf Sessions rule | sums / rates |
| IC, ATC to IC %, IC to orders % | – (GoKwik gives one total per day) | GoKwik checkouts started: the automated load when it has today, else the newest upload |
| Spends, RoAS, CPS | Meta and Google sales campaigns from their hourly reports, plus the estimated Reddit and CRM (by the clock) and affiliate (by each hour's sales) spend. The latest hour fills in late. | the Performance spend card, so RoAS is the Blended ROAS card |

Revenue follows the sales headline switch (Total sales or Order value placed).
The rate columns are coloured against the day's middle hour so far.

## Integrity check (before and after a deploy)

```bash
./dashboard/tools/integrity_snapshot.sh before
./dashboard/deploy.sh
# after one refresh and one live run:
./dashboard/tools/integrity_snapshot.sh after
./dashboard/tools/integrity_snapshot.sh compare
```

`compare` prints every difference in Overview, Funnel and Marketing (range
engine) and Today (24 Nov 10:00–12:59, 23 Nov, 1–4 Nov). "PASS" means none.
Snapshots go to `~/integrity`, never into the repository.

## Google Ads not running

When Google has reported nothing for today, the live job asks Google whether the account's enabled campaigns are serving. This is a read-only check (`google_ads.serving`: campaign serving status and the account budgets).

- **Some campaign is serving:** an empty report means Google hasn't reported yet (campaigns just restarted, or Google is late). Google counts as ₹0 so far, flagged "est." with the reason, so Performance spend and Blended ROAS still show. Real spend replaces it on the first run after Google reports.
- **Status can't be read:** Google spend stays "not available", as before.
- **None is serving:** today is a true ₹0. Performance spend and Blended ROAS still add up, and a red warning above the cards gives the cause: the account budget ended (or is used up) and how many campaigns are suspended. The warning also goes into the page notes, and an email alert is sent once a day through the dashboard's usual alert route.
