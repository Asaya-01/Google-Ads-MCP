"""The Audience sub-tab: age, gender, placement and device, per account, one
stage or campaign, or one creative.

Meta gives each breakdown on its own (age and device cannot be crossed), so
they are four separate cuts of the same spend. The job keeps the last
creative.breakdown_days days; this file packs them into
pages/creative_audience.json (columns, like pages/creative.json) and sums any
picked days.

  score = a segment's return as 0-100 of the best segment's (for a cost: the
          best cost as a share of this one). Only segments with at least
          creative.audience_min_results results are scored, so a handful of
          purchases never sets the scale.
"""

from __future__ import annotations

import datetime as dt
from array import array

from .elemental import METRICS
from .engine import _div

PAGE = "pages/creative_audience.json"
COLS = {"spend": "spend", "imp": "impressions", "link": "link_clicks", "pur": "purchases", "val": "value", "atc": "atc",
        "lpv": "lpv", "v3s": "v3s", "thru": "thruplays"}
RESULT = {"roas": "pur", "cpa": "pur", "cpatc": "atc", "cplpv": "lpv", "cpthru": "thru"}
SALES = ("roas", "cpa", "cpatc", "ctr")
TOP_FUNNEL = ("cpatc", "cplpv", "cpthru", "ctr")


def build(days: dict[str, dict[str, list]], ad_ids: list[str]) -> dict:
    """days: {dimension: {date: rows}}; ad_ids: the ads of pages/creative.json
    (Reach and Amazon ads are not among them, so they drop out here too)."""
    at = {a: i for i, a in enumerate(ad_ids)}
    dims = {}
    for dim, by_day in days.items():
        dates = sorted(by_day)
        segs: dict[str, int] = {}
        cols: dict[str, list] = {k: [] for k in ("d", "a", "g", *COLS)}
        for di, d in enumerate(dates):
            for r in by_day[d]:
                ai = at.get(r.get("ad_id"))
                if ai is None or not (r.get("spend") or r.get("impressions")):
                    continue
                cols["d"].append(di)
                cols["a"].append(ai)
                cols["g"].append(segs.setdefault(r["segment"], len(segs)))
                for k, src in COLS.items():
                    v = r.get(src) or 0
                    cols[k].append(round(v, 2) if k in ("spend", "val") else int(v))
        dims[dim] = {"dates": dates, "segments": list(segs), "rows": cols}
    return {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "ads": ad_ids, "dims": dims}


def pack(aud: dict) -> dict:
    """The page as typed arrays: a tenth of the memory of plain lists."""
    for d in aud["dims"].values():
        d["rows"] = {k: v if isinstance(v, array) else array("d" if k in ("spend", "val") else "q", v) for k, v in d["rows"].items()}
    return aud


def metrics_for(role: str) -> list[str]:
    return list(TOP_FUNNEL if role == "top_funnel" else SALES)


def _measure(s: dict, metric: str) -> float | None:
    num, den, _, _ = METRICS[metric]
    return _div(s[num], s[den])


def compute(aud: dict, page: dict, ccfg: dict, account: str, cur_days: list[str], prev_days: list[str] | None = None,
            unit: str = "all", metric: str | None = None, ckey: str | None = None) -> dict:
    role = page["accounts"][account]["role"]
    ok = metrics_for(role)
    metric = metric if metric in ok else ok[0]
    goal = METRICS[metric][3] if role == "top_funnel" else None
    higher = METRICS[metric][2]
    by_id = {a["id"]: a for a in page["ads"]}

    def wanted(ad_id: str) -> bool:
        a = by_id.get(ad_id)
        if not a or a["account"] != account or (unit != "all" and a["unit"] != unit) or (ckey and a["ckey"] != ckey):
            return False
        return not goal or a.get("goal") == goal

    keep = {i for i, a in enumerate(aud["ads"]) if wanted(a)}
    # what the same ads spent on the same days, to show how much Meta's breakdown covers
    page_at = {d: i for i, d in enumerate(page["dates"])}
    cur_set, prev_set = set(cur_days), set(prev_days or [])
    out = {}
    for dim, box in aud["dims"].items():
        dates = box["dates"]
        cur = {i for i, d in enumerate(dates) if d in cur_set}
        # a comparison is only fair when every one of its days is here
        prev_ok = bool(prev_set) and prev_set <= set(dates)
        prev = {i for i, d in enumerate(dates) if d in prev_set} if prev_ok else set()
        sums: dict[int, dict] = {}
        psums: dict[int, dict] = {}
        r = box["rows"]
        for i, a in enumerate(r["a"]):
            if a not in keep:
                continue
            side = sums if r["d"][i] in cur else psums if r["d"][i] in prev else None
            if side is None:
                continue
            s = side.setdefault(r["g"][i], {k: 0.0 for k in COLS})
            for k in COLS:
                s[k] += r[k][i]
        total = {k: sum(s[k] for s in sums.values()) for k in COLS}
        avg = _measure(total, metric)
        rows = []
        for g, s in sums.items():
            m = _measure(s, metric)
            results = s[RESULT[metric]] if metric in RESULT else s["link"]
            rows.append({"segment": box["segments"][g], "spend": s["spend"], "share": _div(s["spend"], total["spend"]), "imp": s["imp"],
                         "pur": s["pur"], "val": s["val"], "results": results, "metric": m,
                         "prev": _measure(psums[g], metric) if g in psums else None,
                         "enough": results >= ccfg["audience_min_results"] and m is not None})
        scored = [x["metric"] for x in rows if x["enough"]]
        best = (max(scored) if higher else min(scored)) if scored else None
        for x in rows:
            x["score"] = None if not x["enough"] or not best else round(100 * (x["metric"] / best if higher else best / x["metric"]))
        rows.sort(key=lambda x: -x["spend"])
        covered = [dates[i] for i in sorted(cur)]
        idx = {page_at[d] for d in covered if d in page_at}
        pr, ads = page.get("rows"), page["ads"]
        base = None
        if pr and idx:
            good = [wanted(a["id"]) for a in ads]
            base = sum(sp or 0 for d, a, sp in zip(pr["d"], pr["a"], pr["spend"]) if d in idx and good[a])
        out[dim] = {"rows": rows, "average": avg, "spend": total["spend"], "days": len(covered), "days_asked": len(cur_days),
                    "first": covered[0] if covered else None, "last": covered[-1] if covered else None,
                    "compared": prev_ok, "coverage": _div(total["spend"], base) if base else None}
    return {"account": account, "unit": unit, "metric": metric, "metrics": ok, "higher": higher, "ckey": ckey, "dims": out,
            "min_results": ccfg["audience_min_results"]}
