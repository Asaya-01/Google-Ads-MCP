"""Meta reads for the Creative tab: read-only, on the allowlisted accounts
only, through the same retry / day-by-day / background-report path as the
D2C pull (app/meta.py). No action_attribution_windows is sent, so every
number uses each ad set's own attribution setting, as on the other tabs.
"""

from __future__ import annotations

import json
import time
import urllib.parse

from .. import meta

INSIGHT_FIELDS = (
    "date_start,account_id,campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,"
    "spend,impressions,reach,inline_link_clicks,outbound_clicks,actions,action_values,"
    "video_play_actions,video_thruplay_watched_actions,video_p25_watched_actions,"
    "video_p50_watched_actions,video_p75_watched_actions,video_p95_watched_actions,"
    "video_p100_watched_actions,video_avg_time_watched_actions,attribution_setting"
)
BREAKDOWN_FIELDS = "date_start,account_id,ad_id,spend,impressions,inline_link_clicks,actions,action_values"
# asked for too, unless Meta refuses it with that breakdown
BREAKDOWN_VIDEO = "video_thruplay_watched_actions"
VIDEO_LISTS = {
    "thruplays": "video_thruplay_watched_actions",
    "p25": "video_p25_watched_actions",
    "p50": "video_p50_watched_actions",
    "p75": "video_p75_watched_actions",
    "p95": "video_p95_watched_actions",
    "p100": "video_p100_watched_actions",
    "plays": "video_play_actions",
}
CREATIVE_FIELDS = (
    "id,object_type,video_id,image_hash,body,title,call_to_action_type,link_url,product_set_id,"
    "asset_feed_spec,object_story_spec,instagram_branded_content,effective_object_story_id"
)
AD_FIELDS = f"id,name,account_id,campaign_id,adset_id,created_time,effective_status,creative{{{CREATIVE_FIELDS}}}"


def _base(cfg: dict) -> str:
    return f"https://graph.facebook.com/{cfg['meta']['graph_api_version']}"


def _check(cfg: dict, account_id: str) -> None:
    if account_id not in cfg["meta"]["accounts"]:
        raise meta.MetaError(f"{account_id} is not on the Meta account allowlist")


def _sum_list(entries) -> float:
    return float(sum(float(e.get("value") or 0) for e in entries or []))


def _first(entries, types) -> float:
    return meta._first_action(entries, types)


def row_of(r: dict, cfg: dict) -> dict:
    """One compact ad x day record (numbers only, names kept apart)."""
    at = cfg["creative"]["action_types"]
    pt = cfg["meta"]["purchase_action_types"]
    rec = {
        "date": r["date_start"],
        "account_id": a if (a := str(r.get("account_id") or "")).startswith("act_") else f"act_{a}",
        "campaign_id": r.get("campaign_id"),
        "adset_id": r.get("adset_id"),
        "ad_id": r.get("ad_id"),
        "spend": float(r.get("spend") or 0),
        "impressions": int(r.get("impressions") or 0),
        "reach": int(r.get("reach") or 0),
        "link_clicks": int(float(r.get("inline_link_clicks") or 0)),
        "outbound": int(_sum_list(r.get("outbound_clicks"))),
        "purchases": _first(r.get("actions"), pt),
        "value": _first(r.get("action_values"), pt),
        "atc": _first(r.get("actions"), at["atc"]),
        "ic": _first(r.get("actions"), at["ic"]),
        "lpv": _first(r.get("actions"), at["lpv"]),
        "v3s": _first(r.get("actions"), at["video_3s"]),
        **{k: _sum_list(r.get(f)) for k, f in VIDEO_LISTS.items()},
        "avg_watch": _sum_list(r.get("video_avg_time_watched_actions")),
        "attribution": r.get("attribution_setting"),
    }
    return rec


def names_of(r: dict) -> dict:
    return {k: r.get(k) or "" for k in ("campaign_name", "adset_name", "ad_name")}


def insights(token: str, cfg: dict, account_id: str, since: str, until: str) -> tuple[list[dict], list[dict]]:
    """(rows, raw): ad x day rows for one account."""
    _check(cfg, account_id)
    params = {
        "level": "ad",
        "time_increment": 1,
        "time_range": json.dumps({"since": since, "until": until}),
        "fields": INSIGHT_FIELDS,
        "limit": 500,
        "access_token": token,
    }
    raw = meta._insights(_base(cfg), account_id, params)
    rows = []
    for r in raw:
        rec = row_of({**r, "account_id": account_id}, cfg)
        rec.update(names_of(r))
        rows.append(rec)
    return rows, raw


