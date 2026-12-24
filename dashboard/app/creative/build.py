"""pages/creative.json from the Creative caches: ads (with their tags),
creatives, groups ("units": account + stage, or a Top Funnel campaign) and
ad x day rows in columns, so the web service can sum any dates.

Reach and Amazon campaigns are left out entirely (config sessions.social_name_regex).
"""

from __future__ import annotations

import datetime as dt

from .. import settings
from . import families, model
from .engine import SUMS

ROW_MAP = {"spend": "spend", "imp": "impressions", "link": "link_clicks", "out": "outbound", "pur": "purchases",
           "val": "value", "atc": "atc", "ic": "ic", "lpv": "lpv", "v3s": "v3s", "thru": "thruplays",
           "p25": "p25", "p50": "p50", "p75": "p75", "p95": "p95", "p100": "p100", "plays": "plays"}


def _iso(ts: str | None) -> str | None:
    """Meta's 2026-12-04T21:13:05+0530 as 2026-12-04T21:13:05+05:30."""
    if not ts:
        return None
    if len(ts) >= 5 and ts[-5] in "+-" and ts[-3] != ":":
        ts = ts[:-2] + ":" + ts[-2:]
    return ts


def _creative_rec(c: dict | None) -> dict:
    c = c or {}
    afs = c.get("asset_feed_spec") or {}
    bodies = [b.get("text") for b in afs.get("bodies") or [] if b.get("text")]
    titles = [t.get("text") for t in afs.get("titles") or [] if t.get("text")]
    return {
        "id": c.get("id"),
        "object_type": c.get("object_type"),
        "body": c.get("body") or (bodies[0] if bodies else None),
        "title": c.get("title") or (titles[0] if titles else None),
        "cta": c.get("call_to_action_type") or ((afs.get("call_to_action_types") or [None])[0]),
        "link": c.get("link_url"),
        "variants": len(bodies),
        "partnership": bool(c.get("instagram_branded_content")),
        "hidden": c.get("object_type") == "PRIVACY_CHECK_FAIL",
    }


