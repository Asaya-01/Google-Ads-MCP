"""The Creative job (Cloud Run job asaya-d2c-creative):

  python -m app.creative.job            # a normal run
  python -m app.creative.job --rebuild  # rebuild the page from the caches only

Each run, read-only on the allowlisted Meta accounts:
  1. ad x day Insights for the trailing days (attribution backfills) and up
     to backfill_days_per_run missing days of the history, newest first,
     into cache/creative/meta/<date>.json (the raw answer gzipped under
     raw/creative/<run date>/);
  2. the ad and creative objects for ads not seen before, or still active,
     into cache/creative/objects.json, and each new creative's thumbnail into
     cache/creative/thumbs/<creative id>.jpg;
  3. the audience breakdowns (age, gender, placement, device) for the
     trailing days and missing days of the last breakdown_days;
  4. unique reach per ad over the last 7 / 14 / 30 days;
  5. the followed competitors' ads, when Meta's ads_archive gives them (tried
     weekly; otherwise they arrive by upload, see competitors.py);
  6. pages/creative.json, pages/creative_audience.json (the breakdowns), and
     status/creative.json for Data health.
It never touches cache/meta/, the other pages, or the other jobs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import pathlib
import sys
import traceback
from zoneinfo import ZoneInfo

import requests

from .. import secrets, settings
from ..store import default_store
from . import audience, build, competitors, meta_pull

IST = ZoneInfo("Asia/Kolkata")
DAY_PATH = "cache/creative/meta/{}.json"
# v2: with landing page views and ThruPlays (the first version had neither)
BREAK_DIR = "cache/creative/breakdowns_v2/{}/"
BREAK_PATH = BREAK_DIR + "{}.json"
OBJECTS = "cache/creative/objects.json"
REACH = "cache/creative/reach.json"
THUMB = "cache/creative/thumbs/{}.jpg"
PAGE = "pages/creative.json"
STATUS = "status/creative.json"
CHUNK = 7  # days per Insights request


def put_bytes(store, path: str, data: bytes, content_type: str) -> None:
    if hasattr(store, "bucket"):
        blob = store.bucket.blob(path)
        blob.upload_from_string(data, content_type=content_type)
    else:
        p = pathlib.Path(store.root) / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def get_bytes(store, path: str) -> bytes | None:
    if hasattr(store, "bucket"):
        blob = store.bucket.blob(path)
        return blob.download_as_bytes() if blob.exists() else None
    p = pathlib.Path(store.root) / path
    return p.read_bytes() if p.exists() else None


def list_names(store, prefix: str, ext: str) -> set[str]:
    """File names (without the extension) under a prefix, any file type."""
    if hasattr(store, "bucket"):
        names = [b.name for b in store.bucket.list_blobs(prefix=prefix)]
    else:
        base = pathlib.Path(store.root) / prefix
        names = [str(p) for p in base.glob("*")] if base.exists() else []
    return {n.rsplit("/", 1)[-1][: -len(ext)] for n in names if n.endswith(ext)}


def _runs(days: list[str]) -> list[tuple[str, str]]:
    """Consecutive days as (since, until) pieces of at most CHUNK days."""
    out: list[list[str]] = []
    for d in sorted(days):
        if out and len(out[-1]) < CHUNK and (dt.date.fromisoformat(d) - dt.date.fromisoformat(out[-1][-1])).days == 1:
            out[-1].append(d)
        else:
            out.append([d])
    return [(r[0], r[-1]) for r in out]


def _span(end: dt.date, n: int) -> list[str]:
    return [(end - dt.timedelta(days=i)).isoformat() for i in range(n)]


def plan_days(have: set[str], latest: dt.date, history: int, trailing: int, per_run: int) -> list[str]:
    """The trailing days, plus the newest missing days of the history."""
    want = set(_span(latest, trailing))
    missing = [d for d in _span(latest, history) if d not in have and d not in want]
    return sorted(want | set(missing[:per_run]))


def pull_insights(store, token: str, cfg: dict, days: list[str], run_date: str, log: list) -> None:
    for since, until in _runs(days):
        rows: list[dict] = []
        raw_all = []
        for acct in cfg["meta"]["accounts"]:
            r, raw = meta_pull.insights(token, cfg, acct, since, until)
            rows.extend(r)
            raw_all.append({"account": acct, "since": since, "until": until, "data": raw})
        put_bytes(store, f"raw/creative/{run_date}/insights_{since}_{until}.json.gz",
                  gzip.compress(json.dumps(raw_all).encode()), "application/gzip")
        by_day: dict[str, list] = {}
        for r in rows:
            by_day.setdefault(r["date"], []).append(r)
        pulled = dt.datetime.now(IST).isoformat(timespec="seconds")
        for d in _span(dt.date.fromisoformat(until), (dt.date.fromisoformat(until) - dt.date.fromisoformat(since)).days + 1):
            store.put_json(DAY_PATH.format(d), {"date": d, "pulled_at": pulled, "rows": by_day.get(d, [])})
        log.append(f"insights {since}..{until}: {len(rows)} rows")


def pull_objects(store, token: str, cfg: dict, days: dict[str, list], latest: dt.date, log: list) -> dict:
    objects = store.get_json(OBJECTS) or {"ads": {}}
    recent = set(_span(latest, cfg["creative"]["trailing_days"]))
    seen, active = set(), set()
    for d, rows in days.items():
        for r in rows:
            if r.get("spend") or r.get("impressions"):
                seen.add(r["ad_id"])
                if d in recent:
                    active.add(r["ad_id"])
    want = sorted((seen - set(objects["ads"])) | active)
    if want:
        got = meta_pull.ads(token, cfg, want)
        objects["ads"].update(got)
        objects["updated_at"] = dt.datetime.now(IST).isoformat(timespec="seconds")
        store.put_json(OBJECTS, objects)
        put_bytes(store, f"raw/creative/{latest.isoformat()}/ads_{len(want)}.json.gz",
                  gzip.compress(json.dumps(got).encode()), "application/gzip")
    with_media = sum(1 for o in objects["ads"].values() if o.get("creative"))
    log.append(f"objects: asked {len(want)}, have {len(objects['ads'])} ({with_media} with their creative)"
               + (f"; Meta refused some, e.g. {meta_pull.LAST_REFUSALS[0]}" if meta_pull.LAST_REFUSALS else ""))
    return objects


THUMB_MISSES = "cache/creative/thumbs_missing.json"
THUMBS_PER_RUN = 600
THUMB_RETRY_DAYS = 7


def pull_thumbs(store, token: str, cfg: dict, objects: dict, log: list, days: dict | None = None) -> set[str]:
    """Saves each creative's thumbnail once, the biggest spenders first.
    Creatives Meta hides from the API (partnership / privacy-check ads) are
    skipped; ones it refuses or has no image for are tried again weekly."""
    have = list_names(store, "cache/creative/thumbs/", ".jpg")
    misses = store.get_json(THUMB_MISSES) or {}
    today = dt.datetime.now(IST).date()
    spend: dict[str, float] = {}
    by_ad = {a: (o.get("creative") or {}) for a, o in objects["ads"].items()}
    for rows in (days or {}).values():
        for r in rows:
            cid = by_ad.get(r.get("ad_id"), {}).get("id")
            if cid:
                spend[cid] = spend.get(cid, 0) + (r.get("spend") or 0)
    hidden = {c.get("id") for c in by_ad.values() if c.get("object_type") == "PRIVACY_CHECK_FAIL"}
    recent_miss = {c for c, d in misses.items()
                   if (today - dt.date.fromisoformat(d)).days < THUMB_RETRY_DAYS}
    cids = {c.get("id") for c in by_ad.values()} - {None} - have - hidden - recent_miss
    cids = sorted(cids, key=lambda c: (-spend.get(c, 0), c))[:THUMBS_PER_RUN]
    got = failed = 0
    if cids:
        urls, refused = meta_pull.thumbnails(token, cfg, cids)
        for cid in refused:
            misses[cid] = today.isoformat()
        for cid, url in urls.items():
            try:
                r = requests.get(url, timeout=30)
            except requests.RequestException:
                r = None
            if r is not None and r.ok and r.content:
                put_bytes(store, THUMB.format(cid), r.content, r.headers.get("content-type", "image/jpeg"))
                have.add(cid)
                misses.pop(cid, None)
                got += 1
            else:
                misses[cid] = today.isoformat()
                failed += 1
        store.put_json(THUMB_MISSES, misses)
    log.append(f"thumbnails: {got} new, {len(have)} saved, {len(hidden)} hidden by Meta, "
               f"{len(misses)} without an image (tried again weekly), {failed} downloads failed")
    return have


def pull_breakdowns(store, token: str, cfg: dict, latest: dt.date, log: list) -> None:
    ccfg = cfg["creative"]
    for dim, fields in ccfg["breakdowns"].items():
        have = list_names(store, BREAK_DIR.format(dim), ".json")
        days = plan_days(have, latest, ccfg["breakdown_days"], ccfg["trailing_days"], ccfg["backfill_days_per_run"])
        for since, until in _runs(days):
            rows = []
            for acct in cfg["meta"]["accounts"]:
                rows.extend(meta_pull.breakdown(token, cfg, acct, fields, since, until))
            by_day: dict[str, list] = {}
            for r in rows:
                by_day.setdefault(r["date"], []).append(r)
            for d in _span(dt.date.fromisoformat(until), (dt.date.fromisoformat(until) - dt.date.fromisoformat(since)).days + 1):
                store.put_json(BREAK_PATH.format(dim, d), {"date": d, "rows": by_day.get(d, [])})
        log.append(f"breakdown {dim}: {len(days)} days")


def pull_reach(store, token: str, cfg: dict, latest: dt.date, log: list) -> dict:
    out = {"as_of": latest.isoformat(), "windows": {}}
    for n in cfg["creative"]["reach_windows"]:
        since = (latest - dt.timedelta(days=n - 1)).isoformat()
        per: dict = {}
        for acct in cfg["meta"]["accounts"]:
            per.update(meta_pull.reach_by_ad(token, cfg, acct, since, latest.isoformat()))
        out["windows"][str(n)] = per
    store.put_json(REACH, out)
    log.append(f"reach: {', '.join(f'{k}d {len(v)} ads' for k, v in out['windows'].items())}")
    return out


def load_days(store, cfg: dict, latest: dt.date) -> dict[str, list]:
    out = {}
    for d in _span(latest, cfg["creative"]["history_days"]):
        doc = store.get_json(DAY_PATH.format(d))
        if doc is not None:
            out[d] = doc.get("rows") or []
    return out


def rebuild(store, cfg: dict, latest: dt.date, errors: dict | None = None) -> dict:
    days = load_days(store, cfg, latest)
    objects = store.get_json(OBJECTS) or {"ads": {}}
    reach = store.get_json(REACH)
    thumbs = list_names(store, "cache/creative/thumbs/", ".jpg")
    page = build.build(days, objects, reach, cfg, thumbs)
    store.put_json(PAGE, page)
    try:
        aud = {dim: {} for dim in cfg["creative"]["breakdowns"]}
        for dim in aud:
            for d in _span(latest, cfg["creative"]["breakdown_days"]):
                doc = store.get_json(BREAK_PATH.format(dim, d))
                if doc is not None:
                    aud[dim][d] = doc.get("rows") or []
        store.put_json(audience.PAGE, audience.build(aud, [a["id"] for a in page["ads"]]))
    except Exception as exc:  # the Overview never waits on the Audience data
        traceback.print_exc()
        (errors if errors is not None else {})["audience page"] = f"{type(exc).__name__}: {exc}"[:300]
    return page


def run(store=None, now: dt.datetime | None = None, only_rebuild: bool = False) -> dict:
    store = store or default_store()
    cfg = settings.config()
    ccfg = cfg["creative"]
    now = now or dt.datetime.now(IST)
    latest = now.date() - dt.timedelta(days=1)
    status = store.get_json(STATUS) or {}
    log: list[str] = []
    errors: dict[str, str] = {}
    if not only_rebuild:
        token = secrets.get_secret(cfg["meta"]["token_secret"])
        if not token:
            errors["token"] = "The Meta token secret could not be read."
        else:
            have = list_names(store, "cache/creative/meta/", ".json")
            want = plan_days(have, latest, ccfg["history_days"], ccfg["trailing_days"], ccfg["backfill_days_per_run"])
            steps = [
                ("insights", lambda: pull_insights(store, token, cfg, want, latest.isoformat(), log)),
                ("objects", lambda: pull_objects(store, token, cfg, load_days(store, cfg, latest), latest, log)),
                ("thumbnails", lambda: pull_thumbs(store, token, cfg, store.get_json(OBJECTS) or {"ads": {}}, log,
                                                    load_days(store, cfg, latest))),
                ("reach", lambda: pull_reach(store, token, cfg, latest, log)),
                ("breakdowns", lambda: pull_breakdowns(store, token, cfg, latest, log)),
                ("competitors", lambda: competitors.job_step(store, token, cfg, now, log)),
            ]
            for name, step in steps:
                try:
                    step()
                except Exception as exc:  # one failed step never stops the rest
                    errors[name] = f"{type(exc).__name__}: {exc}"[:500]
                    traceback.print_exc()
    page = rebuild(store, cfg, latest, errors)
    have = sorted(list_names(store, "cache/creative/meta/", ".json"))
    span = set(_span(latest, ccfg["history_days"]))
    bd = {dim: max(list_names(store, BREAK_DIR.format(dim), ".json"), default=None)
          for dim in ccfg["breakdowns"]}
    status = {
        **status,
        "ran_at": now.isoformat(timespec="seconds"),
        "latest_day": page.get("as_of"),
        "days_cached": len(span & set(have)),
        "days_wanted": len(span),
        "missing_days": len(span - set(have)),
        "ads": len(page["ads"]),
        "creatives": len(page["creatives"]),
        "objects_updated_at": (store.get_json(OBJECTS) or {}).get("updated_at"),
        "breakdowns_latest": bd,
        "reach_as_of": page.get("reach_as_of"),
        "errors": errors,
        "log": log,
    }
    if not errors:
        status["last_ok_at"] = status["ran_at"]
    store.put_json(STATUS, status)
    print(json.dumps({k: status[k] for k in ("latest_day", "days_cached", "missing_days", "ads", "creatives", "errors")}, default=str))
    return status


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rebuild", action="store_true", help="rebuild the page from the caches, no Meta calls")
    args = ap.parse_args(argv)
    st = run(only_rebuild=args.rebuild)
    return 1 if st.get("errors") and not st.get("days_cached") else 0


if __name__ == "__main__":
    sys.exit(main())