def breakdown(token: str, cfg: dict, account_id: str, dims: list[str], since: str, until: str) -> list[dict]:
    """ad x day x segment rows for one breakdown (age, gender, placement or
    device), each pulled on its own: Meta does not allow every pair."""
    _check(cfg, account_id)
    at = cfg["creative"]["action_types"]
    pt = cfg["meta"]["purchase_action_types"]
    params = {
        "level": "ad",
        "time_increment": 1,
        "time_range": json.dumps({"since": since, "until": until}),
        "fields": f"{BREAKDOWN_FIELDS},{BREAKDOWN_VIDEO}",
        "breakdowns": ",".join(dims),
        "limit": 500,
        "access_token": token,
    }
    try:
        raw = meta._insights(_base(cfg), account_id, params)
    except meta.MetaError as exc:
        if exc.transient:
            raise
        raw = meta._insights(_base(cfg), account_id, {**params, "fields": BREAKDOWN_FIELDS})
    out = []
    for r in raw:
        out.append({
            "date": r["date_start"], "account_id": account_id, "ad_id": r.get("ad_id"),
            "segment": " · ".join(str(r.get(d) or "unknown") for d in dims),
            "spend": float(r.get("spend") or 0), "impressions": int(r.get("impressions") or 0),
            "link_clicks": int(float(r.get("inline_link_clicks") or 0)),
            "purchases": _first(r.get("actions"), pt), "value": _first(r.get("action_values"), pt),
            "atc": _first(r.get("actions"), at["atc"]), "v3s": _first(r.get("actions"), at["video_3s"]),
            "lpv": _first(r.get("actions"), at["lpv"]), "thruplays": _sum_list(r.get(BREAKDOWN_VIDEO)),
        })
    return out


def reach_by_ad(token: str, cfg: dict, account_id: str, since: str, until: str) -> dict[str, dict]:
    """Unique reach per ad over a whole window (reach does not add up across
    days): {ad_id: {"reach", "impressions"}}."""
    _check(cfg, account_id)
    params = {
        "level": "ad",
        "time_range": json.dumps({"since": since, "until": until}),
        "fields": "ad_id,reach,impressions",
        "limit": 500,
        "access_token": token,
    }
    return {
        r["ad_id"]: {"reach": int(r.get("reach") or 0), "impressions": int(r.get("impressions") or 0)}
        for r in meta._insights(_base(cfg), account_id, params)
        if r.get("ad_id")
    }


def multi_get(cfg: dict, ids: list[str], params: dict, token: str, size: int = 50) -> tuple[dict, list[str]]:
    """({id: object}, [ids Meta refused]) for many objects by id, 50 to a
    Graph batch request (the ?ids= read is retired from v26). Each id is
    answered on its own, so a deleted or hidden one (e.g. a partnership ad's
    creative) is just left out. Temporary failures are asked again; if they
    persist, or Meta refuses the request outright, this raises."""
    out: dict[str, dict] = {}
    refused: list[str] = []
    reasons: list[str] = []
    query = urllib.parse.urlencode(params)

    def batch(chunk: list[str]) -> list[str]:
        """Asks for one chunk; returns the ids worth asking again."""
        reqs = [{"method": "GET", "relative_url": f"{i}?{query}"} for i in chunk]
        body = meta._call(_base(cfg), {"access_token": token}, method="post",
                          data={"batch": json.dumps(reqs), "include_headers": "false"})
        if not isinstance(body, list):
            raise meta.MetaError("Meta's batch answer was not a list")
        again = []
        for i, item in zip(chunk, body):
            if not item:  # Meta timed this one out
                again.append(i)
                continue
            try:
                obj = json.loads(item.get("body") or "{}")
            except ValueError:
                obj = {}
            if item.get("code") == 200 and isinstance(obj, dict) and "error" not in obj:
                out[i] = obj
                continue
            err = meta._error(obj.get("error") or {"message": f"HTTP {item.get('code')}"})
            if err.transient or (item.get("code") or 0) >= 500:
                again.append(i)
            else:
                refused.append(i)
                if len(reasons) < 3 and str(err) not in reasons:
                    reasons.append(str(err))
        return again

    for n in range(0, len(ids), size):
        again = batch(ids[n : n + size])
        for wait in meta.SHORT_WAITS:
            if not again:
                break
            time.sleep(wait)
            again = batch(again)
        if again:
            raise meta.MetaError(f"Meta kept failing {len(again)} ids as temporary", transient=True)
        if len(refused) >= 20 and not out:
            # the request itself is wrong (a field, the token's access), not
            # a few bad ids: stop and say so rather than refuse them all
            raise meta.MetaError(f"Meta refused every one of the first {len(refused)} ids: {reasons[0]}")
    if refused and not out:
        raise meta.MetaError(f"Meta refused all {len(refused)} ids: {reasons[0]}")
    LAST_REFUSALS[:] = reasons
    return out, refused


LAST_REFUSALS: list[str] = []


def ads(token: str, cfg: dict, ad_ids: list[str]) -> dict[str, dict]:
    """Ad objects with their creative, 50 at a time (ids Meta refuses are left out)."""
    allowed = set(cfg["meta"]["accounts"])
    got, _ = multi_get(cfg, ad_ids, {"fields": AD_FIELDS}, token)
    return {k: o for k, o in got.items() if f"act_{o.get('account_id')}" in allowed}


def thumbnails(token: str, cfg: dict, creative_ids: list[str]) -> tuple[dict[str, str], list[str]]:
    """({creative id: image URL}, [ids Meta refused]): a larger thumbnail
    (the default is 64 px), or the full image for an image ad."""
    px = cfg["creative"].get("thumbnail_px", 480)
    got, refused = multi_get(cfg, creative_ids, {"fields": "thumbnail_url,image_url",
                                                 "thumbnail_width": px, "thumbnail_height": px}, token)
    out = {cid: o.get("image_url") or o.get("thumbnail_url") for cid, o in got.items()
           if o.get("image_url") or o.get("thumbnail_url")}
    return out, refused + [c for c in creative_ids if c in got and c not in out]

