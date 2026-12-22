"""The Elemental sub-tab: which creative elements (tags) go with better
results, from the same view the Overview uses (engine.view).

Only judged creatives count (they pass the gate and are not Learning), one
account at a time, Image and Video apart. Every metric is a sum divided by a
sum over the creatives with the tag.

Stages differ a lot in return, so a tag that happens to run mostly in BOF
would look good for no reason of its own. Each tag is therefore compared with
what its own mix of stages (Top Funnel: campaigns) should give:

  vs line = actual / expected, above 1 is better, where expected uses each
            group's line: the fixed stage benchmark for ROAS, else that
            group's own average over the creatives shown here. Cost metrics
            are turned round so above 1 is always better.
  score   = vs line, as 0-100 of the best tag in the card. Only tags with
            at least `min_creatives` judged creatives are scored.
"""

from __future__ import annotations

from itertools import combinations

from . import tags as T
from .engine import SUMS, _div, _zero

# metric: (numerator, denominator, higher is better, Top Funnel goal it belongs to)
METRICS = {
    "roas": ("val", "spend", True, None),
    "cpa": ("spend", "pur", False, None),
    "cvr": ("pur", "link", True, None),
    "cpatc": ("spend", "atc", False, "atc"),
    "cplpv": ("spend", "lpv", False, "lpv"),
    "cpthru": ("spend", "thru", False, "thruplay"),
    "ctr": ("link", "imp", True, None),
    "hook": ("v3s", "imp", True, None),
    "hold": ("thru", "v3s", True, None),
    "thrurate": ("thru", "imp", True, None),
}
VIDEO_ONLY = ("hook", "hold", "thrurate", "cpthru")
SALES = ("roas", "cpa", "cvr", "cpatc", "ctr", "hook", "hold", "thrurate")
TOP_FUNNEL = ("cpatc", "cplpv", "cpthru", "ctr", "hook", "hold", "thrurate")
CURVE = ("p25", "p50", "p75", "p95", "p100")
EMPTY = ("Length not known",)


def metrics_for(role: str, media: str) -> list[str]:
    return [m for m in (TOP_FUNNEL if role == "top_funnel" else SALES) if media == "Video" or m not in VIDEO_ONLY]


def default_metric(role: str, media: str, section: dict) -> str:
    m = section.get("metric", "main")
    ok = metrics_for(role, media)
    return m if m in ok else ok[0]


def pool(page: dict, view: dict, account: str, unit: str, media: str, metric: str) -> list[dict]:
    """The judged creatives this question is about. On Top Funnel a cost
    metric takes only its own goal's campaigns."""
    role = page["accounts"][account]["role"]
    goal = METRICS[metric][3]
    out = []
    for it in view["items"]:
        u = view["units"][it["unit"]]
        if u["account"] != account or (unit != "all" and it["unit"] != unit):
            continue
        if role == "top_funnel" and goal and u.get("goal") != goal:
            continue
        fmt = (page["creatives"].get(it["key"]) or {}).get("format")
        if (fmt == "Video") != (media == "Video") or fmt in ("Catalogue", "Unknown", None):
            continue
        if it["eligible"] and not it["learning"]:
            out.append(it)
    return out


def lines(items: list[dict], view: dict, metric: str) -> dict[str, float | None]:
    """Each group's line for this metric."""
    num, den, _, _ = METRICS[metric]
    if metric == "roas":
        return {it["unit"]: view["units"][it["unit"]]["line"] if view["units"][it["unit"]]["metric"] == "roas" else None for it in items}
    s: dict[str, list[float]] = {}
    for it in items:
        b = s.setdefault(it["unit"], [0.0, 0.0])
        b[0] += it["s"][num]
        b[1] += it["s"][den]
    return {u: _div(a, b) for u, (a, b) in s.items()}


def measure(items: list[dict], line: dict, metric: str) -> dict:
    num, den, higher, _ = METRICS[metric]
    a = b = exp = pa = pb = 0.0
    for it in items:
        n, d = it["s"][num], it["s"][den]
        a += n
        b += d
        exp += d * (line.get(it["unit"]) or 0)
        if it.get("ps"):
            pa += it["ps"][num]
            pb += it["ps"][den]
    index = _div(a, exp) if higher else (_div(exp, a) if a else None)
    return {"value": _div(a, b), "prev": _div(pa, pb), "index": index}


def _row(label: str, items: list[dict], line: dict, metric: str, total: float) -> dict:
    spend = sum(it["s"]["spend"] for it in items)
    ads = set()
    for it in items:
        ads.update(it["ads"])
    return {"value": label, "creatives": len({it["key"] for it in items}), "ads": len(ads), "spend": spend,
            "share": _div(spend, total), **{("metric" if k == "value" else k): v for k, v in measure(items, line, metric).items()},
            "items": [[it["key"], it["unit"]] for it in sorted(items, key=lambda x: -x["s"]["spend"])]}


