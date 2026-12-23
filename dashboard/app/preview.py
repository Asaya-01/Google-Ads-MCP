"""Builds a self-contained HTML preview from saved inputs, with no cloud access.

The inputs directory holds one JSON file per key that refresh.collect()
returns (orders_daily.json, sessions.json, meta.json, ...). Write one with
`python -m app.refresh --dump-inputs DIR`, then:

  python -m app.preview --inputs DIR --d1 2026-10-28 --out preview.html

The preview embeds the page snapshots, so it opens straight from disk. It
contains real business numbers: keep it out of the repository.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib

from . import settings
from .pages import build_all

KEYS = [
    "orders_daily",
    "order_attribution",
    "products",
    "order_slabs",
    "shopify_sales",
    "phase_calendar",
    "funnel",
    "google_ads",
    "google_campaigns",
    "checks",
    "orders_hourly",
    "sessions",
    "landing",
    "meta",
    "catalog",
    "region",
    "region_notes",
    "unavailable",
]


def load_inputs(directory: str, d1: str, history_days: int) -> dict:
    root = pathlib.Path(directory)
    data = {"d1": d1, "funnel_start": "2026-04-30", "unavailable": {}}
    for key in KEYS:
        path = root / f"{key}.json"
        if path.exists():
            data[key] = json.loads(path.read_text(encoding="utf-8"))
    data["history_start"] = (
        dt.date.fromisoformat(d1) - dt.timedelta(days=history_days)
    ).isoformat()
    return data


def creative_views(page: dict) -> dict:
    """The Creative tab's views for the preview (the live dashboard asks the
    web service): the last 7, 14 and 30 days of the data, each against the
    same number of days before, grouped by creative and by ad. Keys match
    static/creative.js (group|cur days|prev days)."""
    from .creative import engine

    out = {}
    dates = page.get("dates") or []
    for n in (7, 14, 30):
        cur = dates[-n:]
        prev = dates[-2 * n:-n]
        for group in ("creative", "ad"):
            v = engine.view(page, cur, prev, group)
            v["formats"] = {a: engine.format_table(page, v, a) for a in page["accounts"]}
            out[f"{group}|{','.join(cur)}|{','.join(prev)}"] = v
    return out


def creative_extra(page: dict, views: dict, aud: dict | None, index: dict | None, ledger: dict | None = None) -> dict:
    """The tags and the Elemental, Audience and Launch Decay answers for the
    preview's windows: every account, all stages, each section's own metric.
    ledger: the competitors' ads (creative/competitors/ledger.json)."""
    from .creative import audience, competitors, decay, elemental, tags

    cfg = settings.config()
    ccfg = cfg["creative"]
    tg = tags.merged(page, index, None, cfg, ccfg)
    out = {"creative_elemental": {}, "creative_audience": {}, "creative_tags": {
        "dims": {d: {"label": x["label"], "values": tags.allowed(d, cfg, ccfg), "edit": False, "video_only": bool(x.get("video_only"))} for d, x in ccfg["tags"]["dimensions"].items()},
        "sections": {k: x["label"] for k, x in ccfg["tags"]["sections"].items()},
        "tags": {k: {d: [t["value"], t["source"], t["confidence"]] for d, t in row.items()} for k, row in tg.items()},
        "evidence": {}, "na": None}}
    packed = audience.pack(aud) if aud else None
    out["creative_competitors"] = competitors.view(ledger, ccfg)
    quads = decay.quadrant_days(page, ccfg)
    out["creative_decay"] = {}
    for key, v in views.items():
        group, cur, prev = key.split("|")
        if group != "creative":
            continue
        for a in page["accounts"]:
            for media in ("Video", "Image"):
                for sec in ccfg["tags"]["sections"]:
                    out["creative_elemental"][f"{a}|{media}|{sec}|{cur}"] = elemental.compute(page, v, tg, ccfg, a, media=media, section=sec)
            out["creative_decay"][f"{a}|{cur}"] = {**decay.compute(page, a), "cohorts": decay.cohorts(page, quads, a),
                                                   "cut": decay.cut_list(page, v, a)}
            if packed:
                out["creative_audience"][f"{a}|{cur}"] = audience.compute(packed, page, ccfg, a, cur.split(","), prev.split(",") if prev else [])
    return out


