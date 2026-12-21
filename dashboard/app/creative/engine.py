"""The Creative tab's numbers for any picked dates: each creative's metrics
in each account + stage (Top Funnel: each campaign), the quadrant it falls
in, the fatigue flag and the per-group lines.

Every ratio is a sum divided by a sum at the level shown, never an average
of ratios. Rules (config.json -> creative):

  Sales account (and Top Funnel campaigns with no ATC / LPV / video-views
  goal): judged on ROAS against the fixed stage benchmark.
    eligible = spend >= 2 x the stage's CPA for the window, or >= 3 purchases
  Top Funnel ATC / LPV / video-views campaigns: judged on cost per result
  against the campaign's own average for the window (lower is better), and
  an optional ceiling per campaign.
    eligible = >= 20 results, or spend >= 20 x the campaign's cost per result
  Not judged: Learning (first ad launched < 72 h before the window ends) and
  Not enough data (fails the gate).
  X split = median spend of the eligible creatives in the group.
  Winner (high spend, on target) / Scale (low spend, on target) /
  Bleeding (high spend, off target: Refresh when within reach or fatigued,
  else Cut) / Retire (low spend, off target).
  Hard rule: spend >= 3 x the group's cost per purchase (or per result) with
  none -> Retire, whatever else.
  Fatigue: frequency >= 2.5 and (hook rate or CTR down >= 20%, or CPA /
  cost per result up >= 25%) against the comparison period.
"""

from __future__ import annotations

import datetime as dt
import statistics

SUMS = ("spend", "imp", "link", "out", "pur", "val", "atc", "ic", "lpv", "v3s", "thru",
        "p25", "p50", "p75", "p95", "p100", "plays", "watch")
RESULT_OF = {"atc": "atc", "lpv": "lpv", "thruplay": "thru"}
QUADS = ("Winner", "Scale", "Bleeding", "Retire", "Learning", "Not enough data")


def _div(a, b):
    return a / b if b else None


def derive(s: dict, goal: str | None = None) -> dict:
    """Ratios from summed bases."""
    res = s.get(RESULT_OF.get(goal or "", ""), 0) if goal else None
    return {
        "roas": _div(s["val"], s["spend"]),
        "cpa": _div(s["spend"], s["pur"]),
        "aov": _div(s["val"], s["pur"]),
        "ctr": _div(s["link"], s["imp"]),
        "cpm": _div(s["spend"] * 1000, s["imp"]),
        "cvr": _div(s["pur"], s["link"]),
        "cpatc": _div(s["spend"], s["atc"]),
        "cplpv": _div(s["spend"], s["lpv"]),
        "cpthru": _div(s["spend"], s["thru"]),
        "hook": _div(s["v3s"], s["imp"]),
        "hold": _div(s["thru"], s["v3s"]),
        "avg_watch": _div(s["watch"], s["plays"]),
        "results": res,
        "cpr": _div(s["spend"], res) if goal else None,
    }


def _zero() -> dict:
    return {k: 0.0 for k in SUMS}


def _add(a: dict, cols: dict, i: int) -> None:
    for k in SUMS:
        a[k] += cols[k][i] or 0


def _changed(cur, prev):
    return None if cur is None or not prev else cur / prev - 1


def _pctile(values: list[float], v: float) -> int:
    """0-100: share of values at or below v."""
    if not values:
        return 0
    return round(100 * sum(1 for x in values if x <= v) / len(values))


