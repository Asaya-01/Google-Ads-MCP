"""What the Creative tab's play button shows, asked from Meta when someone
presses it (read-only; nothing is downloaded or stored).

1. The video file itself, when Meta lets the dashboard's token read it.
2. Otherwise Meta's own ad preview, the player Ads Manager shows. It works
   for nearly every ad, partnership ads included. Its link is signed by Meta
   and expires, so links are kept for only a few minutes.
"""

from __future__ import annotations

import html
import re
import time
import urllib.parse

from .. import meta

FORMATS = {"feed": "MOBILE_FEED_STANDARD", "instagram": "INSTAGRAM_STANDARD", "story": "INSTAGRAM_STORY"}
TTL = 15 * 60
MAX_CACHED = 500
WAITS = (2,)  # someone is watching a spinner: one more try, not a minute of them
_cache: dict[tuple[str, str], tuple[float, dict]] = {}
_SRC = re.compile(r'<iframe[^>]*\ssrc="([^"]+)"', re.I)
_DIM = {k: re.compile(rf'<iframe[^>]*\s{k}="(\d+)"', re.I) for k in ("width", "height")}


def _host_ok(url: str, domains: tuple[str, ...]) -> bool:
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == d or host.endswith("." + d) for d in domains)


def _get(cfg: dict, token: str, path: str, **params) -> dict:
    base = f"https://graph.facebook.com/{cfg['meta']['graph_api_version']}"
    return meta._call(f"{base}/{path}", {**params, "access_token": token}, waits=WAITS) or {}


def _file(cfg: dict, token: str, video_id: str) -> dict | None:
    """The video's own file, or None when Meta does not share it."""
    try:
        src = _get(cfg, token, video_id, fields="source").get("source")
    except meta.MetaError:
        return None
    if src and _host_ok(src, ("fbcdn.net", "facebook.com", "cdninstagram.com")):
        return {"kind": "video", "url": src}
    return None


def _preview(cfg: dict, token: str, ad_id: str, fmt: str) -> dict:
    rows = _get(cfg, token, f"{ad_id}/previews", ad_format=FORMATS[fmt]).get("data") or []
    body = (rows[0] or {}).get("body") or "" if rows else ""
    m = _SRC.search(body)
    url = html.unescape(m.group(1)) if m else ""
    if not _host_ok(url, ("facebook.com",)):
        raise meta.MetaError("Meta returned no preview for this ad")
    dims = {k: int(d.group(1)) for k, rx in _DIM.items() if (d := rx.search(body))}
    return {"kind": "preview", "url": url, "format": fmt, **dims}


def resolve(cfg: dict, token: str, ad: dict, fmt: str | None = None) -> dict:
    """{kind: video|preview, url, ...} for one ad of pages/creative.json.
    fmt (feed / instagram / story) asks for that preview; without it the
    video file is tried first, then the feed preview."""
    key = (ad["id"], fmt or "")
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    out = None
    ckey = ad.get("ckey") or ""
    if not fmt and ckey.startswith("v:"):
        out = _file(cfg, token, ckey[2:])
    out = out or _preview(cfg, token, ad["id"], fmt or "feed")
    if len(_cache) >= MAX_CACHED:
        _cache.clear()
    _cache[key] = (time.time(), out)
    return out