def card(dim: str, items: list[dict], tg: dict, line: dict, metric: str, least: int) -> dict:
    groups: dict[str, list[dict]] = {}
    known: dict[str, bool] = {}
    for it in items:
        t = (tg.get(it["key"]) or {}).get(dim) or {"value": T.PENDING}
        groups.setdefault(t["value"], []).append(it)
        known[t["value"]] = known.get(t["value"], False) or T.known(t)
    total = sum(it["s"]["spend"] for it in items)
    rows = [{**_row(v, xs, line, metric, total), "known": known[v]} for v, xs in groups.items()]
    judged = [r for r in rows if r["known"] and r["creatives"] >= least and r["index"] is not None]
    best = max((r["index"] for r in judged), default=None)
    for r in rows:
        ok = r in judged
        r["score"] = round(100 * r["index"] / best) if ok and best else None
        r["verdict"] = None if not ok else "Winner" if round(r["index"], 2) >= 1 else "Underperforming"
    rows.sort(key=lambda r: (not r["known"], r["score"] is None, -(r["score"] or 0), -r["spend"]))
    return {"dim": dim, "rows": rows, "tagged_share": _div(sum(r["spend"] for r in rows if r["known"]), total)}


def combos(items: list[dict], tg: dict, dims: list[str], line: dict, metric: str, least: int, top: int = 10) -> dict:
    """The best 2- and 3-tag combinations by vs line (only those at or above
    it), over their pooled, so spend-weighted, sums. A 3-tag combination made of the very same
    creatives as one of its pairs adds nothing and is left out."""
    have = []
    for it in items:
        row = tg.get(it["key"]) or {}
        have.append([(d, row[d]["value"]) for d in dims if T.known(row.get(d))])
    out = {}
    pairs: dict[tuple, frozenset] = {}
    total = sum(it["s"]["spend"] for it in items)
    for size in (2, 3):
        found: dict[tuple, list[int]] = {}
        for i, tagset in enumerate(have):
            for combo in combinations(tagset, size):
                found.setdefault(combo, []).append(i)
        rows, seen = [], set()
        for combo, idx in found.items():
            keys = {items[i]["key"] for i in idx}
            if len(keys) < least:
                continue
            members = frozenset(idx)
            if size == 2:
                pairs[combo] = members
            elif any(pairs.get(p) == members for p in combinations(combo, 2)):
                continue
            r = _row("", [items[i] for i in idx], line, metric, total)
            if r["index"] is None or round(r["index"], 2) < 1:
                continue
            r["tags"] = [{"dim": d, "value": v} for d, v in combo]
            r["_m"] = members
            rows.append(r)
        rows.sort(key=lambda r: (-r["index"], -r["spend"]))
        keep = []
        for r in rows:  # the same creatives under another name for the same thing: show once
            m = r.pop("_m")
            if m in seen or len(keep) >= top:
                continue
            seen.add(m)
            r.pop("value")
            keep.append(r)
        out[str(size)] = keep
    return out


def _curve(items: list[dict]) -> list[float | None]:
    s = _zero()
    for it in items:
        for k in SUMS:
            s[k] += it["s"][k]
    return [_div(s[k], s["plays"]) for k in CURVE]


def retention(items: list[dict], tg: dict, least: int) -> dict:
    """How far people watch: the share of video starts that reach 25, 50,
    75, 95 and 100% of the video."""
    by: dict[str, list[dict]] = {}
    for it in items:
        t = (tg.get(it["key"]) or {}).get("structure")
        if T.known(t):
            by.setdefault(t["value"], []).append(it)
    curves = [{"label": v, "creatives": len({x["key"] for x in xs}), "points": _curve(xs)}
              for v, xs in by.items() if len({x["key"] for x in xs}) >= least]
    per: dict[str, list[dict]] = {}
    for it in items:
        per.setdefault(it["key"], []).append(it)
    top = sorted(per.items(), key=lambda kv: -sum(x["s"]["spend"] for x in kv[1]))[:6]
    return {"all": _curve(items), "structures": sorted(curves, key=lambda c: -c["creatives"]),
            "creatives": [{"key": k, "points": _curve(xs)} for k, xs in top]}


def compute(page: dict, view: dict, tg: dict, ccfg: dict, account: str, unit: str = "all", media: str = "Video",
            section: str = "mix", metric: str | None = None) -> dict:
    t = ccfg["tags"]
    sec = t["sections"][section]
    role = page["accounts"][account]["role"]
    if sec.get("video_only"):
        media = "Video"
    if metric not in metrics_for(role, media):
        metric = default_metric(role, media, sec)
    items = pool(page, view, account, unit, media, metric)
    line = lines(items, view, metric)
    least = t["min_creatives"]
    dims = [d for d in sec["dims"] if media == "Video" or (d != "length" and not (t["dimensions"].get(d) or {}).get("video_only"))]
    everything = [it for it in view["items"] if view["units"][it["unit"]]["account"] == account and (unit == "all" or it["unit"] == unit)
                  and ((page["creatives"].get(it["key"]) or {}).get("format") == "Video") == (media == "Video")]
    spend = sum(it["s"]["spend"] for it in items)
    combo_dims = [d for d in t["combo_dims"] if media == "Video" or not t["dimensions"][d].get("video_only")]
    return {
        "account": account, "unit": unit, "media": media, "section": section, "metric": metric,
        "metrics": metrics_for(role, media), "higher": METRICS[metric][2],
        "cards": [card(d, items, tg, line, metric, least) for d in dims],
        "combos": combos(items, tg, combo_dims, line, metric, least),
        "retention": retention(items, tg, least) if section == "retention" else None,
        "overall": measure(items, line, metric),
        "judged": len({it["key"] for it in items}), "creatives": len({it["key"] for it in everything}),
        "spend": spend, "spend_share": _div(spend, sum(it["s"]["spend"] for it in everything)),
        "min_creatives": least,
    }