def view(page: dict, cur_days: list[str], prev_days: list[str] | None, group_by: str = "creative",
         cfg: dict | None = None) -> dict:
    """Everything the Overview needs for these days. cfg: config.json ->
    creative (the page carries a copy as page["settings"])."""
    ccfg = cfg or page["settings"]
    g = ccfg["gates"]
    ads = page["ads"]
    cols = page["rows"]
    dates = page["dates"]
    units = page["units"]
    cur_set = {dates.index(d) for d in cur_days if d in dates}
    cur_order = sorted(cur_set)
    pos = {di: n for n, di in enumerate(cur_order)}
    prev_set = {dates.index(d) for d in prev_days or [] if d in dates}
    item_of = (lambda a: a["ckey"]) if group_by != "ad" else (lambda a: a["id"])

    # sums per (item, unit) and per ad, current and comparison
    cur: dict[tuple, dict] = {}
    prev: dict[tuple, dict] = {}
    ad_spend: dict[tuple, dict[int, float]] = {}
    daily: dict[tuple, dict[str, list[float]]] = {}
    for i, di in enumerate(cols["d"]):
        inc, inp = di in cur_set, di in prev_set
        if not (inc or inp):
            continue
        a = ads[cols["a"][i]]
        key = (item_of(a), a["unit"])
        box = cur if inc else prev
        if key not in box:
            box[key] = _zero()
        _add(box[key], cols, i)
        if inc:
            dy = daily.get(key)
            if dy is None:
                dy = daily[key] = {k: [0.0] * len(cur_order) for k in ("spend", "val", "pur", "res")}
            n = pos[di]
            dy["spend"][n] += cols["spend"][i] or 0
            dy["val"][n] += cols["val"][i] or 0
            dy["pur"][n] += cols["pur"][i] or 0
            goal = units.get(a["unit"], {}).get("goal") if units else None
            if goal:
                dy["res"][n] += cols[RESULT_OF[goal]][i] or 0
            ad_spend.setdefault(key, {})
            ad_spend[key][cols["a"][i]] = ad_spend[key].get(cols["a"][i], 0) + (cols["spend"][i] or 0)

    unit_cur: dict[str, dict] = {}
    for (item, unit), s in cur.items():
        u = unit_cur.setdefault(unit, _zero())
        for k in SUMS:
            u[k] += s[k]
    unit_prev: dict[str, dict] = {}
    for (item, unit), s in prev.items():
        u = unit_prev.setdefault(unit, _zero())
        for k in SUMS:
            u[k] += s[k]

    end = max(cur_days) if cur_days else page["as_of"]
    end_ts = dt.datetime.fromisoformat(end + "T23:59:59+05:30")
    reach7 = (page.get("reach") or {}).get("7") or {}
    by_ad_items: dict[tuple, list[int]] = {}
    for idx, a in enumerate(ads):
        by_ad_items.setdefault((item_of(a), a["unit"]), []).append(idx)

    items = []
    for key, s in cur.items():
        if s["spend"] <= 0 and s["imp"] <= 0:
            continue
        item, unit = key
        u = units[unit]
        goal = u.get("goal")
        m = derive(s, goal)
        p = prev.get(key)
        pm = derive(p, goal) if p else None
        idxs = by_ad_items.get(key, [])
        created = [ads[i]["created"] for i in idxs if ads[i].get("created")]
        launch = min(created) if created else None
        learning = False
        if launch:
            try:
                age_h = (end_ts - dt.datetime.fromisoformat(launch)).total_seconds() / 3600
                learning = age_h < g["learning_hours"]
            except ValueError:
                pass
        # frequency: the creative's biggest-spend ad, over the last 7 days
        spend_by_ad = ad_spend.get(key, {})
        top_ad = max(spend_by_ad, key=spend_by_ad.get) if spend_by_ad else None
        rc = reach7.get(str(top_ad)) if top_ad is not None else None
        freq = rc[1] / rc[0] if rc and rc[0] else None
        items.append({
            "key": item, "unit": unit, "s": s, "m": m, "pm": pm, "launch": launch,
            "learning": learning, "freq": freq, "ads": [ads[i]["id"] for i in idxs if i in spend_by_ad],
            "top_ad": ads[top_ad]["id"] if top_ad is not None else None,
            "daily": daily.get(key), "ps": p,
        })

    # group lines, gates and quadrants
    fcfg = ccfg["fatigue"]
    unit_out = {}
    for unit, us in unit_cur.items():
        u = units[unit]
        goal = u.get("goal")
        mine = [it for it in items if it["unit"] == unit]
        um = derive(us, goal)
        if goal:
            line = um["cpr"]
            ceiling = (ccfg.get("tf_ceilings") or {}).get(u.get("campaign_id") or "")
            per = line
        else:
            line = ccfg["benchmarks_roas"].get(u["stage"], ccfg["benchmarks_roas"].get("TOF"))
            ceiling = None
            per = um["cpa"]
        for it in mine:
            s, m = it["s"], it["m"]
            if goal:
                res = m["results"] or 0
                it["eligible"] = res >= g["tf_min_results"] or (per is not None and s["spend"] >= g["tf_spend_x_cpr"] * per)
                it["hard"] = per is not None and res == 0 and s["spend"] >= g["hard_rule_x"] * per
            else:
                it["eligible"] = s["pur"] >= g["sales_min_purchases"] or (per is not None and s["spend"] >= g["sales_spend_x_cpa"] * per)
                it["hard"] = per is not None and s["pur"] == 0 and s["spend"] >= g["hard_rule_x"] * per
            # fatigue
            reasons = []
            if it["freq"] is not None and it["freq"] >= fcfg["frequency"] and it["pm"]:
                pm = it["pm"]
                for k, lab in (("hook", "hook rate"), ("ctr", "CTR")):
                    ch = _changed(m[k], pm[k])
                    if ch is not None and ch <= -fcfg["rate_drop"]:
                        reasons.append(f"{lab} down {abs(ch) * 100:.0f}%")
                ck = "cpr" if goal else "cpa"
                ch = _changed(m[ck], pm[ck])
                if ch is not None and ch >= fcfg["cost_rise"]:
                    reasons.append(f"{'cost per result' if goal else 'CPA'} up {ch * 100:.0f}%")
            it["fatigue"] = reasons
        elig = [it for it in mine if it["eligible"] and not it["learning"]]
        split = statistics.median([it["s"]["spend"] for it in elig]) if elig else None
        for it in mine:
            m = it["m"]
            if goal:
                val = m["cpr"]
                on_target = val is not None and line is not None and val <= line and (ceiling is None or val <= ceiling)
                near = val is not None and line is not None and val <= g["refresh_tf_share"] * line
            else:
                val = m["roas"] or 0
                on_target = val >= line
                near = val >= g["refresh_sales_share"] * line
            it["value"] = val
            sub = None
            if it["hard"]:
                q = "Retire"
            elif it["learning"]:
                q = "Learning"
            elif not it["eligible"] or split is None:
                q = "Not enough data"
            else:
                high = it["s"]["spend"] >= split
                if on_target:
                    q = "Winner" if high else "Scale"
                elif high:
                    q = "Bleeding"
                    sub = "Refresh" if (near or it["fatigue"]) else "Cut"
                else:
                    q = "Retire"
            it["quadrant"], it["sub"] = q, sub
        # hook score among eligible video creatives in the group
        vids = [it for it in elig if it["m"]["hook"] is not None and it["s"]["v3s"] > 0]
        hooks = [it["m"]["hook"] for it in vids]
        for it in mine:
            it["hook_score"] = _pctile(hooks, it["m"]["hook"]) if it in vids else None
        spends = sorted((it["s"]["spend"] for it in mine), reverse=True)
        total = sum(spends)
        counts = {q: sum(1 for it in mine if it["quadrant"] == q) for q in QUADS}
        unit_out[unit] = {
            **u, "key": unit, "metric": "cpr" if goal else "roas", "line": line, "ceiling": ceiling,
            "split": split, "per": per, "totals": us, "m": um,
            "pm": derive(unit_prev[unit], goal) if unit in unit_prev else None,
            "gate": (f">= {g['tf_min_results']} results or spend >= {g['tf_spend_x_cpr']:g} x cost per result"
                     if goal else f">= {g['sales_min_purchases']} purchases or spend >= {g['sales_spend_x_cpa']:g} x stage CPA"),
            "counts": counts, "n": len(mine), "ungated": counts["Not enough data"],
            "top3_share": _div(sum(spends[:3]), total), "bleeding": sum(it["s"]["spend"] for it in mine if it["quadrant"] == "Bleeding"),
        }
    prev_only = [{"key": k[0], "unit": k[1], "s": ps, "top_ad": None} for k, ps in prev.items() if k not in cur]
    return {"units": unit_out, "items": items, "group_by": group_by, "prev_only": prev_only,
            "cur_days": sorted(cur_days), "prev_days": sorted(prev_days or [])}