def build(days: dict[str, list[dict]], objects: dict, reach: dict | None, cfg: dict | None = None,
          thumbs: set[str] | None = None) -> dict:
    """days: {date: [row, ...]} (rows carry names); objects: {"ads": {id: ad
    object with its creative}}; reach: {"as_of", "windows": {"7": {ad_id:
    {reach, impressions}}}}; thumbs: creative ids with a saved thumbnail."""
    cfg = cfg or settings.config()
    ccfg = cfg["creative"]
    dates = sorted(d for d, rows in days.items() if rows is not None)
    obj_ads = (objects or {}).get("ads", {})
    ads: list[dict] = []
    ad_index: dict[str, int] = {}
    units: dict[str, dict] = {}
    creatives: dict[str, dict] = {}
    cols: dict[str, list] = {"d": [], "a": [], **{k: [] for k in SUMS}}
    excluded_spend = 0.0
    day_spend: dict[str, dict[str, float]] = {d: {} for d in dates}
    attribution: dict[str, dict[str, float]] = {}
    for di, d in enumerate(dates):
        for r in days[d]:
            if not (r.get("spend") or r.get("impressions")):
                continue
            t = None
            ad_id = r["ad_id"]
            if ad_id not in ad_index:
                o = obj_ads.get(ad_id) or {}
                t = model.tags(r, cfg)
                if t["excluded"]:
                    ad_index[ad_id] = -1
                else:
                    creative = o.get("creative")
                    ckey, how = model.creative_key(creative, r.get("ad_name") or "", cfg)
                    fmt = model.format_of(creative, t["parsed"], t["stage"])
                    ad_index[ad_id] = len(ads)
                    p = t["parsed"]
                    ads.append({
                        "id": ad_id, "name": r.get("ad_name") or o.get("name") or "", "account": r["account_id"],
                        "campaign_id": r.get("campaign_id"), "campaign": r.get("campaign_name") or "",
                        "adset": r.get("adset_name") or "", "created": _iso(o.get("created_time")),
                        "status": o.get("effective_status"), "ckey": ckey, "how": how, "stage": t["stage"],
                        "goal": t["goal"], "unit": t["unit"], "sku": t["sku"]["code"], "sku_label": t["sku"]["label"],
                        "sku_kind": t["sku"]["kind"], "offer": t["offer"], "format": fmt,
                        "creative_id": (creative or {}).get("id"),
                        "tags": {k: p[k] for k in ("creator", "concepts", "language", "geo", "offer", "launch", "ugc", "collab", "prefix")},
                    })
                    if t["unit"] not in units:
                        acct = ccfg["accounts"].get(r["account_id"], {})
                        units[t["unit"]] = {
                            "account": r["account_id"], "account_label": acct.get("label", r["account_id"]),
                            "role": t["role"], "goal": t["goal"], "stage": t["stage"],
                            "campaign_id": r.get("campaign_id") if t["goal"] else None,
                            "label": (r.get("campaign_name") if t["goal"] else t["stage"]),
                        }
                    rec = creatives.setdefault(ckey, {"how": how, "format": fmt, "ads": 0, **_creative_rec(creative)})
                    rec["ads"] += 1
                    if not rec.get("id") and creative:
                        rec.update(_creative_rec(creative))
                    cid = (creative or {}).get("id")
                    if cid and thumbs is not None and cid in thumbs and not rec.get("thumb"):
                        rec["thumb"] = cid
            ai = ad_index[ad_id]
            ds = day_spend[d]
            ds[r["account_id"]] = ds.get(r["account_id"], 0) + (r.get("spend") or 0)
            if ai < 0:
                excluded_spend += r.get("spend") or 0
                continue
            cols["d"].append(di)
            cols["a"].append(ai)
            for k, src in ROW_MAP.items():
                cols[k].append(r.get(src) or 0)
            cols["watch"].append((r.get("avg_watch") or 0) * (r.get("plays") or 0))
            if r.get("attribution"):
                acc = attribution.setdefault(r["account_id"], {})
                acc[r["attribution"]] = acc.get(r["attribution"], 0) + (r.get("spend") or 0)
    # earliest launch per creative, its name (the biggest ad's), stages and accounts
    for a in ads:
        c = creatives[a["ckey"]]
        if a["created"] and (not c.get("launch") or a["created"] < c["launch"]):
            c["launch"] = a["created"]
        c.setdefault("name", a["name"])
        c.setdefault("accounts", [])
        if a["account"] not in c["accounts"]:
            c["accounts"].append(a["account"])
    rwin = {}
    if reach:
        for w, per in (reach.get("windows") or {}).items():
            rwin[w] = {str(ad_index[a]): [v["reach"], v["impressions"]] for a, v in per.items()
                       if ad_index.get(a, -1) >= 0}
    accounts = {a: {"label": v["label"], "role": v["role"],
                    "attribution": dict(sorted((attribution.get(a) or {}).items(), key=lambda kv: -kv[1]))}
                for a, v in ccfg["accounts"].items()}
    return families.apply({
        "title": "Creative",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "as_of": dates[-1] if dates else None,
        "dates": dates,
        "accounts": accounts,
        "units": units,
        "ads": ads,
        "creatives": creatives,
        "rows": cols,
        "reach": rwin,
        "reach_as_of": (reach or {}).get("as_of"),
        "excluded_spend": excluded_spend,
        "day_spend": day_spend,
        "settings": {k: ccfg[k] for k in ("benchmarks_roas", "gates", "fatigue", "tf_ceilings", "top_funnel_goals", "max_discount")},
        "notes": [
            "Meta-attributed: purchases and revenue are what Meta reports under each ad set's own attribution setting; Shopify is the source of truth on the other tabs.",
            "Reach and Amazon campaigns are left out (the same rule as the rest of the dashboard).",
            "Hook rate = 3-second plays (actions: video_view) ÷ impressions; never video_play_actions, which counts autoplay starts.",
            "CTR here is link clicks ÷ impressions (the Marketing tab's Meta CTR counts all clicks).",
            "Frequency is the creative's biggest-spend ad over the last 7 days (reach does not add up across ads).",
        ],
    }, cfg)
