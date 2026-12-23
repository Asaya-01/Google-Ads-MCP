"""The Launch Decay sub-tab: how long creatives keep working after launch, how
many launches turn into Winners, and what to pause or refresh now.

One line = a creative in one stage (Top Funnel: one campaign), as on the
other sub-tabs. Its launch is the first day it spent there; creatives already
running when the kept history starts are left out, because their real start
is not in the data.

  Decay      the first day, from day 8 on, whose 3-day average (sum / sum) is
             20% worse than the creative's own first 7 days. Cost metrics are
             turned round, so "worse" always means worse. A creative needs
             enough results in its first 7 days to have a start worth
             comparing with, and the average is widened (up to 7 days) until
             as many results would be expected in it: one quiet day on a small
             budget is not decay. "Stage fell too" = the whole stage dropped as
             much between the same dates (the end of a sale, for example), so
             the creative itself may not be tired.
  Survival   share not yet decayed by day N, counting creatives that stopped
             or have not reached day N only for the days they ran
             (Kaplan-Meier), so young creatives do not flatter it.
  Cohorts    creatives by launch week: of those that ever had enough data to
             judge, the share that were Winner or Scale over the 7 days
             ending on day 7 / 14 / 21 / 30.
  Velocity   launched per week -> had enough data -> were ever a Winner.
  Cut list   from the picked dates' quadrants, only creatives that spent on
             the last two days of the data. Advice only: nothing is changed
             in Meta.
"""

from __future__ import annotations

import datetime as dt

from .elemental import METRICS, VIDEO_ONLY
from .engine import SUMS, _div, view

SALES = ("roas", "cpa", "cpatc", "ctr", "hook")
TOP_FUNNEL = ("cpatc", "cplpv", "cpthru", "ctr", "hook")
FIRST, SMOOTH, DROP = 7, 3, 0.2
CURVE_DAYS = 45
MARKS = (7, 14, 21, 30)
# results the first 7 days need before they are a fair start: the metric's
# rarer side (purchases for ROAS and CPA, clicks for CTR ...)
LEAST = {"pur": 5, "atc": 20, "lpv": 50, "thru": 100, "link": 50, "v3s": 100}
RARE = {"roas": "pur", "cpa": "pur", "cpatc": "atc", "cplpv": "lpv", "cpthru": "thru", "ctr": "link", "hook": "v3s"}
WINDOWS = (30, 60, 90)


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def launches(page: dict) -> dict[tuple, dict]:
    """{(creative, unit): {"first", "last", "days": {date index: sums}}} for
    every line whose start is inside the kept history."""
    ads, cols, dates = page["ads"], page["rows"], page["dates"]
    out: dict[tuple, dict] = {}
    for i, di in enumerate(cols["d"]):
        if not cols["spend"][i]:
            continue
        a = ads[cols["a"][i]]
        x = out.setdefault((a["ckey"], a["unit"]), {"days": {}, "created": None})
        if a.get("created") and (x["created"] is None or a["created"] < x["created"]):
            x["created"] = a["created"]
        s = x["days"].setdefault(di, dict.fromkeys(SUMS, 0.0))
        for k in SUMS:
            s[k] += cols[k][i] or 0
    keep = {}
    for key, x in out.items():
        x["first"], x["last"] = min(x["days"]), max(x["days"])
        # made before the history starts, or (Meta gave no date) running from its first week
        old = x["created"][:10] < dates[0] if x["created"] else x["first"] < FIRST
        if not old:
            keep[key] = x
    return keep


def _sum(days: dict[int, dict], lo: int, hi: int, k: str) -> float:
    return sum(days[i][k] for i in range(lo, hi + 1) if i in days)


def perf(days: dict[int, dict], lo: int, hi: int, metric: str) -> float | None:
    """The metric over date indexes lo..hi as "higher is better"."""
    num, den, higher, _ = METRICS[metric]
    a, b = _sum(days, lo, hi, num), _sum(days, lo, hi, den)
    return _div(a, b) if higher else _div(b, a)


