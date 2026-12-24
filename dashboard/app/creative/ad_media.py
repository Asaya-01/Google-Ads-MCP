"""The video or picture of other brands' ads, and whether each is a video, an
image or a carousel, for the Competitor sub-tab.

Meta gives neither for other brands' ads and forbids framing its pages, so
this asks ScrapeCreators (a third party, not Meta). It is off until its key is
in Secret Manager, and asks only when someone presses a button:

  resolve  Watch ad: one ad by its Ad Library id, one prepaid credit
  scan     Find formats: a brand's live ads, a page at a time, one credit a page

Only public ids are sent. What comes back is kept in one file per brand. Links
are used until Meta's signature on them runs out, so pressing again is free;
formats are kept for good. No video is downloaded or stored.
"""

from __future__ import annotations

import time
import urllib.parse

import requests

from .play import _host_ok

URL = "https://api.scrapecreators.com/v1/facebook/adLibrary/"
BRAND = "creative/competitors/media/{}.json"
MAX_PAGES = 4  # credits one press of Find formats may spend on a brand
HOSTS = ("fbcdn.net", "cdninstagram.com")
TIMEOUT = 40
MARGIN = 3600  # a link must have this long left to be handed out
NO_EXPIRY = 6 * 3600  # how long to keep links that do not say when they end
MAX_ITEMS = 12


class MediaError(Exception):
    """Why an ad's media could not be had, in words for the person asking."""


def _link(*urls) -> str | None:
    return next((u for u in urls if isinstance(u, str) and u and _host_ok(u, HOSTS)), None)


def _ends(url: str) -> float | None:
    """When a signed Meta link stops working: its `oe`, seconds in hex."""
    try:
        return float(int(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["oe"][0], 16))
    except (KeyError, ValueError):
        return None


def items(snap: dict) -> list[dict]:
    """[{type: video|image, url, alt, poster}] in the ad's own order."""
    rows = [r for k in ("videos", "images", "cards", "extra_videos", "extra_images") for r in (snap.get(k) or []) if isinstance(r, dict)]
    out, seen = [], set()
    for r in rows:
        poster = _link(r.get("video_preview_image_url"))
        hd, sd = _link(r.get("video_hd_url"), r.get("video_hd_handle")), _link(r.get("video_sd_url"), r.get("video_sd_handle"))
        if hd or sd:
            it = {"type": "video", "url": hd or sd, "alt": sd if hd and sd != hd else None, "poster": poster}
        else:
            url = _link(r.get("original_image_url"), r.get("resized_image_url"), r.get("original_image_handle"), r.get("resized_image_handle"), poster)
            if not url:
                continue
            it = {"type": "image", "url": url, "alt": None, "poster": None}
        if urllib.parse.urlsplit(it["url"]).path not in seen:
            seen.add(urllib.parse.urlsplit(it["url"]).path)
            out.append(it)
    return out[:MAX_ITEMS]


def format_of(snap: dict, found: list[dict]) -> str:
    """Video / Image / Carousel / Catalogue / Other, as Meta shows the ad. An
    ad with several versions (DCO) goes by its media: any video makes it one."""
    shown = str(snap.get("display_format") or "").upper()
    if "CAROUSEL" in shown:
        return "Carousel"
    if shown == "DPA":
        return "Catalogue"
    if shown == "VIDEO" or any(i["type"] == "video" for i in found):
        return "Video"
    return "Image" if found or "IMAGE" in shown else "Other"


def _record(snap, now: float) -> dict:
    snap = snap if isinstance(snap, dict) else {}
    found = items(snap)
    ends = [e for it in found for u in (it["url"], it["alt"], it["poster"]) if u and (e := _ends(u))]
    return {"format": format_of(snap, found), "items": found, "until": min(ends) - MARGIN if ends else now + NO_EXPIRY}


def _ask(key: str, path: str, params: dict) -> dict:
    try:
        r = requests.get(URL + path, params=params, headers={"x-api-key": key}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise MediaError(f"The video service did not answer ({type(exc).__name__}). Try again in a minute.") from None
    if r.status_code == 402:
        raise MediaError("The video service account is out of credits.")
    if r.status_code in (401, 403):
        raise MediaError("The video service refused the request: check its key and credits.")
    if r.status_code == 404:
        raise MediaError("The video service could not find this ad; it may have been taken down.")
    try:
        doc = r.json()
    except ValueError:
        doc = None
    if r.status_code != 200 or not isinstance(doc, dict) or not doc.get("success", True):
        raise MediaError(f"The video service had a problem (HTTP {r.status_code}). Try again in a minute.")
    return doc


def load(store, pid: str) -> dict:
    return (store.get_json(BRAND.format(pid)) or {}).get("ads") or {}


def _keep(store, pid: str, recs: dict) -> None:
    if recs:
        store.put_json(BRAND.format(pid), {"ads": {**load(store, pid), **recs}})


def resolve(store, key: str, ad_id: str, pid: str, now: float | None = None) -> dict:
    """{format, items, until} for one ad of the brand's page `pid`."""
    now = now or time.time()
    kept = load(store, pid).get(ad_id)
    if kept and kept["items"] and kept["until"] > now:
        return kept
    rec = _record(_ask(key, "ad", {"id": ad_id}).get("snapshot"), now)
    if not rec["items"]:
        raise MediaError("The video service returned no video or picture for this ad.")
    _keep(store, pid, {ad_id: rec})
    return rec


def scan(store, key: str, pid: str, ids: set[str], live: set[str], now: float | None = None) -> dict:
    """The formats of a brand's live ads, newest first, until every live ad
    we list is known or MAX_PAGES are read. Each page is kept as it comes: it
    has been paid for."""
    now = now or time.time()
    left = live - set(load(store, pid))
    credits, found, cursor = 0, 0, None
    while left and credits < MAX_PAGES:
        params = {"pageId": pid, "country": "IN", "status": "ACTIVE", "sort_by": "relevancy_monthly_grouped"}
        doc = _ask(key, "company/ads", {**params, "cursor": cursor} if cursor else params)
        credits += 1
        rows = [r for r in doc.get("results") or [] if isinstance(r, dict)]
        recs = {i: _record(r.get("snapshot"), now) for r in rows if (i := str(r.get("ad_archive_id") or "")) in ids}
        _keep(store, pid, recs)
        found += len(left & set(recs))
        left -= set(recs)
        cursor = doc.get("cursor")
        if not rows or not cursor:
            break
    return {"found": found, "left": len(left), "credits": credits}


def annotate(store, view: dict, now: float | None = None) -> None:
    """Adds each feed ad's format and, while its link works, its picture."""
    now = now or time.time()
    known: dict[str, dict] = {}
    for b in view["follow"]:
        known.update(load(store, b["page_id"]))
    for a in view["feed"]:
        rec = known.get(a["id"])
        a["format"] = rec["format"] if rec else None
        if rec and rec["items"] and rec["until"] > now:
            first = rec["items"][0]
            a["thumb"] = first["poster"] if first["type"] == "video" else first["url"]
    view["format_credits"] = MAX_PAGES