def format_table(page: dict, v: dict, account: str) -> list[dict]:
    """Overall / Image / Video / Carousel / Catalogue for one account."""
    fmt_of = {c: x.get("format") or "Unknown" for c, x in page["creatives"].items()}
    ad_fmt = {a["id"]: fmt_of.get(a["ckey"], "Unknown") for a in page["ads"]}
    rows: dict[str, dict] = {}
    prows: dict[str, dict] = {}
    # Top Funnel: each goal's result and cost only from that goal's campaigns
    goal_rows: dict[str, dict] = {}

    def _goal_add(name: str, unit: str, s: dict | None, side: str) -> None:
        g = (v["units"].get(unit) or page["units"].get(unit) or {}).get("goal")
        if not g or not s:
            return
        box = goal_rows.setdefault(name, {}).setdefault(g, {"spend": 0.0, "res": 0.0, "pspend": 0.0, "pres": 0.0})
        box["pspend" if side == "p" else "spend"] += s["spend"]
        box["pres" if side == "p" else "res"] += s[RESULT_OF[g]]
    seen: dict[str, set] = {}
    seen_ads: dict[str, set] = {}
    for it in v["items"]:
        if v["units"][it["unit"]]["account"] != account:
            continue
        f = ad_fmt.get(it["top_ad"], "Unknown") if v["group_by"] == "ad" else fmt_of.get(it["key"], "Unknown")
        for name in ("Overall", f):
            r = rows.setdefault(name, _zero())
            for k in SUMS:
                r[k] += it["s"][k]
            if it.get("ps"):
                pr = prows.setdefault(name, _zero())
                for k in SUMS:
                    pr[k] += it["ps"][k]
            seen.setdefault(name, set()).add(it["key"])
            seen_ads.setdefault(name, set()).update(it["ads"])
            _goal_add(name, it["unit"], it["s"], "c")
            _goal_add(name, it["unit"], it.get("ps"), "p")
    ads_by_id = {a["id"]: a for a in page["ads"]}
    for it in v.get("prev_only") or []:
        if v["units"].get(it["unit"], page["units"].get(it["unit"], {})).get("account") != account:
            continue
        if v["group_by"] == "ad":
            f = fmt_of.get((ads_by_id.get(it["key"]) or {}).get("ckey"), "Unknown")
        else:
            f = fmt_of.get(it["key"], "Unknown")
        for name in ("Overall", f):
            pr = prows.setdefault(name, _zero())
            for k in SUMS:
                pr[k] += it["s"][k]
            _goal_add(name, it["unit"], it["s"], "p")
    total = rows.get("Overall", {}).get("spend") or 0
    order = ["Overall", "Image", "Video", "Carousel", "Catalogue", "Unknown"]
    return [{"format": f, "creatives": len(seen[f]), "ads": len(seen_ads[f]), "s": rows[f], "m": derive(rows[f]),
             "pm": derive(prows[f]) if f in prows else None, "ps": prows.get(f),
             "goals": {g: {"spend": b["spend"], "results": b["res"], "cpr": _div(b["spend"], b["res"]),
                           "prev_cpr": _div(b["pspend"], b["pres"]), "prev_results": b["pres"]}
                       for g, b in goal_rows.get(f, {}).items()},
             "share": _div(rows[f]["spend"], total)} for f in order if f in rows]