def decay_of(x: dict, metric: str, unit_days: dict[int, dict], offsets: list[int]) -> dict | None:
    """One line's decay, or None when its first 7 days are too thin.
    offsets: the calendar day number of each date index (gaps in the history
    must not shorten a creative's age)."""
    start = offsets[x["first"]]
    idx = [i for i in range(x["first"], x["last"] + 1)]
    early = [i for i in idx if offsets[i] - start < FIRST]
    if _sum(x["days"], early[0], early[-1], RARE[metric]) < LEAST[RARE[metric]]:
        return None
    base = perf(x["days"], early[0], early[-1], metric)
    if not base:
        return None
    # how much delivery it takes, at the start's own rate, to expect `least` results
    size, least = "imp" if METRICS[metric][1] == "imp" else "spend", LEAST[RARE[metric]]
    rate = _sum(x["days"], early[0], early[-1], RARE[metric]) / (_sum(x["days"], early[0], early[-1], size) or 1)
    out = {"base": base, "day": None, "stage_too": False, "seen": offsets[x["last"]] - start + 1}
    for i in idx:
        age = offsets[i] - start + 1
        if age <= FIRST or i not in x["days"]:
            continue
        lo = None
        for span in range(SMOOTH, FIRST + 1):
            j = next(j for j in range(x["first"], i + 1) if offsets[i] - offsets[j] < span)
            if rate * _sum(x["days"], j, i, size) >= least:
                lo = j
                break
        if lo is None:  # too little delivery to tell a drop from luck
            continue
        now = perf(x["days"], lo, i, metric)
        if now is not None and now <= (1 - DROP) * base:
            u0, u1 = perf(unit_days, early[0], early[-1], metric), perf(unit_days, lo, i, metric)
            # as the metric itself moves: a cost goes up when it gets worse
            change = now / base - 1 if METRICS[metric][2] else (base / now - 1 if now else None)
            out.update(day=age, change=change, stage_too=bool(u0 and u1 is not None and u1 <= (1 - DROP) * u0))
            break
    return out


def survival(rows: list[dict], upto: int = CURVE_DAYS) -> list[float]:
    """Kaplan-Meier: share not yet decayed at the end of day 1..upto."""
    s, out = 1.0, []
    for day in range(1, upto + 1):
        at_risk = sum(1 for r in rows if (r["day"] or r["seen"]) >= day)
        hit = sum(1 for r in rows if r["day"] == day)
        if at_risk:
            s *= 1 - hit / at_risk
        out.append(s)
    return out


def metrics_for(role: str) -> tuple[str, ...]:
    return TOP_FUNNEL if role == "top_funnel" else SALES


def _raw(v: float | None, metric: str) -> float | None:
    return v if METRICS[metric][2] or v is None else _div(1, v)