def render(
    pages: dict, status: dict, out: str, census: dict | None = None, extra: dict | None = None
) -> None:
    fragment = settings.app_fragment()
    payload = {
        "config": {
            "brand": settings.config()["brand"],
            "tabs": [
                {"id": t["id"], "label": t["label"]}
                for t in settings.enabled_tabs()
                if not t.get("feature") or t["id"] in pages
            ],
        },
        "status": status,
        "pages": pages,
    }
    if census is not None:
        payload["census"] = census
    payload.update(extra or {})
    blob = json.dumps(payload, separators=(",", ":"), default=str).replace(
        "</", "<\\/"
    )
    script = f"<script>window.__DASH__ = {blob};</script>\n"
    # The data must exist before the dashboard script runs.
    marker = '<script src="https://cdnjs.cloudflare.com'
    pathlib.Path(out).write_text(
        fragment.replace(marker, script + marker, 1), encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--inputs", required=True)
    parser.add_argument("--d1", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--census", help="a retention census JSON file to embed"
    )
    parser.add_argument(
        "--days", help="a days page JSON file to use instead of the built one"
    )
    parser.add_argument(
        "--live", help="a live page JSON file (app.live output) to embed"
    )
    parser.add_argument(
        "--creative",
        help="a pages/creative.json (python -m app.creative.job --rebuild) to embed",
    )
    args = parser.parse_args(argv)
    cfg = settings.config()
    data = load_inputs(args.inputs, args.d1, cfg["refresh"]["history_days"])
    pages, ctx = build_all(
        data, cfg, [t["id"] for t in settings.enabled_tabs() if not t.get("feature")]
    )
    if "d1" in pages:
        pages["d1"]["commentary"] = data.get("commentary") or {
            "text": None,
            "na": "Commentary is written by Claude during the scheduled refresh",
        }
    now = dt.datetime.now(
        dt.timezone(dt.timedelta(hours=5, minutes=30))
    ).isoformat(timespec="seconds")
    for page in pages.values():
        page["generated_at"] = now
    status = {
        "d1": args.d1,
        "checks": data.get("checks", []),
        "missing": {},
        "unavailable": data.get("unavailable", {}),
        "complete": True,
        "unclassified_google_ids": ctx.unclassified_google_rows(),
    }
    if args.days:
        pages["days"] = json.loads(
            pathlib.Path(args.days).read_text(encoding="utf-8")
        )
    if args.live:
        pages["live"] = json.loads(
            pathlib.Path(args.live).read_text(encoding="utf-8")
        )
    census = None
    if args.census:
        census = json.loads(
            pathlib.Path(args.census).read_text(encoding="utf-8")
        )
        pages["retention"] = {
            "title": "Retention",
            "as_of": args.d1,
            "generated_at": now,
            "checks": census.get("checks", []),
            "stats": census.get("stats", {}),
        }
    extra = {}
    if args.creative:
        cpage = json.loads(pathlib.Path(args.creative).read_text(encoding="utf-8"))
        extra["creative_views"] = creative_views(cpage)

        def beside(name):  # the Creative job writes them next to each other
            p = pathlib.Path(args.creative).parent / name
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

        extra.update(creative_extra(cpage, extra["creative_views"], beside("creative_audience.json"),
                                    beside("../cache/creative/enrich.json"),
                                    beside("../creative/competitors/ledger.json")))
        pages["creative"] = {k: v for k, v in cpage.items() if k not in ("rows", "reach")}
    render(pages, status, args.out, census, extra)
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
