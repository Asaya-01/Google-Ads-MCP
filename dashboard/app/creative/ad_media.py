"""The video or picture of another brand's ad, looked up when someone presses
Watch ad on the Competitor sub-tab.

Meta gives no media for other brands' ads and forbids framing its pages, so
this asks ScrapeCreators (a third party, not Meta) for one ad by its Ad
Library id. It is off until its key is in Secret Manager. Only the public ad
id is sent. A lookup costs one prepaid credit; the answer is kept until
Meta's signed links run out, so pressing again is free. Links only: no video
is downloaded or stored.
"""

from __future__ import annotations

import time
import urllib.parse

import requests

from .play import _host_ok

URL = "https://api.scrapecreators.com/v1/facebook/adLibrary/ad"
CACHE = "creative/competitors/media/{}.json"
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


def items(doc: dict) -> list[dict]:
    """[{type: video|image, url, alt, poster}] in the ad's own order."""
    snap = doc.get("snapshot") or {}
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


def _ask(key: str, ad_id: str) -> dict:
    try:
        r = requests.get(URL, params={"id": ad_id}, headers={"x-api-key": key}, timeout=TIMEOUT)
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


def resolve(store, key: str, ad_id: str, now: float | None = None) -> dict:
    """{items, until} for one ad of the competitor ledger."""
    now = now or time.time()
    path = CACHE.format(ad_id)
    kept = store.get_json(path)
    if kept and kept.get("until", 0) > now:
        return kept
    found = items(_ask(key, ad_id))
    if not found:
        raise MediaError("The video service returned no video or picture for this ad.")
    ends = [e for it in found for u in (it["url"], it["alt"], it["poster"]) if u and (e := _ends(u))]
    out = {"items": found, "until": min(ends) - MARGIN if ends else now + NO_EXPIRY}
    store.put_json(path, out)
    return out