def compute(page: dict, account: str, unit: str = "all", metric: str | None = None, window: int = 90) -> dict:
    """The decay half of the tab, for launches of the last `window` days."""
    role = page["accounts"][account]["role"]
    ok = metrics_for(role)
    metric = metric if metric in ok else ok[0]
    dates = page["dates"]
    offsets = [(_d(d) - _d(dates[0])).days for d in dates]
    goal = METRICS[metric][3]
    unit_days: dict[str, dict[int, dict]] = {}
    cols, ads = page["rows"], page["ads"]
    for i, di in enumerate(cols["d"]):
        s = unit_days.setdefault(ads[cols["a"][i]]["unit"], {}).setdefault(di, dict.fromkeys(SUMS, 0.0))
        for k in SUMS:
            s[k] += cols[k][i] or 0
    since = offsets[-1] - window
    pool = []
    for (ckey, u), x in launches(page).items():
        U = page["units"][u]
        if U["account"] != account or (unit != "all" and u != unit) or offsets[x["first"]] <= since:
            continue
        if role == "top_funnel" and goal and U.get("goal") != goal:
            continue
        if metric in VIDEO_ONLY and (page["creatives"].get(ckey) or {}).get("format") != "Video":
            continue
        pool.append((ckey, u, x))
    rows = []
    for ckey, u, x in pool:
        r = decay_of(x, metric, unit_days[u], offsets)
        if r:
            spend = sum(s["spend"] for s in x["days"].values())
            rows.append({"key": ckey, "unit": u, "launch": dates[x["first"]], "spend": spend,
                         "running": x["last"] >= len(dates) - 2, **{**r, "base": _raw(r["base"], metric)}})
    rows.sort(key=lambda r: -r["spend"])
    judged = {(r["key"], r["unit"]) for r in rows}
    num, den, higher, _ = METRICS[metric]
    curve = []
    for day in range(1, CURVE_DAYS + 1):
        a = b = 0.0
        n = 0
        for ckey, u, x in pool:
            if (ckey, u) not in judged:
                continue
            start = offsets[x["first"]]
            for i, s in x["days"].items():
                if offsets[i] - start + 1 == day:
                    a += s[num]
                    b += s[den]
                    n += 1
        curve.append({"day": day, "value": _div(a, b), "creatives": n})
    surv = survival(rows)
    half = next((i + 1 for i, s in enumerate(surv) if s <= 0.5), None)
    decayed = [r for r in rows if r["day"]]
    longest = max((r["seen"] for r in rows), default=0)
    return {
        "metric": metric, "metrics": list(ok), "window": window, "windows": list(WINDOWS), "higher": higher,
        "launched": len(pool), "judged": len(rows), "decayed": len(decayed),
        "stage_too": sum(1 for r in decayed if r["stage_too"]),
        "half_day": half, "still": {str(m): surv[m - 1] for m in MARKS if m <= longest},
        "curve": curve, "survival": surv[: min(CURVE_DAYS, longest)], "rows": rows[:200],
        "history": [dates[0], dates[-1], len(dates), offsets[-1] + 1],
        "first_days": FIRST, "drop": DROP, "least": {"n": LEAST[RARE[metric]], "of": RARE[metric]},
    }


def quadrant_days(page: dict, ccfg: dict) -> dict[tuple, dict[int, str]]:
    """{(creative, unit): {date index: its quadrant over the 7 days ending
    there}} for each launched line's marks and, for "ever judged / ever a
    Winner", every seventh day after launch. Judged with today's settings."""
    dates, cols = page["dates"], page["rows"]
    index = {d: i for i, d in enumerate(dates)}
    by_day: dict[int, list[int]] = {}
    for i, di in enumerate(cols["d"]):
        by_day.setdefault(di, []).append(i)
    ends: dict[int, list[tuple]] = {}
    for key, x in launches(page).items():
        age = 1
        while True:
            end = (_d(dates[x["first"]]) + dt.timedelta(days=age - 1)).isoformat()
            if end > dates[-1] or age > max(MARKS):
                break
            if end in index and (age in MARKS or age % 7 == 0):
                ends.setdefault(index[end], []).append(key)
            age += 1
    out: dict[tuple, dict[int, str]] = {}
    for end, keys in ends.items():
        days = [d for d in dates[max(0, end - 6): end + 1] if (_d(dates[end]) - _d(d)).days < 7]
        pick = [i for d in days for i in by_day.get(index[d], [])]
        part = {**page, "rows": {k: [v[i] for i in pick] for k, v in cols.items()}}
        got = {(it["key"], it["unit"]): it["quadrant"] for it in view(part, days, None, "creative", ccfg)["items"]}
        for key in keys:
            out.setdefault(key, {})[end] = got.get(key, "Stopped")
    return out


