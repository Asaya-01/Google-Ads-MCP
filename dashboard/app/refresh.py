"""Daily refresh job (Cloud Run job, triggered by Cloud Scheduler).

Schedule: every 30 minutes from 07:00 IST. Each run:
  1. checks that D-1 is present in every source (BigQuery is expected by 06:30)
  2. pulls BigQuery, Shopify sessions and MRP, and the Meta Marketing API
  3. rebuilds every enabled page and writes the snapshots
  4. marks the day complete once every required source has D-1, so later
     runs that day exit straight away
Pages are always rebuilt with whatever is present, showing "Data unavailable"
for the rest. From 10:00 IST a still-missing source raises one alert per day,
and the 30-minute retries continue. A Google campaign ID seen in sessions but
missing from GOOGLEADS_CONSOLIDATED raises one alert per day too.

Usage:
  python -m app.refresh                        # normal scheduled run
  python -m app.refresh --force                # rebuild even if complete
  python -m app.refresh --date 2026-10-28      # build for a specific D-1
  python -m app.refresh --meta-backfill-days 400   # one-off campaign-level Meta history
  python -m app.refresh --dump-inputs DIR          # also save the inputs, for app.preview
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import time
import sys
from zoneinfo import ZoneInfo

from . import (
    alerts,
    bq,
    commentary,
    google_ads,
    health,
    meta,
    reconcile,
    rules,
    secrets,
    settings,
    sheets,
    variants,
)
from .pages import build_all
from .shopify import Shopify
from .store import default_store

IST = ZoneInfo("Asia/Kolkata")
FUNNEL_HISTORY_START = (
    "2026-04-30"  # GoKwik funnel history before May is dropped
)


def _hhmm(value: str) -> dt.time:
    h, m = value.split(":")
    return dt.time(int(h), int(m))


def collect(
    cfg: dict, store, d1: str, meta_backfill_days: int = 0
) -> tuple[dict, dict]:
    """Everything the page builders need, plus {source: reason} for every
    required source that does not have D-1 yet."""
    d1_date = dt.date.fromisoformat(d1)
    start = d1_date - dt.timedelta(days=cfg["refresh"]["history_days"])
    required = set(cfg["refresh"]["required_sources"])
    missing: dict[str, str] = {}
    data: dict = {
        "d1": d1,
        "history_start": start.isoformat(),
        "funnel_start": FUNNEL_HISTORY_START,
        "unavailable": {},
    }

    # Google Ads straight from the API when its credentials are in; BigQuery
    # (a copy that lands around midday) is the fallback.
    gsrc = _google_from_api(cfg, d1, start.isoformat(), data["unavailable"])
    data["google_source"] = {
        "mode": "api" if gsrc else "bigquery",
        "note": data["unavailable"].get("google_api"),
    }

    # BigQuery
    checks = bq.run("refresh_check", d1=d1_date)
    if gsrc:
        checks = [c for c in checks if c["source"] != "google_ads"] + [
            gsrc["check"]
        ]
    data["checks"] = checks
    for c in checks:
        if c["source"] in required and not c["d1_rows"]:
            missing[c["source"]] = (
                f"no rows for {d1} yet (latest {c['latest_date']})"
            )
    window = {"start_date": start, "end_date": d1_date}
    orders = {
        **window,
        "exclude_name_regex": cfg["orders"]["exclude_name_regex"],
    }
    fb = cfg["freebies"]
    data["orders_daily"] = bq.run("orders_daily", **orders)
    # hour-by-hour orders: sales are found from these (when one went live)
    data["orders_hourly"] = bq.run("orders_hourly", **orders)
    data["order_attribution"] = bq.run("order_attribution", **orders)
    data["products"] = bq.run(
        "product_daily",
        **orders,
        exclude_product_types=fb["exclude_product_types"],
    )
    # basket size: orders by how many (non-gift) products they held: a combo
    # counts the products inside it, a pack of 2 counts 2 (packs read from
    # the last Shopify catalog pull, the same rules as the Products tab)
    combos = (cfg.get("basket") or {}).get("combo_products") or []
    packs = variants.pack_sizes(store.get_json("cache/catalog.json"))
    data["order_slabs"] = bq.run(
        "order_slabs",
        **orders,
        exclude_product_types=fb["exclude_product_types"],
        combo_ids=[c["id"] for c in combos],
        combo_counts=[str(int(c["products"])) for c in combos],
        pack_keys=list(packs),
        pack_sizes=[str(n) for n in packs.values()],
    )
    data["funnel"] = bq.run("funnel_daily", **window)
    data["google_ads"] = bq.run("google_ads_daily", **window)
    data["google_campaigns"] = bq.run("google_campaigns")
    data["google_tree"] = (gsrc or {}).get("tree") or []
    data["google_view"] = (gsrc or {}).get("view") or {}
    if gsrc:
        data["google_ads"] = gsrc["rows"]
        known = {c["campaign_id"]: c for c in data["google_campaigns"]}
        known.update({c["campaign_id"]: c for c in gsrc["campaigns"]})
        data["google_campaigns"] = list(known.values())

    # Shopify: sessions per day (cached, recent days re-pulled) and MRP
    scfg = cfg["shopify"]
    shop = None
    try:
        client_id = secrets.get_secret(scfg["client_id_secret"])
        client_secret = secrets.get_secret(scfg["client_secret_secret"])
        if not (client_id and client_secret):
            raise RuntimeError(
                "Shopify client ID / secret not in Secret Manager"
            )
        shop = Shopify(
            scfg["store"], scfg["api_version"], client_id, client_secret
        )
        refetch_from = d1_date - dt.timedelta(
            days=cfg["refresh"]["refetch_recent_days"] - 1
        )
        sessions, landing = {}, {}
        # A long history is filled over several runs: at most this many days
        # are pulled from Shopify per run, newest first, and the rest show as
        # "not pulled yet" until they are cached. D-1 is never held back.
        budget = cfg["refresh"].get("backfill_days_per_run", 40)
        pulled = 0
        for day in reversed(_days(start, d1_date)):
            s_path, l_path = (
                f"cache/sessions/{day}.json",
                f"cache/landing/{day}.json",
            )
            fresh = dt.date.fromisoformat(day) >= refetch_from
            s = None if fresh else store.get_json(s_path)
            l = None if fresh else store.get_json(l_path)
            if (s is None or l is None) and not fresh:
                if pulled >= budget:
                    continue
                pulled += 1
            if s is None:
                s = shop.sessions_day(day, cfg["sessions"]["breakdown_limit"])
                store.put_json(s_path, s)
            if l is None:
                l = shop.landing_day(day, cfg["sessions"]["landing_page_limit"])
                store.put_json(l_path, l)
            sessions[day], landing[day] = s, l
        if pulled >= budget:
            data["unavailable"]["history_backfill"] = (
                "Older days are still being pulled from Shopify "
                f"({budget} days per run); they fill in over the next runs"
            )
        data["sessions"], data["landing"] = sessions, landing
        if not sessions.get(d1, {}).get("totals", {}).get("sessions"):
            missing["shopify_sessions"] = (
                f"Shopify reports no sessions for {d1} yet"
            )
        # Shopify's own Orders and Total sales per day (what the team's D-1
        # sheet uses); the whole window is pulled each run, because returns
        # change Total sales after the day.
        try:
            names = [
                n for n in cfg["orders"]["exclude_name_regex"].split("|") if n
            ]
            data["shopify_sales"] = shop.sales_daily(
                start.isoformat(), d1, names
            )
            store.put_json("cache/shopify_sales.json", data["shopify_sales"])
            # the same report for app orders (tagged by the app), per platform
            try:
                data["shopify_sales_app"] = {
                    plat: shop.sales_daily(start.isoformat(), d1, names, tag=tag)
                    for plat, tag in (cfg.get("app_channel") or {}).get("tags", {}).items()
                }
                store.put_json("cache/shopify_sales_app.json", data["shopify_sales_app"])
            except Exception as exc:
                data["shopify_sales_app"] = store.get_json("cache/shopify_sales_app.json")
                data["unavailable"]["shopify_sales_app"] = f"Shopify app sales pull failed: {exc}" + (
                    " (showing the last good copy)" if data["shopify_sales_app"] else "")
        except Exception as exc:
            data["shopify_sales"] = store.get_json("cache/shopify_sales.json")
            data["unavailable"]["shopify_sales"] = (
                f"Shopify sales report pull failed: {exc}"
                + (
                    " (showing the last good copy)"
                    if data["shopify_sales"]
                    else ""
                )
            )
        # the Region tab: the same report by state, city and product
        if cfg.get("region", {}).get("enabled", True):
            region_notes: dict = {}
            try:
                from . import region

                data["region"] = region.collect(cfg, store, shop, d1, region_notes)
            except Exception as exc:  # never fail the refresh over this tab
                data["unavailable"]["region"] = f"Region data could not be pulled from Shopify: {exc}"
            data["region_notes"] = region_notes
        try:
            data["catalog"] = shop.catalog()
            store.put_json("cache/catalog.json", data["catalog"])
        except (
            Exception
        ) as exc:  # MRP is not worth failing the run for; reuse the last pull
            data["catalog"] = store.get_json("cache/catalog.json")
            data["unavailable"][
                "catalog"
            ] = f"Shopify products pull failed: {exc}"
    except Exception as exc:
        reason = f"Shopify API: {exc}"
        data["unavailable"]["shopify_sessions"] = reason
        missing["shopify_sessions"] = reason
        data["sessions"], data["landing"] = {}, {}
        data["catalog"] = store.get_json("cache/catalog.json")
        data["shopify_sales"] = store.get_json("cache/shopify_sales.json")

    # Meta Marketing API: last 7 days at ad level, cached per day
    mcfg = cfg["meta"]
    token = secrets.get_secret(mcfg["token_secret"])
    if not token:
        data["unavailable"][
            "meta"
        ] = f"Meta system-user token not in Secret Manager yet ({mcfg['token_secret']})"
    else:
        try:
            if meta_backfill_days:
                _meta_backfill(token, mcfg, store, d1_date, meta_backfill_days)
            since = d1_date - dt.timedelta(days=mcfg["lookback_days"] - 1)
            rows = _fetch_meta(token, mcfg, since.isoformat(), d1)
            by_day: dict[str, list] = {}
            for r in rows:
                by_day.setdefault(r["date"], []).append(r)
            # An empty result is not a zero day: never cache it, so a good
            # earlier pull is kept and the day reads as unavailable.
            for day, day_rows in by_day.items():
                store.put_json(f"cache/meta/{day}.json", day_rows)
            if not by_day.get(d1):
                missing["meta_ads"] = f"Meta returned no rows for {d1}"
            try:
                _meta_ad_history(token, mcfg, store, d1_date)
            except Exception as exc:  # a bonus: never fail the run for it
                data["unavailable"][
                    "meta_ad_history"
                ] = f"Meta ad-level history: {exc}"
            try:  # status, budget and launch date for the Meta view
                store.put_json("cache/meta_objects.json", meta.fetch_objects(token, mcfg))
            except Exception as exc:  # the view shows "unknown" status instead
                data["unavailable"]["meta_objects"] = f"Meta status and budgets: {exc}"
        except Exception as exc:
            data["unavailable"]["meta"] = f"Meta API: {exc}"
            missing["meta_ads"] = data["unavailable"]["meta"]
        cached = {}
        for day in _days(start, d1_date):
            rows = store.get_json(f"cache/meta/{day}.json")
            if rows is not None:
                cached[day] = rows
        data["meta"] = cached
        data["meta_objects"] = store.get_json("cache/meta_objects.json") or {}
    data["manual_spends"] = _manual_spends(cfg, store, data["unavailable"])
    # the team's sale / BAU calendar; the last good copy if a read fails
    try:
        labels, why = sheets.load_calendar(cfg)
    except Exception as exc:  # never fail the refresh over the calendar
        labels, why = {}, f"{type(exc).__name__}: {exc}"
    if labels:
        store.put_json("cache/phase_calendar.json", labels)
    else:
        labels = store.get_json("cache/phase_calendar.json") or {}
    if why:
        data["unavailable"]["phase_calendar"] = f"Sale calendar: {why}" + (
            " (showing the last good copy)" if labels else ""
        )
    data["phase_calendar"] = labels
    # the media plan's daily targets (Target vs achieved); the last good copy if a read fails
    try:
        plan, plan_act, why = sheets.load_plan_all(cfg)
    except Exception as exc:  # never fail the refresh over the targets
        plan, plan_act, why = {}, {}, f"{type(exc).__name__}: {exc}"
    if plan:
        store.put_json("cache/media_plan.json", plan)
    else:
        plan = store.get_json("cache/media_plan.json") or {}
    # the actuals the team types into the same tab: the Today tab compares
    # past days with these (they are the verified numbers)
    if plan_act:
        store.put_json("cache/media_plan_actuals.json", plan_act)
    else:
        plan_act = store.get_json("cache/media_plan_actuals.json") or {}
    data["media_plan_actuals"] = plan_act
    if why:
        data["unavailable"]["media_plan"] = f"Media plan: {why}" + (" (showing the last good copy)" if plan else "")
    data["media_plan"] = plan
    data["google_id_names"] = _google_id_names(cfg, data, store, gsrc)
    data["reconcile"] = _reconcile(
        cfg, data, d1, d1_date, gsrc, shop, token, missing
    )
    return data, missing


def _manual_spends(cfg: dict, store, unavailable: dict) -> dict:
    """Affiliate and CRM spends from the team's Google Sheets. A source that
    cannot be read this time falls back to the last good copy (and says so);
    one that has never been read stays unavailable with the reason."""
    out = {"sources": {}, "failed": {}, "stale": {}}
    if not cfg.get("manual_spends"):
        return out
    try:
        fresh, failed = sheets.load_all(cfg)
    except Exception as exc:  # never fail the refresh over a sheet
        fresh, failed = {}, {
            n: f"{type(exc).__name__}: {exc}"
            for n in cfg["manual_spends"]["sources"]
        }
    cache = store.get_json("cache/manual_spends.json") or {}
    for name in cfg["manual_spends"]["sources"]:
        if name in fresh:
            out["sources"][name] = fresh[name]
            cache[name] = fresh[name]
        elif name in cache:
            out["sources"][name] = cache[name]
            out["stale"][name] = failed.get(name, "not read")
        else:
            out["failed"][name] = failed.get(name, "not read")
    store.put_json("cache/manual_spends.json", cache)
    for name, why in {**out["failed"], **out["stale"]}.items():
        label = cfg["manual_spends"]["sources"][name].get("label", name)
        unavailable[f"sheet_{name}"] = f"{label} sheet: {why}" + (
            " (showing the last good copy)" if name in out["stale"] else ""
        )
    return out


def _google_id_names(cfg: dict, data: dict, store, gsrc: dict | None) -> dict:
    """Campaign names for Google IDs seen in sessions that the BigQuery copy
    does not know, so the check table reads as names, not numbers. Names that
    were found are cached; best effort, never fails the run."""
    try:
        scfg = cfg["sessions"]
        aware, known = rules.google_awareness_ids(
            data.get("google_campaigns") or [], scfg["awareness_name_regex"]
        )
        unknown: set[str] = set()
        for payload in (data.get("sessions") or {}).values():
            for r in payload["rows"]:
                _, u = rules.session_kind(
                    r["utm_source"], r["utm_campaign"], aware, known, scfg
                )
                if u:
                    unknown.add(u)
        names = store.get_json("cache/google_names.json") or {}
        todo = [i for i in unknown if i not in names]
        if todo and gsrc:
            found = google_ads.fetch_campaign_names(
                cfg["google_ads"], gsrc["creds"], todo
            )
            names.update({k: v for k, v in found.items() if v})
            store.put_json("cache/google_names.json", names)
        return {i: names[i] for i in unknown if i in names}
    except Exception:
        return {}


def _reconcile(
    cfg: dict,
    data: dict,
    d1: str,
    d1_date: dt.date,
    gsrc: dict | None,
    shop,
    meta_token: str | None,
    missing: dict,
) -> list[dict]:
    """Our D-1 against each source system's own total. A check that cannot
    run is recorded as such and never blocks the day."""
    rules_ = cfg["refresh"]["reconcile"]
    out: list[dict] = []

    def run_check(key, label, unit, fn):
        try:
            ours, theirs = fn()
        except Exception as exc:
            out.append(
                {
                    "key": key,
                    "label": label,
                    "unit": unit,
                    "ours": None,
                    "theirs": None,
                    "block": False,
                    "ok": None,
                    "diff": None,
                    "diff_pct": None,
                    "note": f"Could not check: {exc}",
                }
            )
            return
        out.append(
            reconcile.compare(key, label, unit, ours, theirs, rules_[key])
        )

    if shop and "shopify_orders" not in missing:
        run_check(
            "orders",
            "Orders, BigQuery vs Shopify",
            "int",
            lambda: (
                bq.run("orders_check", d1=d1_date)[0]["orders"],
                shop.orders_count(d1),
            ),
        )
    meta_rows = (data.get("meta") or {}).get(d1)
    if meta_token and meta_rows and "meta_ads" not in missing:
        run_check(
            "meta_spend",
            "Meta spend, rows vs account total",
            "inr",
            lambda: (
                sum(r["spend"] for r in meta_rows),
                meta.day_total(meta_token, cfg["meta"], d1),
            ),
        )
    if gsrc and "google_ads" not in missing:
        run_check(
            "google_spend",
            "Google spend, rows vs account total",
            "inr",
            lambda: (
                sum(r["spend"] for r in gsrc["rows"] if r["date"] == d1),
                google_ads.fetch_day_total(
                    cfg["google_ads"], gsrc["creds"], d1
                ),
            ),
        )
    missing.update(reconcile.failed(out))
    return out


def _google_from_api(
    cfg: dict, d1: str, since: str, unavailable: dict
) -> dict | None:
    """Daily campaign rows and the campaign list from the Google Ads API, or
    None (with the reason in `unavailable`) so the BigQuery copy is used."""
    gcfg = cfg["google_ads"]
    creds = {
        "client_id": secrets.get_secret(gcfg["client_id_secret"]),
        "client_secret": secrets.get_secret(gcfg["client_secret_secret"]),
        "refresh_token": secrets.get_secret(gcfg["refresh_token_secret"]),
    }
    absent = [k for k, v in creds.items() if not v]
    if absent:
        unavailable["google_api"] = (
            "Google Ads API credentials not in Secret Manager yet "
            f"({', '.join(absent)}); using the BigQuery copy"
        )
        return None
    try:
        rows = google_ads.fetch_daily(gcfg, creds, since, d1)
        campaigns = google_ads.fetch_campaigns(gcfg, creds)
    except Exception as exc:
        unavailable["google_api"] = (
            f"Google Ads API: {exc}; using the BigQuery copy"
        )
        return None
    tree = None
    try:
        tree = google_ads.fetch_tree(
            gcfg,
            creds,
            (
                dt.date.fromisoformat(d1)
                - dt.timedelta(days=gcfg.get("tree_days", 90) - 1)
            ).isoformat(),
            d1,
        )
    except Exception as exc:  # the drill-down is a bonus; never fail the run
        unavailable["google_tree"] = f"Google Ads ad groups and ads: {exc}"
    view = _google_view_reports(gcfg, creds, d1, since, unavailable)
    dates = [r["date"] for r in rows if r["date"] <= d1]
    return {
        "rows": rows,
        "campaigns": campaigns,
        "tree": tree,
        "view": view,
        "creds": creds,
        "check": {
            "source": "google_ads",
            "latest_date": max(dates) if dates else None,
            "d1_rows": sum(1 for r in rows if r["date"] == d1),
        },
    }


# The Google view's reports (Marketing › Google). Each is a pipeline addition
# switched on in config google_ads.reports once approved; a report that is
# off, or fails, leaves its levels showing "Data unavailable" with the reason.
GOOGLE_REPORTS = {
    "conv_split": "Conversions by action (purchase only)",
    "impression_share": "Search impression share",
    "objects": "Status, budget, bidding and ad strength",
    "keywords": "Keywords and Quality Score",
    "search_terms": "Search terms",
    "products": "Shopping products",
    "assets": "Assets",
    "video": "Video views and watch-through",
}


def _google_view_reports(gcfg: dict, creds: dict, d1: str, since: str, unavailable: dict) -> dict:
    on = gcfg.get("reports") or {}
    end = dt.date.fromisoformat(d1)
    tree_from = (end - dt.timedelta(days=gcfg.get("tree_days", 90) - 1)).isoformat()
    asset_from = (end - dt.timedelta(days=gcfg.get("assets_days", 30) - 1)).isoformat()
    lower = ["ad_group", "asset_group", "ad"] + [
        lvl for lvl, flag in (("keyword", "keywords"), ("product", "products")) if on.get(flag)
    ]
    out: dict = {
        "on": {k: bool(on.get(k)) for k in GOOGLE_REPORTS},
        "from": tree_from,
        "assets_from": asset_from,
        "conv_levels": ["campaign", *lower] if on.get("conv_split") else [],
    }
    jobs = {
        # the campaign split covers the whole history window, like the spend
        "conv_split": lambda: google_ads.fetch_conv_split(gcfg, creds, since, d1, ["campaign"])
        + google_ads.fetch_conv_split(gcfg, creds, tree_from, d1, lower),
        "impression_share": lambda: google_ads.fetch_impression_share(gcfg, creds, tree_from, d1),
        "objects": lambda: google_ads.fetch_objects(gcfg, creds),
        "keywords": lambda: google_ads.fetch_keywords(gcfg, creds, tree_from, d1),
        "search_terms": lambda: google_ads.fetch_search_terms(gcfg, creds, tree_from, d1),
        "products": lambda: google_ads.fetch_products(gcfg, creds, tree_from, d1),
        "assets": lambda: google_ads.fetch_assets(gcfg, creds, asset_from, d1),
        "video": lambda: google_ads.fetch_video(gcfg, creds, tree_from, d1),
    }
    for key, job in jobs.items():
        if not on.get(key):
            continue
        try:
            out[key] = job()
        except Exception as exc:  # one report failing never fails the run
            unavailable[f"google_{key}"] = f"Google Ads {GOOGLE_REPORTS[key].lower()}: {exc}"
            if key == "conv_split":
                out["conv_levels"] = []
    return out


def _fetch_meta(
    token: str,
    mcfg: dict,
    since: str,
    d1: str,
    pauses: tuple[int, ...] = (30, 60),
) -> list[dict]:
    """Meta sometimes answers with no rows for yesterday and fills them in
    minutes later; ask again a couple of times before giving up."""
    for attempt in range(len(pauses) + 1):
        rows = meta.fetch_all(token, mcfg, since, d1)
        if any(r["date"] == d1 for r in rows) or attempt == len(pauses):
            return rows
        time.sleep(pauses[attempt])
    return rows


def _meta_backfill(
    token: str, mcfg: dict, store, d1_date: dt.date, days: int
) -> None:
    """One-off campaign-level history (for MTD spend and sale detection).
    Days that already have an ad-level cache are left alone."""
    end = d1_date
    first = d1_date - dt.timedelta(days=days - 1)
    while end >= first:
        chunk_start = max(first, end - dt.timedelta(days=6))
        rows = meta.fetch_all(
            token,
            mcfg,
            chunk_start.isoformat(),
            end.isoformat(),
            level="campaign",
        )
        by_day: dict[str, list] = {}
        for r in rows:
            by_day.setdefault(r["date"], []).append(r)
        for day in _days(chunk_start, end):
            if (
                by_day.get(day)
                and store.get_json(f"cache/meta/{day}.json") is None
            ):
                store.put_json(f"cache/meta/{day}.json", by_day[day])
        end = chunk_start - dt.timedelta(days=1)


def _meta_ad_history(token: str, mcfg: dict, store, d1_date: dt.date) -> None:
    """Ad-level history behind the campaign > ad set > ad drill-down. The last
    few days are re-read every run (see lookback_days); this fills the older
    days once, newest first, a few weeks per run, and remembers the days that
    had no spend so they are not asked for again."""
    hist = mcfg.get("ad_history_days", 90)
    budget = mcfg.get("ad_backfill_days_per_run", 21)
    recent_from = d1_date - dt.timedelta(days=mcfg["lookback_days"] - 1)
    older = _days(
        d1_date - dt.timedelta(days=hist - 1),
        recent_from - dt.timedelta(days=1),
    )
    checked = set(store.get_json("cache/meta_ad_checked.json") or [])
    todo = []
    for day in reversed(older):
        rows = store.get_json(f"cache/meta/{day}.json")
        # an ad-level day cached before the funnel fields (link clicks, LPV,
        # ATC, reach) were kept is read again once, so the whole history has them
        if rows and all(r.get("ad_id") is not None and "lpv" in r for r in rows):
            continue
        if not rows and day in checked:
            continue
        todo.append(day)
    todo = sorted(todo[:budget])
    i = 0
    while i < len(todo):
        chunk = [todo[i]]
        while (
            i + len(chunk) < len(todo)
            and len(chunk) < 7
            and dt.date.fromisoformat(todo[i + len(chunk)])
            - dt.date.fromisoformat(chunk[-1])
            == dt.timedelta(days=1)
        ):
            chunk.append(todo[i + len(chunk)])
        rows = meta.fetch_all(token, mcfg, chunk[0], chunk[-1], level="ad")
        by_day: dict[str, list] = {}
        for r in rows:
            by_day.setdefault(r["date"], []).append(r)
        for day in chunk:
            if by_day.get(day):
                store.put_json(f"cache/meta/{day}.json", by_day[day])
            checked.add(day)
        i += len(chunk)
    store.put_json("cache/meta_ad_checked.json", sorted(checked))


def _days(start: dt.date, end: dt.date) -> list[str]:
    return [
        (start + dt.timedelta(days=i)).isoformat()
        for i in range((end - start).days + 1)
    ]


def sheet_resync_due(status: dict, now: dt.datetime, times: list[str]) -> list[str]:
    """Today's sheet re-read times (config refresh.sheet_resync, IST) that
    have passed and have not been run yet, as "YYYY-MM-DD HH:MM" keys. The
    team types the day's actuals into the media plan (and the spends into
    their sheets) after the morning build, so a finished day is rebuilt once
    at each of these times to pick them up."""
    done = set(status.get("sheet_resyncs") or [])
    return [
        f"{now.date().isoformat()} {t}"
        for t in times
        if now.time() >= _hhmm(t) and f"{now.date().isoformat()} {t}" not in done
    ]


def done_for_the_day(status: dict, build: str, force: bool = False, resync: list | None = None) -> bool:
    """A complete day is rebuilt only when something can change it: a new
    deploy (settings such as the spend-sheet ids may have changed), a spend
    sheet that could not be read last time (it may be readable now), or a
    sheet re-read time that has come round (sheet_resync_due)."""
    if force or resync or not status.get("complete"):
        return False
    if any(k.startswith("sheet_") for k in (status.get("unavailable") or {})):
        return False
    return not (build and status.get("build_sha") != build)


def run(
    d1: str | None = None,
    force: bool = False,
    meta_backfill_days: int = 0,
    dump_inputs: str | None = None,
) -> int:
    cfg = settings.config()
    store = default_store()
    now = dt.datetime.now(IST)
    d1 = d1 or (now.date() - dt.timedelta(days=1)).isoformat()
    status_path = f"status/{d1}.json"
    status = store.get_json(status_path) or {"d1": d1, "attempts": 0}
    build = os.environ.get("BUILD_SHA") or ""
    resync = sheet_resync_due(status, now, cfg["refresh"].get("sheet_resync") or [])
    if done_for_the_day(status, build, force, resync):
        alerts.log("D-1 already complete; nothing to do", d1=d1)
        return 0
    if resync:
        alerts.log("Re-reading the sheets", d1=d1, times=resync)

    data, missing = collect(cfg, store, d1, meta_backfill_days)
    if dump_inputs:
        out = pathlib.Path(dump_inputs)
        out.mkdir(parents=True, exist_ok=True)
        for key, value in data.items():
            if isinstance(value, (list, dict)):
                (out / f"{key}.json").write_text(
                    json.dumps(value, default=str), encoding="utf-8"
                )
    enabled = [t["id"] for t in settings.enabled_tabs()]
    pages, ctx = build_all(data, cfg, enabled)

    if "d1" in pages:
        previous = store.get_json("pages/d1.json") or {}
        prev_comment = previous.get("commentary") or {}
        if prev_comment.get("text") and prev_comment.get(
            "fingerprint"
        ) == commentary.fingerprint(pages["d1"]):
            pages["d1"]["commentary"] = prev_comment
        else:
            pages["d1"]["commentary"] = commentary.generate(
                pages["d1"], cfg["commentary"]
            )

    generated_at = now.isoformat(timespec="seconds")
    for tab, page in pages.items():
        page["generated_at"] = generated_at
        store.put_json(f"pages/{tab}.json", page)

    unclassified = ctx.unclassified_google_rows()
    status.update(
        attempts=status["attempts"] + 1,
        last_attempt=generated_at,
        build_sha=build,
        complete=not missing,
        missing=missing,
        unavailable=data["unavailable"],
        checks=data["checks"],
        unclassified_google_ids=unclassified,
    )
    # every run reads the sheets, so the re-read times passed so far are done
    status["sheet_resyncs"] = sorted(set(status.get("sheet_resyncs") or []) | set(resync))[-10:]
    arrived = status.setdefault("arrived", {})
    for key in health.KEYS:
        if key not in missing and key not in arrived:
            arrived[key] = generated_at
    if status["complete"]:
        status.setdefault("completed_at", generated_at)
    past = [
        store.get_json(f"status/{day}.json")
        for day in _days(
            dt.date.fromisoformat(d1) - dt.timedelta(days=7),
            dt.date.fromisoformat(d1) - dt.timedelta(days=1),
        )
    ]
    page = health.build(
        cfg, data, missing, status, [status] + past[::-1], generated_at
    )
    store.put_json("pages/health.json", page)
    if (
        missing
        and now.time() >= _hhmm(cfg["refresh"]["alert_from"])
        and not status.get("alerted_missing")
    ):
        alerts.send(
            f"Asaya dashboard: data for {d1} still missing at {now:%H:%M} IST",
            [f"{k}: {v}" for k, v in missing.items()]
            + ["The job retries every 30 minutes."],
        )
        status["alerted_missing"] = generated_at
    # Alert on IDs seen on D-1 only; older strays stay in the check table.
    fresh_unclassified = [u for u in unclassified if d1 in u["dates"]]
    if fresh_unclassified and not status.get("alerted_unclassified"):
        alerts.send(
            f"Asaya dashboard: Google campaign IDs in sessions are missing from GOOGLEADS_CONSOLIDATED ({d1})",
            [
                f"{u['campaign_id']}: {u['sessions']} sessions in the history window"
                for u in fresh_unclassified[:20]
            ]
            + [
                "They count as Perf until the campaign syncs; the dashboard recomputes on every run."
            ],
        )
        status["alerted_unclassified"] = generated_at
    store.put_json(status_path, status)
    store.put_json("status/latest.json", status)
    alerts.log(
        "Refresh finished",
        d1=d1,
        complete=status["complete"],
        missing=list(missing),
        reasons=missing,
    )
    return 0


def _alert_crash(exc: Exception) -> None:
    """Email once every few hours when the job itself crashes, so stale pages
    do not go unnoticed. Never raises: the crash is the thing being reported."""
    now = dt.datetime.now(IST)
    try:
        store = default_store()
        last = (store.get_json("status/crash.json") or {}).get("alerted")
        if last and (now - dt.datetime.fromisoformat(last)) < dt.timedelta(
            hours=3
        ):
            return
        store.put_json("status/crash.json", {"alerted": now.isoformat()})
    except Exception:
        pass
    alerts.send(
        f"Asaya dashboard: the refresh job crashed at {now:%H:%M} IST",
        [
            f"{type(exc).__name__}: {str(exc)[:400]}",
            "The pages keep showing the last good refresh. The job retries every 30 minutes.",
        ],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--date", help="D-1 to build (YYYY-MM-DD); defaults to yesterday in IST"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="rebuild even if the day is already complete",
    )
    parser.add_argument("--meta-backfill-days", type=int, default=0)
    parser.add_argument(
        "--dump-inputs",
        help="also write the collected inputs to this directory (real data: keep it private)",
    )
    args = parser.parse_args(argv)
    try:
        return run(
            args.date, args.force, args.meta_backfill_days, args.dump_inputs
        )
    except Exception as exc:
        _alert_crash(exc)
        raise


if __name__ == "__main__":
    sys.exit(main())
