---
description: Pull the followed brands' newest live Meta ads and make a sync file for the Creative tab's Competitor sub-tab
---

Read `creative.competitors` (page ids) and `creative.competitor_themes` (terms) in `dashboard/config.json`.

Call the Meta Ads connector's `ads_library_search` (read-only; load it with ToolSearch if needed), always with ONE page in `page_ids` and `countries: ["IN"]`:

1. For each page: `ad_active_status: "ACTIVE"`, `limit: 50`, no search terms.
2. For each page: `ad_active_status: "INACTIVE"`, `limit: 50`, no search terms.
3. For each page and each theme: `search_terms` = the theme's `term` exactly, `ad_active_status: "ACTIVE"`, `limit: 2`.

Send about 12 calls at a time. Retry a failed call once. If Meta reports a rate limit, stop there; a partial sync is fine. Do not raise the limits: the connector is not for bulk extraction. Never copy ads into a file by hand: the script below reads the raw answers from this session. A sub-agent may make the calls; its transcript is read too.

Then, with an output folder outside the repository (the scratchpad):

```bash
cd dashboard && python3 tools/competitors_from_session.py <folder>/competitors-<today>.json
```

Check that it lists every brand, then send the file to the user and tell them to upload it with "Upload a sync" on Creative › Competitor. Never commit the file: this repository is public.