def cohorts(page: dict, quads: dict[tuple, dict[int, str]], account: str, unit: str = "all") -> list[dict]:
    """One row per launch week (Monday to Sunday), newest first."""
    dates = page["dates"]
    index = {d: i for i, d in enumerate(dates)}
    weeks: dict[str, list] = {}
    for key, x in launches(page).items():
        U = page["units"][key[1]]
        if U["account"] != account or (unit != "all" and key[1] != unit):
            continue
        day = _d(dates[x["first"]])
        weeks.setdefault((day - dt.timedelta(days=day.weekday())).isoformat(), []).append((key, day))
    out = []
    for week, xs in sorted(weeks.items(), reverse=True):
        q = {key: quads.get(key, {}) for key, _ in xs}
        judged = [(k, d) for k, d in xs if any(v in ("Winner", "Scale", "Bleeding", "Retire") for v in q[k].values())]
        marks = {}
        for m in MARKS:
            old = [(k, index.get((d + dt.timedelta(days=m - 1)).isoformat())) for k, d in judged]
            old = [(k, e) for k, e in old if e is not None and e in q[k]]
            good = sum(1 for k, e in old if q[k][e] in ("Winner", "Scale"))
            marks[str(m)] = {"of": len(old), "good": good, "share": _div(good, len(old)),
                             "open": len(old) < len(judged)}  # some have not reached that day yet
        out.append({"week": week, "to": (_d(week) + dt.timedelta(days=6)).isoformat(), "launched": len(xs),
                    "partial": week < dates[0] or (_d(week) + dt.timedelta(days=6)).isoformat() > dates[-1],
                    "eligible": len(judged), "winners": sum(1 for k, _ in judged if "Winner" in q[k].values()),
                    "good": sum(1 for k, _ in judged if {"Winner", "Scale"} & set(q[k].values())), "marks": marks})
    return out


ACTIONS = ("Pause", "Refresh hook", "Iterate visual", "Move budget here")


def cut_list(page: dict, v: dict, account: str, unit: str = "all") -> dict:
    """What to do now with each creative still spending, from the picked
    dates' quadrants and fatigue flags."""
    ads, cols = page["ads"], page["rows"]
    last = max(len(page["dates"]) - 2, 0)
    alive = {(ads[a]["ckey"], ads[a]["unit"]) for d, a, s in zip(cols["d"], cols["a"], cols["spend"]) if d >= last and s}
    rows, stopped = [], 0
    for it in v["items"]:
        U = v["units"][it["unit"]]
        if U["account"] != account or (unit != "all" and it["unit"] != unit):
            continue
        q, sub, tired = it["quadrant"], it["sub"], it["fatigue"]
        if q in ("Learning", "Not enough data") or (q == "Winner" and not tired):
            continue
        if (it["key"], it["unit"]) not in alive:
            stopped += 1
            continue
        goal = U["metric"] == "cpr"
        what = "cost per result" if goal else "ROAS"
        video = (page["creatives"].get(it["key"]) or {}).get("format") == "Video"
        weak_hook = video and (any(r.startswith("hook") for r in tired) or (it["hook_score"] is not None and it["hook_score"] < 40))
        if q == "Retire" or (q == "Bleeding" and sub == "Cut"):
            action = "Pause"
            why = (f"Spent with no {'result' if goal else 'purchase'} at all" if it["hard"]
                   else f"{what} is well off its line" if q == "Bleeding" else f"{what} is off its line on low spend")
        elif q == "Scale" and not tired:
            action, why = "Move budget here", f"{what} is on target with less spend than its peers"
        else:
            action = "Refresh hook" if weak_hook else "Iterate visual"
            why = f"{what} is just off its line" if q == "Bleeding" else "Still on target, but tiring"
            if weak_hook and not any(r.startswith("hook") for r in tired):
                why += "; its hook rate is in the bottom 40% of its group"
        rows.append({"key": it["key"], "unit": it["unit"], "action": action, "why": why, "fatigue": tired,
                     "spend": it["s"]["spend"], "value": it["value"], "line": U["line"], "metric": U["metric"]})
    rows.sort(key=lambda r: (ACTIONS.index(r["action"]), -r["spend"]))
    return {"rows": rows, "stopped": stopped,
            "totals": {a: {"n": sum(1 for r in rows if r["action"] == a),
                           "spend": sum(r["spend"] for r in rows if r["action"] == a)} for a in ACTIONS}}
