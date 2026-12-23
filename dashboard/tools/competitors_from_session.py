"""Collects the ads_library_search answers of a Claude Code session into one
file for the Creative tab's Competitor sync, exactly as Meta's connector
returned them (nothing is retyped by a model).

  python tools/competitors_from_session.py OUT.json [--hours 6] [--dir ~/.claude/projects]

It reads the session transcripts (sub-agents included) of the last --hours,
keeps each followed page's newest answer per status, and writes
  {"source": "connector", "synced_at", "pages": {page id: {"ACTIVE": {"total", "ads": [...]}, "INACTIVE": ...,
                         "themes": {term: {"total", "ads"}}}}}
The file holds competitors' ads: keep it out of git.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import time

TOOL = "ads_library_search"
ROOT = pathlib.Path(__file__).resolve().parent.parent


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content or [] if isinstance(b, dict))


def answers(lines) -> list[dict]:
    """[{at, page_id, status, total, ads}] from one transcript's lines."""
    calls: dict[str, dict] = {}
    out = []
    for line in lines:
        if TOOL not in line and "tool_result" not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        content = (rec.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and str(b.get("name", "")).endswith(TOOL):
                calls[b["id"]] = b.get("input") or {}
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                q = calls[b["tool_use_id"]]
                pages, status = q.get("page_ids") or [], str(q.get("ad_active_status") or "ALL").upper()
                if len(pages) != 1 or status not in ("ACTIVE", "INACTIVE"):
                    continue
                try:
                    res = json.loads(_text(b.get("content")))["results"]
                    res = json.loads(res) if isinstance(res, str) else res
                    ads = res["ads"]
                except (ValueError, KeyError, TypeError):
                    continue
                out.append({"at": rec.get("timestamp") or "", "page_id": str(pages[0]), "status": status,
                            "term": q.get("search_terms"), "total": res.get("estimated_total_count"), "ads": ads, "limit": q.get("limit") or 25})
    return out


def collect(found: list[dict], followed: set[str]) -> dict | None:
    pages: dict[str, dict] = {}
    # the newest answer wins; a wider one beats a small test call of the same run
    for a in sorted(found, key=lambda a: (a["limit"], a["at"])):
        if a["page_id"] in followed:
            page, got = pages.setdefault(a["page_id"], {}), {"total": a["total"], "ads": a["ads"]}
            if a["term"]:
                page.setdefault("themes", {})[a["term"]] = got
            else:
                page[a["status"]] = got
    if not pages:
        return None
    at = max(a["at"] for a in found if a["page_id"] in followed)
    return {"source": "connector", "synced_at": at or dt.datetime.now(dt.timezone.utc).isoformat(), "pages": pages}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out")
    ap.add_argument("--hours", type=float, default=6)
    ap.add_argument("--dir", default="~/.claude/projects")
    a = ap.parse_args()
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    followed = {c["page_id"] for c in cfg["creative"]["competitors"]}
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=a.hours)
    found = []
    for f in pathlib.Path(a.dir).expanduser().rglob("*.jsonl"):
        if f.stat().st_mtime < time.time() - a.hours * 3600:
            continue
        with f.open(encoding="utf-8") as fh:
            found += [x for x in answers(fh) if x["at"] >= since.strftime("%Y-%m-%dT%H:%M:%S")]
    doc = collect(found, followed)
    if doc is None:
        print("No Ad Library answers for the followed pages were found in this session.")
        return 1
    pathlib.Path(a.out).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    for c in cfg["creative"]["competitors"]:
        p = doc["pages"].get(c["page_id"])
        print(f"{c['brand']}: " + (", ".join(f"{k.lower()} {len(p[k]['ads'])} of {p[k]['total']}" for k in ("ACTIVE", "INACTIVE") if k in p) + f", {sum(t["term"] in p.get("themes", {}) for t in cfg["creative"]["competitor_themes"])} of {len(cfg['creative']['competitor_themes'])} themes" if p else "MISSING"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
