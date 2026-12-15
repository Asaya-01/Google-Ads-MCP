"""Live "Today" tab: what is happening right now, without touching D-1.

A Cloud Run job runs every 15 minutes through the day and writes
pages/live.json. D-1 stays the verified source of truth; nothing here feeds it.

What each source can give, honestly:
  - Shopify orders and sessions: the API, so near real time.
  - Meta and Google Ads: the platforms' own APIs; their reporting usually
    trails real time by 15 to 60 minutes and purchases attribute late, so
    today's ROAS is partial.
  - GoKwik checkout funnel: only as fresh as the bot's load into BigQuery
    (its age is shown on screen). Rates are compared, not counts, because the
    load is a snapshot.

Comparisons: today so far against the same time yesterday, and against the
median of recent same-weekday days of the same phase (sale with sale, BAU
with BAU), so "up 20%" never means "a sale day against a quiet one".

Usage:
  python -m app.live            # normal scheduled run
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import statistics
import sys
from zoneinfo import ZoneInfo

from . import alerts, bq, features, google_ads, meta, rules, secrets, settings, sheets
from .shopify import Shopify
from .store import default_store

IST = ZoneInfo("Asia/Kolkata")
KEYS = ("orders", "gmv", "sessions", "atc")


# ------------------------------------------------------------------ helpers


def ratio(a, b):
    return rules.ratio(a, b)


def delta(value, base):
    """value / base - 1, or None when either is unknown or base is zero."""
    if value is None or base in (None, 0):
        return None
    return value / base - 1


def cum_at(hourly: list[float], t: float) -> float:
    """Running total of 24 hourly values at time t (hours since midnight),
    spreading the current hour evenly."""
    if t >= 24:
        return float(sum(hourly))
    h = int(t)
    return float(sum(hourly[:h]) + (t - h) * hourly[h])


def order_hours(
    orders: list[dict], day: str, exclude_regex: str
) -> tuple[list[int], list[float]]:
    """Hourly order count and GMV for one IST day from API orders, using the
    same valid-order rule as D-1 (not test, not cancelled, not a sample or
    influencer order)."""
    rx = re.compile(exclude_regex)
    counts, gmv = [0] * 24, [0.0] * 24
    for o in orders:
        if o["test"] or o["cancelled"] or rx.search(o["name"].upper()):
            continue
        at = dt.datetime.fromisoformat(o["created_at"].replace("Z", "+00:00"))
        at = at.astimezone(IST)
        if at.date().isoformat() != day:
            continue
        counts[at.hour] += 1
        gmv[at.hour] += o["total"]
    return counts, gmv


def metrics_at(arrays: dict, t: float) -> dict:
    """Everything the tiles show for one day at time t."""
    m = {k: cum_at(arrays[k], t) for k in KEYS}
    m["aov"] = ratio(m["gmv"], m["orders"])
    m["cvr"] = ratio(m["orders"], m["sessions"])
    m["atc_rate"] = ratio(m["atc"], m["sessions"])
    return m


def typical_at(days: list[dict], t: float) -> dict:
    """Median of each metric across baseline days, each read at time t."""
    per = [metrics_at(d, t) for d in days]
    out = {}
    for k in (*KEYS, "aov", "cvr", "atc_rate"):
        vals = [p[k] for p in per if p[k] is not None]
        out[k] = statistics.median(vals) if vals else None
    return out


def pick_typical(
    today: dt.date,
    phases: dict[str, str],
    phase: str | None,
    have: list[str],
    lcfg: dict,
) -> tuple[list[str], str, bool]:
    """Recent same-weekday days to call typical: the same phase as today when
    there are enough, else the same weekday regardless (flagged as mixed)."""
    same_wd = sorted(
        (
            d
            for d in have
            if d < today.isoformat()
            and dt.date.fromisoformat(d).weekday() == today.weekday()
        ),
        reverse=True,
    )
    if phase:
        same = [d for d in same_wd if phases.get(d) == phase]
        if len(same) >= lcfg["min_typical_days"]:
            return same[: lcfg["typical_days"]], phase, False
    return same_wd[: lcfg["typical_days"]], phase or "unknown", True


def live_regime(
    today_hours: list[float],
    base: dict,
    phases: dict[str, str],
    now: dt.datetime,
    cfg: dict,
) -> tuple[float | None, str | None]:
    """Read today's regime from the last three complete hours of orders against
    the same hours on recent BAU days: a sale goes live in the evening, and
    orders jump several times over at that moment. Returns (ratio, regime)
    where regime is "sale", "bau" or None when it cannot tell."""
    h = now.hour
    if h < 3:
        return None, None
    lo = h - 3
    bau = [d for d in base if phases.get(d) == "bau"]
    if len(bau) < 3:
        return None, None
    ref = statistics.median(sum(base[d]["orders"][lo:h]) for d in bau)
    recent = sum(today_hours[lo:h])
    if ref < 5:
        return None, None
    ratio = recent / ref
    on = cfg["hourly"]["on_ratio"]
    if ratio >= on and recent >= 20:
        return ratio, "sale"
    if ratio <= cfg["hourly"]["off_ratio"] - 0.1:
        return ratio, "bau"
    return ratio, None


def estimate_other_spend(
    days: dict,
    assumed: str | None,
    gmv_now: float | None,
    t: float,
    cfg: dict,
    targets: dict | None = None,
    today: str | None = None,
) -> dict:
    """Today's spend so far on the channels that have no live source.

    The sheets are filled in with a lag, so yesterday's number is usually not
    there yet; the basis is the most recent filled days of the same kind (sale
    with sale, BAU with BAU), falling back to any kind when there are too few.
      per_hour: CRM sends go out through the day, so a typical day's spend x
                the share of the day gone (hours so far / 24).
      per_gmv : affiliate cost follows sales, so its share of GMV on those
                days x today's GMV so far.
      target_per_hour: today's target spend in the media plan's Target vs
                Achieved sheet x the share of the day gone (CRM = flow +
                broadcast, affiliates, Reddit); without a target for today,
                the channel's `<channel>_fallback` method (Reddit: per_hour on
                the days since `reddit_history_from`).
    `targets` is {channel: {date: target spend}}.
    Returns {channel: {"value", "basis", "dates"}} and a "total"."""
    mcfg = cfg["manual_spends"]["live_estimate"]
    n = mcfg["basis_days"]
    out: dict = {"affiliate": None, "crm": None, "reddit": None, "total": None}
    if not days or not days.get("dates"):
        return out
    dates, phase = days["dates"], days.get("phase") or []

    def pick(field: str, need_gmv: bool = False, since: str | None = None):
        rows = [
            i
            for i in range(len(dates))
            if days["values"][field][i] is not None
            and (not need_gmv or days["values"]["gmv"][i])
            and (not since or dates[i] >= since)
        ]
        same = [i for i in rows if assumed and phase[i] == assumed]
        use = same if len(same) >= 3 else rows
        kind = assumed if use is same and assumed else "any kind of"
        use = use[-n:]
        return use, kind

    parts = []
    share_of_day = min(t, 24) / 24
    for ch, field, how in (
        ("affiliate", "affiliate_spend", mcfg["affiliate"]),
        ("crm", "crm_spend", mcfg["crm"]),
        ("reddit", "reddit_spend", mcfg.get("reddit", "per_hour")),
    ):
        if how == "target_per_hour":
            plan = ((targets or {}).get(ch) or {}).get(today) if today else None
            if plan is not None:
                out[ch] = {
                    "value": plan * share_of_day,
                    "basis": f"today's target of Rs {plan:,.0f} in the Target vs "
                    f"Achieved sheet x {min(t, 24):.1f}/24 of the day",
                    "dates": [today],
                    "target": plan,
                }
                parts.append(out[ch]["value"])
                continue
            how = mcfg.get(f"{ch}_fallback", "per_hour")
        if field not in days["values"]:
            continue
        use, kind = pick(
            field,
            need_gmv=how == "per_gmv",
            since=mcfg.get("reddit_history_from") if ch == "reddit" else None,
        )
        if len(use) < 2:
            continue
        span = f"{dates[use[0]]} to {dates[use[-1]]}"
        label = {"bau": "BAU", "sale": "sale"}.get(kind, kind)
        if how == "per_gmv":
            gmv = sum(days["values"]["gmv"][i] for i in use)
            share = sum(days["values"][field][i] for i in use) / gmv
            if gmv_now is None:
                continue
            value = share * gmv_now
            basis = (
                f"{share * 100:.1f}% of GMV, from {len(use)} {label} days "
                f"({span}), x today's GMV so far"
            )
        else:
            daily = statistics.median(days["values"][field][i] for i in use)
            value = daily * min(t, 24) / 24
            basis = (
                f"a typical {label} day's Rs {daily:,.0f} (median of "
                f"{len(use)} days, {span}) x {min(t, 24):.1f}/24 of the day"
            )
        out[ch] = {
            "value": value,
            "basis": basis,
            "dates": [dates[i] for i in use],
        }
        parts.append(value)
    # Reddit is a small, newer source: the total does not wait for it
    if out["affiliate"] and out["crm"]:
        out["total"] = sum(
            (out[c] or {}).get("value", 0.0)
            for c in ("affiliate", "crm", "reddit")
        )
    return out


def spend_targets(plan: dict, reddit_fallback: dict | None = None) -> dict:
    """{channel: {date: target spend}} for the channels with no live source,
    from the plan page ({date: {block: [target spend, target GMV]}})."""
    out: dict = {"crm": {}, "affiliate": {}, "reddit": dict(reddit_fallback or {})}
    for d, blocks in (plan.get("days") or {}).items():
        def sp(b):
            v = (blocks or {}).get(b)
            return v[0] if isinstance(v, list) and v and v[0] is not None else None
        crm = [x for x in (sp("crm_flow"), sp("crm_broadcast")) if x is not None]
        if crm:
            out["crm"][d] = float(sum(crm))
        if sp("affiliate") is not None:
            out["affiliate"][d] = float(sp("affiliate"))
        if sp("reddit") is not None:
            out["reddit"][d] = float(sp("reddit"))
    return out


def report_perf_sessions(
    rows: list[dict], day: str, aware: set, known: set, cfg: dict
) -> int:
    """Perf. sessions as the team's sheet and the D-1 tab count them: a UTM
    source on the team's list, with a UTM campaign, not awareness or social."""
    from .pages.common import _report_source

    allowed = {x.lower() for x in cfg["sessions"]["report_perf_sources"]}
    n = 0
    for r in rows:
        kind, _ = rules.session_kind(
            r["utm_source"], r["utm_campaign"], aware, known, cfg["sessions"], day
        )
        if (
            kind == "perf"
            and (r.get("utm_campaign") or "").strip()
            and _report_source(r.get("utm_source"), allowed)
        ):
            n += r["sessions"]
    return n


def snap_at(snaps: dict, day: str, t: float, slack: float = 0.6):
    """The value saved on `day` at the latest run no later than hour `t` (and
    no more than `slack` hours before it), or None."""
    best = None
    for h, v in snaps.get(day) or []:
        if h <= t + 0.02 and t - h <= slack and (best is None or h > best[0]):
            best = (h, v)
    return None if best is None else best[1]


def plan_actual_day(actuals: dict | None, day: str) -> dict | None:
    """The day's actual Performance spend and Total sales as the team typed
    them into the media plan's Target vs Achieved tab ("Shopify" block, the
    all-channel row), or None when the day is not filled in yet. A day counts
    as filled once its Total sales, its total spend and the Meta and Google
    spends are all above zero: the sheet is filled channel by channel the
    next day, and a half-filled row would give a wrong ROAS."""
    row = (actuals or {}).get(day) or {}
    store, meta, google = row.get("store") or [None, None], row.get("meta") or [None], row.get("google") or [None]
    spend, gmv = store[0], store[1]
    if not (spend and gmv and spend > 0 and gmv > 0 and (meta[0] or 0) > 0 and (google[0] or 0) > 0):
        return None
    return {"spend": spend, "gmv": gmv, "roas": gmv / spend}


def curve(hourly: list[float], upto: int | None) -> list[float | None]:
    """Running total at the end of each hour; None after hour `upto`."""
    out, run = [], 0.0
    for h in range(24):
        run += hourly[h]
        out.append(round(run, 2) if upto is None or h <= upto else None)
    return out


def median_curve(days: list[dict], key: str) -> list[float | None]:
    if not days:
        return [None] * 24
    cs = [curve(d[key], None) for d in days]
    return [round(statistics.median(c[h] for c in cs), 2) for h in range(24)]


# --------------------------------------------------------------------- ads


KINDS = ("perf", "awareness", "social")


def _kind(name: str, cid, scfg: dict, aware_ids: set[str]) -> str:
    """The campaign type, as on the other tabs: Reach is social; a Google
    campaign on the awareness list (by id) or any campaign named awareness is
    awareness; the rest is performance."""
    if rules.is_social_name(name, scfg):
        return "social"
    if cid is not None and str(cid) in aware_ids:
        return "awareness"
    return rules.campaign_kind(name, scfg)


def _ad_totals(
    rows: list[dict],
    cfg: dict,
    value_key: str,
    count_key: str,
    aware_ids: set[str] | None = None,
):
    """Spend, Awareness-free ("Perf") spend and value, totals per campaign
    type over every campaign, and a campaign table."""
    scfg = cfg["sessions"]
    aware_ids = aware_ids or set()
    camps: dict[str, dict] = {}
    for r in rows:
        name = r.get("campaign_name") or "(unnamed)"
        kind = _kind(name, r.get("campaign_id"), scfg, aware_ids)
        c = camps.setdefault(
            name,
            {
                "campaign": name,
                "kind": kind,
                "awareness": kind == "awareness",
                "spend": 0.0,
                "value": 0.0,
                "results": 0.0,
                "clicks": 0,
                "impressions": 0,
            },
        )
        c["spend"] += r.get("spend") or 0
        c["value"] += r.get(value_key) or 0
        c["results"] += r.get(count_key) or 0
        c["clicks"] += r.get("clicks") or 0
        c["impressions"] += r.get("impressions") or 0
    table = sorted(camps.values(), key=lambda c: -c["spend"])
    perf = [c for c in table if c["kind"] == "perf"]
    out = {
        "spend": sum(c["spend"] for c in table),
        "perf_spend": sum(c["spend"] for c in perf),
        "perf_value": sum(c["value"] for c in perf),
        "results": sum(c["results"] for c in perf),
    }
    out["roas"] = ratio(out["perf_value"], out["perf_spend"])
    out["by_kind"] = {
        k: {
            f: sum(c[f] for c in table if c["kind"] == k)
            for f in ("spend", "value", "clicks", "impressions")
        }
        for k in KINDS
    }
    for c in table:
        c["roas"] = (
            ratio(c["value"], c["spend"]) if c["kind"] == "perf" else None
        )
    return out, table


def meta_spend_only(blk: dict, reason: str) -> None:
    """Rows from the spend-only fallback carry no purchase value: blank every
    value, result and ROAS so nothing reads as a real zero."""
    for w in ("today", "yesterday"):
        d = blk.get(w)
        if d:
            d["perf_value"] = d["roas"] = d["results"] = None
            for k in d["by_kind"].values():
                k["value"] = None
    for c in blk.get("campaigns") or []:
        c["value"] = c["roas"] = c["results"] = None
    blk["value_na"] = reason


def google_not_serving(srv: dict | None, now: dt.datetime) -> str | None:
    """Why Google Ads is not running, when none of its enabled campaigns is
    serving (google_ads.serving), else None. The account budget in force
    (start <= now < end, in the account's time zone, IST) decides the cause
    where it can be read."""
    if not srv or not srv.get("enabled") or srv.get("serving"):
        return None
    st = ", ".join(f"{n} {k.lower()}" for k, n in sorted(srv["by_status"].items()) if k != "ENDED")
    why = f"none of the {srv['enabled']} enabled campaigns is serving ({st})"
    bud = srv.get("budget")
    if bud is not None:
        stamp = now.strftime("%Y-%m-%d %H:%M:%S")
        cur = [b for b in bud.get("budgets") or [] if (b.get("start") or "") <= stamp < (b.get("end") or "9999")]
        if not cur:
            end = bud.get("ends")
            when = dt.datetime.strptime(end[:16], "%Y-%m-%d %H:%M").strftime("%-d %b %H:%M") if end and end != "9999" else None
            why = f"the account budget {'ended ' + when if when else 'is not in force'} and no new one is approved; " + why
        elif any(b.get("limit") and b["served"] >= b["limit"] for b in cur):
            why = "the account budget is used up; " + why
    return "Google Ads is not running: " + why + ". Add or raise the account budget in Google Ads (Billing → Account budget)."


def ads_block(
    rows: list[dict] | None,
    today: str,
    yesterday: str,
    cfg: dict,
    value_key: str,
    count_key: str,
    reason: str | None,
    aware_ids: set[str] | None = None,
    not_serving: str | None = None,
    pending: str | None = None,
) -> dict:
    """Today and yesterday by campaign. No rows for today: when the platform
    says it is not running at all (`not_serving`), today is a true zero, with
    the alert; when it says it is serving but has not reported yet
    (`pending`), today counts as zero so far, flagged as an estimate, so the
    spend total and ROAS still add up; with neither (status unknown) today is
    not available."""
    if rows is None:
        return {"na": reason or "not available"}
    t, table = _ad_totals(
        [r for r in rows if r["date"] == today],
        cfg,
        value_key,
        count_key,
        aware_ids,
    )
    y, _ = _ad_totals(
        [r for r in rows if r["date"] == yesterday],
        cfg,
        value_key,
        count_key,
        aware_ids,
    )
    has_today = any(r["date"] == today for r in rows)
    has_yday = any(r["date"] == yesterday for r in rows)
    alert = wait = None
    if not has_today and not_serving:
        has_today, alert = True, not_serving
    elif not has_today and pending:
        has_today, wait = True, pending
    return {
        **({"alert": alert} if alert else {}),
        **({"pending": wait} if wait else {}),
        "today": t if has_today else None,
        "yesterday": y if has_yday else None,
        "spend_pct_of_yesterday": (
            ratio(t["spend"], y["spend"]) if has_today and has_yday else None
        ),
        "campaigns": table[:15],
        "na": None if has_today else "no spend reported for today yet",
    }


# --------------------------------------------------------------------- page


def build(inp: dict, cfg: dict, now: dt.datetime) -> dict:
    """The live page from collected inputs. Pure: no network, no clock."""
    lcfg = cfg["live"]
    today = now.date().isoformat()
    yesterday = (now.date() - dt.timedelta(days=1)).isoformat()
    t = now.hour + now.minute / 60 + now.second / 3600
    base = inp["base"]  # {date: {orders, gmv, sessions, atc}}
    unavailable = dict(inp.get("unavailable") or {})
    notes: list[str] = []

    phases = inp.get("phases") or {}
    phases_eff = inp.get("phases_eff") or phases
    overrides = cfg.get("phases", {}).get("overrides") or {}
    assumed = overrides.get(today) or (
        phases_eff.get(yesterday) or phases.get(yesterday)
    )
    regime_note = None
    if inp.get("today") is not None and today not in overrides:
        lr, regime = live_regime(
            inp["today"]["orders"], base, phases, now, cfg["phases"]
        )
        if regime == "sale" and assumed != "sale":
            assumed = "sale"
            regime_note = (
                f"Orders over the last 3 hours are {lr:.1f}x a normal BAU "
                "day at this time, so a sale looks to have gone live: today is "
                "being compared with sale days."
            )
        elif regime == "bau" and assumed == "sale":
            assumed = "bau"
            regime_note = (
                f"Orders over the last 3 hours are back to {lr:.1f}x normal, "
                "so the sale looks to be over: today is being compared with "
                "BAU days."
            )
    typ_dates, typ_phase, mixed = pick_typical(
        now.date(), phases, assumed, list(base), lcfg
    )
    weekday = now.strftime("%A")
    if regime_note:
        notes.append(regime_note)
    elif assumed:
        why = (
            "set in config.json" if today in overrides else "same as yesterday"
        )
        notes.append(
            f"Today is being treated as a {assumed} day ({why}). If that is "
            "wrong, set today in phases.overrides in config.json; the "
            "typical-day comparison then uses the right kind of day."
        )
    if mixed:
        notes.append(
            f"Fewer than {lcfg['min_typical_days']} recent {weekday}s were "
            f"{assumed or 'of a known phase'} days, so the typical {weekday} "
            "mixes sale and BAU days. Read it with care."
        )
    for key, reason in (inp.get("notes") or {}).items():
        notes.append(reason)

    # -- shopify: tiles and curves ---------------------------------------
    shopify = None
    today_arr = inp.get("today")
    if today_arr is not None:
        if not today_arr.get("sessions_ok", True):
            unavailable.setdefault(
                "shopify_sessions", "Shopify sessions were not available"
            )
        yday = base.get(yesterday)
        typ_days = [base[d] for d in typ_dates]
        # Today's hourly buckets stop at "now": the current hour's bucket
        # already holds only the minutes so far, so today is its whole array.
        # (Spreading the current hour, as cum_at does, is only right for the
        # complete baseline days; doing it to today counted that hour twice
        # short.)
        now_m = metrics_at(today_arr, 24)
        yday_m = metrics_at(yday, t) if yday else None
        typ_m = typical_at(typ_days, t) if typ_days else None
        tiles = []
        for key, label, unit in (
            ("orders", "Orders", "int"),
            ("gmv", "GMV", "inr"),
            ("aov", "AOV", "inr"),
            ("sessions", "Sessions", "int"),
            ("cvr", "Conversion rate", "pct"),
            ("atc_rate", "Add-to-cart rate", "pct"),
        ):
            sess_dep = key in ("sessions", "cvr", "atc_rate")
            na = (
                unavailable.get("shopify_sessions")
                if sess_dep and "shopify_sessions" in unavailable
                else None
            )
            tiles.append(
                {
                    "key": key,
                    "label": label,
                    "unit": unit,
                    "na": na,
                    "value": None if na else now_m[key],
                    "yesterday": yday_m[key] if yday_m else None,
                    "typical": typ_m[key] if typ_m else None,
                    "vs_yesterday": delta(now_m[key], yday_m and yday_m[key]),
                    "vs_typical": delta(now_m[key], typ_m and typ_m[key]),
                }
            )
        upto = now.hour
        shopify = {
            "tiles": tiles,
            "curves": {
                "hours": list(range(24)),
                "series": {
                    key: {
                        "today": curve(today_arr[key], upto),
                        "yesterday": curve(yday[key], None) if yday else None,
                        "typical": (
                            median_curve(typ_days, key) if typ_days else None
                        ),
                    }
                    for key in ("gmv", "orders", "sessions")
                },
            },
            "typical_dates": typ_dates,
            "typical_label": (
                f"Typical {weekday} · "
                f"{'BAU' if typ_phase == 'bau' else typ_phase} · "
                f"{len(typ_dates)} recent day{'s' if len(typ_dates) != 1 else ''}"
            ),
            "yesterday_label": "Yesterday, same time",
        }
    else:
        unavailable.setdefault("shopify_orders", "Shopify orders not pulled")

    # -- checkout (GoKwik) -------------------------------------------------
    gk = inp.get("gokwik")
    gokwik = {"na": unavailable.get("gokwik", "GoKwik data not available")}
    if gk is not None:
        rows = gk["rows"]
        td = rows.get(today)
        past = [rows[d] for d in sorted(rows) if d < today][-7:]

        def steps(r):
            return [
                ("Checkout started", r["checkout_started"], None),
                (
                    "Reached address",
                    r["address_landed"],
                    ratio(r["address_landed"], r["checkout_started"]),
                ),
                (
                    "Reached payment",
                    r["payment_step_reached"],
                    ratio(r["payment_step_reached"], r["address_landed"]),
                ),
                (
                    "Converted",
                    r["converted"],
                    ratio(r["converted"], r["payment_step_reached"]),
                ),
            ]

        if td and td.get("checkout_started"):
            pooled = {
                k: sum(p[k] or 0 for p in past)
                for k in (
                    "checkout_started",
                    "address_landed",
                    "payment_step_reached",
                    "converted",
                )
            }
            typ_steps = steps(pooled) if past else None
            age = None
            if td.get("loaded_at"):
                loaded = dt.datetime.fromisoformat(td["loaded_at"])
                if loaded.tzinfo is None:
                    loaded = loaded.replace(tzinfo=dt.timezone.utc)
                age = max(0, int((now - loaded).total_seconds() // 60))
            gokwik = {
                "loaded_at": td.get("loaded_at"),
                "age_minutes": age,
                "stale": age is not None
                and age > lcfg["stale_minutes"]["gokwik"],
                "overall": ratio(td["converted"], td["checkout_started"]),
                "overall_typical": (
                    ratio(pooled["converted"], pooled["checkout_started"])
                    if past
                    else None
                ),
                "steps": [
                    {
                        "label": label,
                        "count": count,
                        "rate": rate,
                        "typical": typ_steps[i][2] if typ_steps else None,
                        "delta": (
                            delta(rate, typ_steps[i][2]) if typ_steps else None
                        ),
                    }
                    for i, (label, count, rate) in enumerate(steps(td))
                ],
                "typical_days": len(past),
                "na": None,
            }
        else:
            gokwik = {
                "na": (
                    "GoKwik has not loaded any rows for today yet. The live "
                    "checkout view needs the BigQuery load to run through the "
                    "day (planned every 30 minutes)."
                )
            }

    # -- ads ---------------------------------------------------------------
    meta_rows = inp.get("meta_rows")
    google_rows = inp.get("google_rows")
    meta_blk = ads_block(
        meta_rows,
        today,
        yesterday,
        cfg,
        "purchase_value",
        "purchases",
        unavailable.get("meta"),
    )
    google_blk = ads_block(
        google_rows,
        today,
        yesterday,
        cfg,
        "conversion_value",
        "conversions",
        unavailable.get("google"),
        set(inp.get("google_aware_ids") or []),
        google_not_serving(inp.get("google_serving"), now),
        # serving, nothing reported yet (just started, or Google is late)
        "Google's campaigns are serving but it has not reported today's spend yet: counted as ₹0 so far until it does"
        if (inp.get("google_serving") or {}).get("serving") else None,
    )
    if google_blk.get("alert"):
        notes.insert(0, google_blk["alert"])
    if meta_rows and any(r.get("spend_only") for r in meta_rows):
        meta_spend_only(meta_blk, "Meta's API failed the request for purchases, so only Meta spend could be read; it should be back on a later run")

    # -- returns cards (same definitions as the D-1 pulse) ------------------
    gmv_now = next(
        (
            x["value"]
            for x in (shopify or {}).get("tiles", [])
            if x["key"] == "gmv"
        ),
        None,
    )
    ybase = base.get(yesterday)
    gmv_y = sum(ybase["gmv"]) if ybase else None

    def side(blk, k):
        return (blk.get("today") or {}).get(k), (
            blk.get("yesterday") or {}
        ).get(k)

    m_t, m_y = side(meta_blk, "roas")
    g_t, g_y = side(google_blk, "roas")
    spend_t = (
        (meta_blk["today"]["spend"] + google_blk["today"]["spend"])
        if meta_blk.get("today") and google_blk.get("today")
        else None
    )
    spend_y = (
        (meta_blk["yesterday"]["spend"] + google_blk["yesterday"]["spend"])
        if meta_blk.get("yesterday") and google_blk.get("yesterday")
        else None
    )
    perf_t = (
        (meta_blk["today"]["perf_spend"] + google_blk["today"]["perf_spend"])
        if meta_blk.get("today") and google_blk.get("today")
        else None
    )
    perf_y = (
        (
            meta_blk["yesterday"]["perf_spend"]
            + google_blk["yesterday"]["perf_spend"]
        )
        if meta_blk.get("yesterday") and google_blk.get("yesterday")
        else None
    )
    est = estimate_other_spend(
        inp.get("days_manual"),
        assumed,
        gmv_now,
        t,
        cfg,
        targets=inp.get("spend_targets"),
        today=today,
    )
    dm = inp.get("days_manual") or {}
    y_overall = None
    if yesterday in (dm.get("dates") or []):
        i = dm["dates"].index(yesterday)
        y_overall = ratio(dm["values"]["gmv"][i], dm["values"]["all_spend"][i])
    all_t = (
        spend_t + est["total"]
        if spend_t is not None and est["total"] is not None
        else None
    )
    cards = []
    for key, label, v, y, sub, na in (
        (
            "meta_roas",
            "Meta ROAS",
            m_t,
            m_y,
            "Meta-reported purchase value / sales-campaign spend",
            meta_blk.get("na") or meta_blk.get("value_na"),
        ),
        (
            "google_roas",
            "Google Ads ROAS",
            g_t,
            g_y,
            "Google-reported conversion value / sales-campaign spend",
            google_blk.get("na"),
        ),
        (
            "perf_roas",
            "Shopify ROAS (Perf)",
            ratio(gmv_now, perf_t),
            ratio(gmv_y, perf_y),
            "Shopify GMV so far / sales-campaign spend so far",
            None if perf_t is not None else "ad spend for today is not in yet",
        ),
        (
            "mer",
            "MER",
            ratio(gmv_now, spend_t),
            ratio(gmv_y, spend_y),
            "Shopify GMV so far / Meta + Google spend so far",
            None if spend_t is not None else "ad spend for today is not in yet",
        ),
        (
            "overall_roas",
            "Overall ROAS (est.)",
            ratio(gmv_now, all_t),
            y_overall,
            "Shopify GMV so far / Meta + Google (actual) + affiliate + CRM + Reddit (estimated)",
            (
                "ad spend for today is not in yet"
                if spend_t is None
                else "there are not enough filled days in the affiliate and CRM sheets to estimate them"
            ),
        ),
    ):
        cards.append(
            {
                "key": key,
                "label": label,
                "value": v,
                "yesterday": y,
                "delta": delta(v, y),
                "sub": sub,
                "na": None if v is not None else na,
            }
        )

    # -- per campaign type, for the Performance / Awareness / All switch ----
    def kind_spend(blk, which, kind, f="spend"):
        d = blk.get(which)
        return None if not d else d["by_kind"][kind][f]

    def plus(*vals):
        return None if any(v is None for v in vals) else sum(vals)

    est_rows = [
        {
            "label": "Affiliate",
            "value": (est["affiliate"] or {}).get("value"),
            "kind": "estimate",
            "note": (est["affiliate"] or {}).get("basis")
            or "not enough filled days in the sheet to estimate",
        },
        {
            "label": "CRM (flow + broadcast)",
            "value": (est["crm"] or {}).get("value"),
            "kind": "estimate",
            "note": (est["crm"] or {}).get("basis")
            or "not enough filled days in the sheets to estimate",
        },
        {
            "label": "Reddit (sales campaigns)",
            "value": (est["reddit"] or {}).get("value"),
            "kind": "estimate",
            "note": (est["reddit"] or {}).get("basis")
            or "not enough filled days in the Reddit sheet to estimate "
            "(left out of the total)",
        },
    ]
    other_t = est["total"]
    perf_all_t = plus(perf_t, other_t)
    y_perf_overall = None
    if yesterday in (dm.get("dates") or []):
        i = dm["dates"].index(yesterday)
        y_perf_overall = ratio(
            dm["values"]["gmv"][i],
            (dm["values"].get("perf_all_spend") or [None] * (i + 1))[i],
        )

    def platform(label, blk, api, kinds):
        """A platform's total, then one row per campaign type under it."""
        rows = [
            {
                "label": label,
                "value": (blk.get("today") or {}).get("spend"),
                "kind": "actual",
                "note": f"every {label} campaign, from {api}",
            }
        ]
        for k, name in kinds:
            rows.append(
                {
                    "label": name,
                    "value": kind_spend(blk, "today", k),
                    "kind": "actual",
                    "level": 1,
                    "note": {
                        "perf": "sales campaigns",
                        "awareness": "awareness campaigns",
                        "social": "the Reach and Amazon campaigns: in total spend only",
                    }[k],
                }
            )
        return rows

    aw_meta = kind_spend(meta_blk, "today", "awareness")
    aw_google = kind_spend(google_blk, "today", "awareness")
    aw_total = plus(aw_meta, aw_google)
    aw_impr = plus(
        kind_spend(meta_blk, "today", "awareness", "impressions"),
        kind_spend(google_blk, "today", "awareness", "impressions"),
    )
    aw_clicks = plus(
        kind_spend(meta_blk, "today", "awareness", "clicks"),
        kind_spend(google_blk, "today", "awareness", "clicks"),
    )
    views = {
        "perf": {
            "spend_breakdown": [
                {
                    "label": "Meta",
                    "value": kind_spend(meta_blk, "today", "perf"),
                    "kind": "actual",
                    "note": "sales campaigns, from Meta's API; awareness and Reach left out",
                },
                {
                    "label": "Google Ads",
                    "value": kind_spend(google_blk, "today", "perf"),
                    "kind": "actual",
                    "note": "sales campaigns, from Google's API; awareness campaigns left out",
                },
                *est_rows,
                {
                    "label": "All channels",
                    "value": perf_all_t,
                    "kind": "estimate",
                    "note": "performance spend: Meta and Google sales campaigns plus the estimates above",
                },
            ],
            "cards": cards[:3]
            + [
                {
                    "key": "overall_perf_roas",
                    "label": "Overall ROAS (Perf, est.)",
                    "value": ratio(gmv_now, perf_all_t),
                    "yesterday": y_perf_overall,
                    "delta": delta(ratio(gmv_now, perf_all_t), y_perf_overall),
                    "sub": "Shopify GMV so far / sales-campaign spend on every channel: Meta + Google (actual) + affiliate + CRM + Reddit (estimated)",
                    "na": None
                    if ratio(gmv_now, perf_all_t) is not None
                    else (
                        "ad spend for today is not in yet"
                        if perf_t is None
                        else "there are not enough filled days in the affiliate and CRM sheets to estimate them"
                    ),
                }
            ],
        },
        "aw": {
            "spend_breakdown": [
                {
                    "label": "Meta",
                    "value": aw_meta,
                    "kind": "actual",
                    "note": "awareness campaigns, from Meta's API (Reach is social, left out)",
                },
                {
                    "label": "Google Ads",
                    "value": aw_google,
                    "kind": "actual",
                    "note": "awareness campaigns, from Google's API",
                },
                {
                    "label": "Reddit (traffic campaigns)",
                    "value": None,
                    "kind": "actual",
                    "note": "no live source yet: Reddit traffic spend will come from BigQuery once the Reddit bot loads it",
                },
                {
                    "label": "All channels",
                    "value": aw_total,
                    "kind": "actual",
                    "note": "Meta and Google awareness campaigns",
                },
            ],
            "totals": {
                "spend": aw_total,
                "meta_spend": aw_meta,
                "google_spend": aw_google,
                "impressions": aw_impr,
                "clicks": aw_clicks,
            },
        },
        "all": {
            "spend_breakdown": platform(
                "Meta",
                meta_blk,
                "Meta's API, a little behind real time",
                [("perf", "Performance"), ("awareness", "Awareness"), ("social", "Reach & Amazon")],
            )
            + platform(
                "Google Ads",
                google_blk,
                "Google's API",
                [("perf", "Performance"), ("awareness", "Awareness")],
            )
            + est_rows
            + [
                {
                    "label": "All channels",
                    "value": all_t,
                    "kind": "estimate",
                    "note": "every Meta and Google campaign plus the estimates above",
                }
            ],
            "cards": cards,
        },
    }

    # -- the scorecard: the team's sheet, row for row -----------------------
    T = {x["key"]: x for x in (shopify or {}).get("tiles", [])}

    def tv(k, f="value"):
        x = T.get(k) or {}
        return None if x.get("na") and f == "value" else x.get(f)

    def dmv(field):
        if yesterday not in (dm.get("dates") or []):
            return None
        i = dm["dates"].index(yesterday)
        return ((dm.get("values") or {}).get(field) or [None] * (i + 1))[i]

    def latest(field, also=None):
        """(date, value) of the latest day up to yesterday with `field` (and
        `also`) filled in the sheets: they are entered with a lag."""
        dates = dm.get("dates") or []
        vals = (dm.get("values") or {}).get(field) or []
        other = (dm.get("values") or {}).get(also) if also else None
        for i in range(len(dates) - 1, -1, -1):
            if dates[i] > yesterday or i >= len(vals):
                continue
            if vals[i] is not None and (other is None or (i < len(other) and other[i] is not None)):
                return dates[i], vals[i], i
        return None, None, None

    def day_name(d):
        return "yesterday's" if d == yesterday else dt.date.fromisoformat(d).strftime("%-d %b's")

    snaps = inp.get("perf_snapshots") or {}
    perf_now = (
        (inp.get("perf_sessions") or {}).get("value")
        if "perf_sessions" not in unavailable
        else None
    )
    typ_d = (shopify or {}).get("typical_dates") or []
    perf_y = snap_at(snaps, yesterday, t)
    typ_vals = [v for v in (snap_at(snaps, d, t) for d in typ_d) if v is not None]
    perf_typ = (
        statistics.median(typ_vals)
        if len(typ_vals) >= max(1, lcfg.get("min_typical_days", 2))
        else None
    )

    def item(key, label, unit, value, na=None, yday=None, typ=None, ref=None, note=None, est=False):
        return {
            "key": key,
            "label": label,
            "unit": unit,
            "value": value,
            "na": None if value is not None else (na or "not available yet"),
            "yesterday": yday,
            "typical": typ,
            "vs_yesterday": delta(value, yday),
            "vs_typical": delta(value, typ),
            "ref": ref,
            "note": note,
            "estimate": est,
        }

    def full_day(v_today, v_yday, field=None, on=None):
        """Spend so far against yesterday's whole day (or the latest day the
        sheets are filled for)."""
        label = f"of {day_name(on)} full day" if on else "of yesterday's full day"
        if v_yday is None and field:
            d, v_yday, _ = latest(field)
            if d:
                label = f"of {day_name(d)} full day"
        if v_yday is None:
            return None
        return {"label": label, "value": v_yday, "share": ratio(v_today, v_yday)}

    def tile_item(key, label, unit):
        x = T.get(key) or {}
        return item(key, label, unit, tv(key), x.get("na") or unavailable.get("shopify_orders"),
                    x.get("yesterday"), x.get("typical"))

    meta_s, meta_y = kind_spend(meta_blk, "today", "perf"), kind_spend(meta_blk, "yesterday", "perf")
    goog_s, goog_y = kind_spend(google_blk, "today", "perf"), kind_spend(google_blk, "yesterday", "perf")
    red = est["reddit"] or {}
    aff, crm = est["affiliate"] or {}, est["crm"] or {}
    crm_aff = plus(aff.get("value"), crm.get("value"))
    crm_aff_y = plus(dmv("affiliate_spend"), dmv("crm_spend"))
    d_ca = yesterday
    if crm_aff_y is None:
        d_ca, _, i_ca = latest("affiliate_spend", "crm_spend")
        if d_ca:
            crm_aff_y = (dm["values"]["affiliate_spend"][i_ca] or 0) + (dm["values"]["crm_spend"][i_ca] or 0)
    d_f, f_spend, i_f = latest("perf_all_spend", "sessions")
    final_lbl = f"{day_name(d_f)} final" if d_f else "yesterday's final"
    f_gmv = dm["values"]["gmv"][i_f] if d_f else None
    f_sess = dm["values"]["sessions"][i_f] if d_f else None
    # a day the team has filled in the media plan uses those actuals: they
    # are the verified spend (every channel) and Total sales
    acts = inp.get("plan_actuals") or {}
    pa_y = plan_actual_day(acts, yesterday)
    pa_f = plan_actual_day(acts, d_f) if d_f else None
    if not d_f:  # no finished day in the dashboard's own data: the newest filled one in the plan
        d_f = next((d for d in sorted(acts, reverse=True) if d <= yesterday and plan_actual_day(acts, d)), None)
        pa_f = plan_actual_day(acts, d_f) if d_f else None
    if pa_f:
        f_spend, f_gmv, final_lbl = pa_f["spend"], pa_f["gmv"], f"{day_name(d_f)} actual"
    orders_now, sess_now = tv("orders"), tv("sessions")
    cvr_perf = ratio(orders_now, perf_now)
    scorecard = {
        "groups": [
            {
                "title": "Sales",
                "items": [
                    tile_item("orders", "Orders", "int"),
                    tile_item("gmv", "GMV", "inr"),
                    tile_item("aov", "AOV", "inr"),
                ],
            },
            {
                "title": "Performance spends",
                "note": "Sales campaigns only. Awareness, Reach and Reddit traffic spend are never in these, or in ROAS.",
                "items": [
                    item("meta_spend", "Meta spends", "inr", meta_s, meta_blk.get("na"),
                         ref=full_day(meta_s, meta_y), note="sales campaigns, from Meta's API"),
                    item("google_spend", "Google", "inr", goog_s, google_blk.get("na"),
                         ref=full_day(goog_s, goog_y), note=google_blk.get("pending") or "sales campaigns, from Google's API",
                         est=bool(google_blk.get("pending"))),
                    item("reddit_spend", "Reddit", "inr", red.get("value"),
                         "no plan for today in the media-plan sheet and too few filled days to estimate",
                         ref=full_day(red.get("value"), dmv("reddit_spend"), "reddit_spend"), note=red.get("basis"), est=True),
                    item("crm_aff_spend", "CRM + Affiliates", "inr", crm_aff,
                         "not enough filled days in the affiliate and CRM sheets to estimate",
                         ref=full_day(crm_aff, crm_aff_y, on=d_ca),
                         note=(f"affiliate Rs {aff['value']:,.0f} + CRM Rs {crm['value']:,.0f}, estimated"
                               if crm_aff is not None else None), est=True),
                    item("total_spend", "Total Spends", "inr", perf_all_t,
                         "a spend above is missing",
                         ref=full_day(perf_all_t, pa_y["spend"] if pa_y else dmv("perf_all_spend"), "perf_all_spend"),
                         note="Meta + Google + Reddit + CRM + affiliates, sales only", est=True),
                ],
            },
            {
                "title": "Returns",
                "items": [
                    item("roas", "ROAS", "x", ratio(gmv_now, perf_all_t), "a spend is missing",
                         ref={"label": final_lbl, "value": ratio(f_gmv, f_spend)},
                         note="GMV / Total Spends: performance spend only"),
                    item("cps", "CPS", "inr2", ratio(perf_all_t, sess_now), "a spend or sessions are missing",
                         ref={"label": final_lbl, "value": ratio(f_spend, f_sess)},
                         note="Total Spends / Sessions"),
                ],
            },
            {
                "title": "Traffic and conversion",
                "items": [
                    tile_item("sessions", "Sessions", "int"),
                    item("perf_sessions", "Perf Sessions", "int", perf_now, unavailable.get("perf_sessions"),
                         perf_y, perf_typ,
                         note="the team's paid, affiliate and CRM sources with a UTM campaign; awareness and Reach left out"),
                    item("cvr", "CVR % on overall sessions", "pct", tv("cvr"),
                         (T.get("cvr") or {}).get("na"), (T.get("cvr") or {}).get("yesterday"),
                         (T.get("cvr") or {}).get("typical"), note="Orders / Sessions"),
                    item("cvr_perf", "CVR % on Perf", "pct", cvr_perf, unavailable.get("perf_sessions"),
                         ratio(tv("orders", "yesterday"), perf_y), ratio(tv("orders", "typical"), perf_typ),
                         note="Orders / Perf Sessions"),
                ],
            },
        ],
        "perf_compare_note": (
            None
            if perf_y is not None
            else "Perf Sessions are compared from the second day on: the live job saves them on every run, "
            "because Shopify cannot split yesterday's sessions by hour and UTM."
        ),
    }

    # say which spend is missing when the total cannot be added up
    spend_items = scorecard["groups"][1]["items"]
    missing = [i["label"] for i in spend_items[:-1] if i["value"] is None]
    if missing:
        why = f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} missing"
        spend_items[-1]["na"] = why
        for i in scorecard["groups"][2]["items"]:
            if i["value"] is None:
                i["na"] = why

    # -- sources and freshness ----------------------------------------------
    stale = lcfg["stale_minutes"]
    sources = [
        {
            "key": "shopify",
            "label": "Shopify orders & sessions",
            "as_of": now.isoformat(timespec="seconds"),
            "note": "Live from the Shopify API",
            "ok": "shopify_orders" not in unavailable,
            "reason": unavailable.get("shopify_orders"),
        },
        {
            "key": "meta",
            "label": "Meta Ads",
            "as_of": now.isoformat(timespec="seconds"),
            "note": "Meta reports 15 to 60 minutes behind; purchases attribute late",
            "ok": "meta" not in unavailable,
            "reason": unavailable.get("meta"),
        },
        {
            "key": "google",
            "label": "Google Ads",
            "as_of": now.isoformat(timespec="seconds"),
            "note": "Google reports with a delay; conversions attribute late",
            "ok": "google" not in unavailable,
            "reason": unavailable.get("google"),
        },
        {
            "key": "gokwik",
            "label": "GoKwik checkout",
            "as_of": gokwik.get("loaded_at"),
            "note": (
                "As fresh as the BigQuery load"
                + (
                    f" (loaded {gokwik['age_minutes']} min ago)"
                    if gokwik.get("age_minutes") is not None
                    else ""
                )
            ),
            "ok": not gokwik.get("na") and not gokwik.get("stale"),
            "reason": gokwik.get("na")
            or (
                f"last load was {gokwik['age_minutes']} minutes ago"
                if gokwik.get("stale")
                else None
            ),
        },
    ]
    notes.append(
        "Today's ad numbers are partial: platforms report late and "
        "attribute purchases after the fact, so today's ROAS usually "
        "improves by tomorrow. Compare spend as a share of yesterday's."
    )
    page_v2 = build_v2(inp, cfg, now, shopify, gk, est) if inp.get("v2") else None
    return {
        **({"v2": page_v2} if page_v2 else {}),
        # App vs Web: {"tags", "today": {platform: [orders, Total sales] by hour}}
        **({"channels": inp["channels"]} if inp.get("channels") else {}),
        "title": "Today (live)",
        "today": today,
        "weekday": weekday,
        "as_of": None,
        "hour_now": round(t, 2),
        "generated_at": now.isoformat(timespec="seconds"),
        "refresh_seconds": lcfg["refresh_seconds"],
        "assumed_phase": assumed,
        "shopify": shopify,
        "gokwik": gokwik,
        "meta": meta_blk,
        "google": google_blk,
        "cards": cards,
        "scorecard": scorecard,
        # the All campaigns view; "views" has each campaign type
        "spend_breakdown": views["all"]["spend_breakdown"],
        "views": views,
        "unavailable": unavailable,
        "sources": sources,
        "notes": notes,
    }


# ---------------------------------------------------- Today fixes (v2)


def report_perf_atc(rows: list[dict], day: str, aware: set, known: set, cfg: dict) -> int:
    """Sessions with an add-to-cart among Perf sessions: the same rows as
    report_perf_sessions (a UTM source on the team's list, with a UTM
    campaign, not awareness or social), counting their ATC sessions."""
    from .pages.common import _report_source

    allowed = {x.lower() for x in cfg["sessions"]["report_perf_sources"]}
    n = 0
    for r in rows:
        kind, _ = rules.session_kind(r["utm_source"], r["utm_campaign"], aware, known, cfg["sessions"], day)
        if kind == "perf" and (r.get("utm_campaign") or "").strip() and _report_source(r.get("utm_source"), allowed):
            n += r.get("atc") or 0
    return n


def gokwik_lateness(rows: dict, now: dt.datetime, amber: int, red: int) -> dict:
    """When the newest GoKwik load landed, and how late that is: ok, amber
    (more than `amber` minutes ago) or red (more than `red`)."""
    loads = [r.get("loaded_at") for r in (rows or {}).values() if r.get("loaded_at")]
    if not loads:
        return {"last_at": None, "age_minutes": None, "state": "red"}
    last = max(dt.datetime.fromisoformat(str(x)) for x in loads)
    if last.tzinfo is None:
        last = last.replace(tzinfo=dt.timezone.utc)
    age = max(0, int((now - last).total_seconds() // 60))
    return {"last_at": last.isoformat(), "age_minutes": age,
            "state": "red" if age > red else "amber" if age > amber else "ok"}


def collect_v2(cfg: dict, store, shop, now: dt.datetime, inp: dict, aware: set, known: set) -> dict:
    """Order value placed by hour (today, the comparison days and every past
    day kept for comparison), the comparison day's same minutes of the hour
    under way, and Perf sessions with ATC so far (saved on each run)."""
    hc = cfg["live"]["history"]
    today = now.date()
    day, yesterday = today.isoformat(), (today - dt.timedelta(days=1)).isoformat()
    names = [n for n in cfg["orders"]["exclude_name_regex"].split("|") if n]
    out: dict = {}
    # order value placed: today fresh; past days once (yesterday re-read each morning)
    cache = store.get_json("cache/live/placed.json") or {"days": {}, "empty": []}
    days, empty = cache["days"], set(cache.get("empty") or [])
    if cache.get("built") != day:
        days.pop(yesterday, None)
    first = today - dt.timedelta(days=hc["days"])
    want = [(first + dt.timedelta(days=i)).isoformat() for i in range((today - first).days)]
    missing = sorted((d for d in want if d not in days and d not in empty), reverse=True)
    for _ in range(hc["chunks_per_run"]):
        if not missing:
            break
        end = dt.date.fromisoformat(missing[0])
        a = max(first, end - dt.timedelta(days=hc["chunk_days"] - 1)).isoformat()
        got = shop.placed_hourly(a, end.isoformat(), names)
        for d in [x for x in missing if a <= x <= end.isoformat()]:
            if d in got:
                days[d] = got[d]
            else:
                empty.add(d)
        missing = [x for x in missing if not a <= x <= end.isoformat()]
    keep = {d: v for d, v in days.items() if d >= first.isoformat()}
    store.put_json("cache/live/placed.json", {"built": day, "days": keep, "empty": sorted(e for e in empty if e >= first.isoformat())})
    out["placed"] = {**keep, day: shop.placed_hourly(day, day, names).get(day) or [0.0] * 24}
    # the hour under way: the comparison day's same minutes (yesterday; others are prorated)
    h, m = now.hour, now.minute
    if m >= 1:
        y = f"{yesterday}T{h:02d}"
        out["partial"] = {"hour": h, "minutes": m,
                          "yesterday": shop.window(f"{y}:00:00", f"{y}:{m - 1:02d}:59", names)}
    # Perf sessions and their add-to-carts hour by hour today (the today-only table)
    try:
        hrs = shop.sessions_by_hour_utm(day)
        ps, pa = [0] * 24, [0] * 24
        for h in range(24):
            rows_h = [r for r in hrs if r["hour"] == h]
            ps[h] = report_perf_sessions(rows_h, day, aware, known, cfg)
            pa[h] = report_perf_atc(rows_h, day, aware, known, cfg)
        out["perf_hours"] = {"sessions": ps, "atc": pa, "truncated": len(hrs) >= 5000}
    except Exception as exc:  # the table shows the column as unavailable
        out["perf_hours_error"] = f"{type(exc).__name__}: {exc}"
    # Perf sessions with an add-to-cart so far, saved on every run like Perf sessions
    snaps = store.get_json("cache/live/perf_atc.json") or {}
    if inp.get("session_rows") is not None:
        n = report_perf_atc(inp["session_rows"], day, aware, known, cfg)
        t_now = round(now.hour + now.minute / 60, 3)
        snaps[day] = [x for x in snaps.get(day, []) if x[0] < t_now] + [[t_now, n]]
        snaps = {d: snaps[d] for d in sorted(snaps)[-hc["days"]:]}
        store.put_json("cache/live/perf_atc.json", snaps)
        out["perf_atc_now"] = n
    out["perf_atc_snaps"] = snaps
    # past days for the date picker, beside live_history (which stays as it is)
    hist = {"title": "Today: past days (fixes)", "as_of": yesterday,
            "placed": {d: v for d, v in sorted(keep.items()) if d < day},
            "perf_atc": {d: v for d, v in snaps.items() if d < day}}
    old = store.get_json("pages/live_history_v2.json") or {}
    if {k: old.get(k) for k in ("as_of", "placed", "perf_atc")} != {k: hist[k] for k in ("as_of", "placed", "perf_atc")}:
        store.put_json("pages/live_history_v2.json", {**hist, "generated_at": now.isoformat()})
    return out


def hourly_spend(inp: dict, cfg: dict, now: dt.datetime, est: dict | None) -> dict:
    """Performance spend per hour today, as the Performance spend card counts
    it: Meta and Google sales campaigns from their hourly reports (awareness
    and Reach left out), plus the estimated Reddit, CRM and affiliate spend
    spread the way it is estimated (Reddit and CRM by the clock, affiliates
    by each hour's Total sales)."""
    ah = (inp.get("v2") or {}).get("ads_hourly") or {}
    errs = dict(ah.get("errors") or {})
    t = now.hour + now.minute / 60
    h_now = min(23, int(t))
    scfg = cfg["sessions"]
    aware = set(inp.get("google_aware_ids") or [])

    def perf(rows, ids):
        out = [0.0] * 24
        for r in rows or []:
            if _kind(r.get("campaign_name") or "", r.get("campaign_id"), scfg, ids) == "perf" and 0 <= r["hour"] <= 23:
                out[r["hour"]] += r["spend"]
        return out

    m = perf(ah.get("meta"), set()) if "meta" in ah else None
    g = perf(ah.get("google"), aware) if "google" in ah else None
    clock = [1.0 if h < h_now else (t - h_now if h == h_now else 0.0) for h in range(24)]
    cs = sum(clock) or 1.0
    gmv = (inp.get("today") or {}).get("gmv") or [0.0] * 24
    gs = sum(gmv[: h_now + 1]) or 0.0
    other = [0.0] * 24
    missing = []
    for ch, by in (("reddit", "clock"), ("crm", "clock"), ("affiliate", "sales")):
        v = ((est or {}).get(ch) or {}).get("value")
        if v is None:
            missing.append(ch)
            continue
        for h in range(h_now + 1):
            other[h] += v * (clock[h] / cs if by == "clock" or not gs else gmv[h] / gs)
    total = None
    if m is not None and g is not None and not missing:
        total = [round(m[h] + g[h] + other[h], 2) if h <= h_now else None for h in range(24)]
    cut = lambda a: [round(x, 2) if h <= h_now else None for h, x in enumerate(a)] if a else None  # noqa: E731
    return {"meta": cut(m), "google": cut(g), "estimated": cut(other), "total": total,
            "missing": missing, "errors": errs}


def build_v2(inp: dict, cfg: dict, now: dt.datetime, shopify: dict | None, gk: dict | None, est: dict | None = None) -> dict:
    """The fixes' additions to the live page: ATC and Order value placed by
    hour against the same comparisons as the existing curves, the partial
    hour's comparison minutes, Perf ATC rate and GoKwik's load lateness."""
    v2 = inp["v2"]
    today = now.date().isoformat()
    yesterday = (now.date() - dt.timedelta(days=1)).isoformat()
    t = now.hour + now.minute / 60 + now.second / 3600
    base = inp["base"]
    typ_dates = (shopify or {}).get("typical_dates") or []
    placed = v2.get("placed") or {}
    upto = now.hour
    out: dict = {"curves": {}}
    today_arr = inp.get("today") or {}
    if today_arr:
        out["curves"]["atc"] = {
            "today": curve(today_arr["atc"], upto),
            "yesterday": curve(base[yesterday]["atc"], None) if yesterday in base else None,
            "typical": median_curve([base[d] for d in typ_dates if d in base], "atc") if typ_dates else None,
        }
    if today in placed:
        pdays = [{"placed": placed[d]} for d in typ_dates if d in placed]
        out["curves"]["placed"] = {
            "today": curve(placed[today], upto),
            "yesterday": curve(placed[yesterday], None) if yesterday in placed else None,
            "typical": median_curve(pdays, "placed") if pdays else None,
        }
        out["placed_today"] = round(sum(placed[today]), 2)
        yp = placed.get(yesterday)
        out["placed_yesterday"] = cum_at(yp, t) if yp else None
        tv = [cum_at(d["placed"], t) for d in pdays]
        out["placed_typical"] = statistics.median(tv) if tv else None
    if v2.get("partial"):
        out["partial"] = v2["partial"]
    if v2.get("perf_hours"):
        out["perf_hours"] = {k: (v[: upto + 1] + [None] * (23 - upto) if isinstance(v, list) else v)
                             for k, v in v2["perf_hours"].items()}
    elif v2.get("perf_hours_error"):
        out["perf_hours_error"] = v2["perf_hours_error"]
    snaps = v2.get("perf_atc_snaps") or {}
    perf_now = (inp.get("perf_sessions") or {}).get("value")
    psnaps = inp.get("perf_snapshots") or {}
    lcfg = cfg["live"]
    if v2.get("perf_atc_now") is not None and perf_now:
        a_y, s_y = snap_at(snaps, yesterday, t), snap_at(psnaps, yesterday, t)
        rates = [ratio(snap_at(snaps, d, t), snap_at(psnaps, d, t)) for d in typ_dates]
        rates = [r for r in rates if r is not None]
        out["perf_atc"] = {
            "atc": v2["perf_atc_now"], "sessions": perf_now,
            "value": ratio(v2["perf_atc_now"], perf_now),
            "yesterday": ratio(a_y, s_y),
            "typical": statistics.median(rates) if len(rates) >= max(1, lcfg.get("min_typical_days", 2)) else None,
        }
    if v2.get("ads_hourly") is not None:
        out["spend_hours"] = hourly_spend(inp, cfg, now, est)
    g = cfg.get("today_v2", {}).get("gokwik", {})
    out["gokwik_load"] = gokwik_lateness((gk or {}).get("rows") if gk else {}, now, g.get("amber_minutes", 60), g.get("red_minutes", 180))
    out["gokwik_load"]["today_rows"] = bool(gk and (gk.get("rows") or {}).get(today))
    return out


# --------------------------------------------------------------- collection


def _shop(cfg: dict) -> Shopify:
    scfg = cfg["shopify"]
    cid = secrets.get_secret(scfg["client_id_secret"])
    sec = secrets.get_secret(scfg["client_secret_secret"])
    if not (cid and sec):
        raise RuntimeError("Shopify client ID / secret not in Secret Manager")
    return Shopify(scfg["store"], scfg["api_version"], cid, sec)


SALES_LOGIC = "shopify-sales-report"


def baseline(
    cfg: dict, store, shop: Shopify, now: dt.datetime, notes: dict
) -> dict:
    """Hourly orders, GMV, sessions and add-to-carts for yesterday and the
    recent same-weekday days. Built once a day and cached: past days do not
    change, and yesterday is rebuilt on the first run of each day so a late
    BigQuery sync is picked up."""
    lcfg = cfg["live"]
    today = now.date()
    yesterday = today - dt.timedelta(days=1)
    wanted = {yesterday.isoformat()}
    for w in range(1, lcfg["typical_weeks"] + 1):
        d = today - dt.timedelta(days=7 * w)
        wanted.add(d.isoformat())
    cache = store.get_json("cache/live/baseline.json") or {"days": {}}
    # days built before the switch to Shopify's sales report are rebuilt
    if cache.get("logic") != SALES_LOGIC:
        cache = {"days": {}}
    days = cache.get("days", {})
    first_run_today = cache.get("built") != today.isoformat()
    todo = [
        d
        for d in sorted(wanted)
        if d not in days or (first_run_today and d == yesterday.isoformat())
    ]
    names = [n for n in cfg["orders"]["exclude_name_regex"].split("|") if n]
    sales = None
    if todo:
        try:
            # Shopify's own Sales report, hour by hour: the D-1 numbers
            sales = shop.sales_hourly(todo[0], yesterday.isoformat(), names)
        except Exception as exc:
            notes["baseline_sales"] = (
                "Shopify's sales report by hour could not be read, so past "
                f"days use orders without cancellations instead: {exc}"
            )
    if todo and sales is None:
        rows = bq.run(
            "orders_hourly",
            start_date=dt.date.fromisoformat(todo[0]),
            end_date=yesterday,
            exclude_name_regex=cfg["orders"]["exclude_name_regex"],
        )
        by_day: dict[str, dict] = {}
        for r in rows:
            d = by_day.setdefault(
                r["date"], {"orders": [0] * 24, "gmv": [0.0] * 24}
            )
            d["orders"][int(r["hour"])] = int(r["orders"])
            d["gmv"][int(r["hour"])] = float(r["gmv"] or 0)
        y = yesterday.isoformat()
        if y in todo:
            # Yesterday comes straight from Shopify, not BigQuery: the BigQuery
            # copy is still catching up for much of the day after, and a
            # half-synced yesterday made every "vs yesterday" figure wrong.
            try:
                api = shop.orders_between(
                    f"{y}T00:00:00+05:30", f"{today.isoformat()}T00:00:00+05:30"
                )
                counts, gmv = order_hours(
                    api, y, cfg["orders"]["exclude_name_regex"]
                )
                by_day[y] = {"orders": counts, "gmv": gmv}
            except Exception as exc:
                notes["yesterday_orders"] = (
                    "Yesterday's orders could not be read from Shopify, so "
                    f"the BigQuery copy is used and may be incomplete: {exc}"
                )
    if todo:
        by_day = sales if sales is not None else by_day
        for d in todo:
            day = by_day.get(d)
            if not day:
                continue
            try:
                s, a, _ = shop.sessions_hourly(d)
            except Exception as exc:  # keep the day, without the funnel part
                notes[f"sessions_{d}"] = (
                    f"Shopify hourly sessions for {d} unavailable: {exc}"
                )
                continue
            days[d] = {**day, "sessions": s, "atc": a}
    keep = {d: v for d, v in days.items() if d in wanted}
    store.put_json(
        "cache/live/baseline.json",
        {
            "built": today.isoformat(),
            # only days read from the sales report count as built with it
            "logic": SALES_LOGIC if (not todo or sales is not None) else None,
            "days": keep,
        },
    )
    return keep


def _chan_day(sd: dict | None) -> list | None:
    """One platform's day as [orders by hour, Total sales by hour], or None
    when it had no orders and no sales (kept small: most past days)."""
    if not sd or not (any(sd.get("orders") or []) or any(sd.get("gmv") or [])):
        return None
    return [sd["orders"], [round(x, 2) for x in sd["gmv"]]]


def channel_hours(cfg: dict, store, shop, now: dt.datetime, notes: dict) -> dict | None:
    """App vs Web on the Today tab: the app's Orders and Total sales by IST
    hour for each app platform (the order tags in app_channel.tags, the same
    as the other tabs' App switch), today and on the past days the history
    keeps. Web is the store total less the app, worked out in the page.
    Past days are read once each, `chunk_days` at a time, newest first (one
    Shopify query per platform); yesterday is read again on the first run of
    the day. Returns {"tags", "today": {platform: [orders, sales] | None},
    "days": {date: {platform: [orders, sales] | None}}, "pending_days"}."""
    tags = (cfg.get("app_channel") or {}).get("tags") or {}
    if not tags:
        return None
    hc = cfg["live"]["history"]
    today = now.date()
    yesterday = today - dt.timedelta(days=1)
    first = today - dt.timedelta(days=hc["days"])
    names = [n for n in cfg["orders"]["exclude_name_regex"].split("|") if n]
    day = today.isoformat()
    out_today: dict = {}
    for plat, tag in tags.items():
        out_today[plat] = _chan_day(shop.sales_hourly(day, day, names, tag=tag).get(day))
    cache = store.get_json("cache/live/channels.json") or {}
    if cache.get("logic") != SALES_LOGIC or sorted(cache.get("tags") or {}) != sorted(tags):
        cache = {}
    days: dict = cache.get("days") or {}
    if cache.get("built") != day:
        days.pop(yesterday.isoformat(), None)
    wanted = [(first + dt.timedelta(days=i)).isoformat() for i in range((yesterday - first).days + 1)]
    missing = sorted((d for d in wanted if d not in days), reverse=True)
    for _ in range(hc["chunks_per_run"]):
        if not missing:
            break
        end = dt.date.fromisoformat(missing[0])
        start = max(first, end - dt.timedelta(days=hc["chunk_days"] - 1))
        # no further back than the oldest missing day in the window (most
        # mornings only yesterday is new)
        start = dt.date.fromisoformat(min(x for x in missing if x >= start.isoformat()))
        a, b = start.isoformat(), end.isoformat()
        try:
            got = {plat: shop.sales_hourly(a, b, names, tag=tag) for plat, tag in tags.items()}
        except Exception as exc:
            notes["channels"] = f"App orders for past days could not all be read yet ({a} to {b}): {exc}"
            break
        for d in [x for x in missing if a <= x <= b]:
            days[d] = {plat: _chan_day(got[plat].get(d)) for plat in tags}
        missing = [x for x in missing if not a <= x <= b]
    days = {d: v for d, v in days.items() if d >= first.isoformat()}
    store.put_json("cache/live/channels.json", {"logic": SALES_LOGIC, "built": day, "tags": tags, "days": days})
    return {"tags": tags, "today": out_today, "days": days, "pending_days": len(missing)}


def history(
    cfg: dict, store, shop, now: dt.datetime, base: dict, phases: dict,
    perf_snaps: dict, notes: dict, plan_actuals: dict | None = None,
    spend_snaps: dict | None = None, channels: dict | None = None,
) -> int:
    """Hourly Orders, Total sales (Shopify's Sales report, as on D-1),
    sessions and add-to-carts for every past day in the last `days` days, so
    Today can be compared with any earlier day (a previous offer). Past days
    do not change: each is read once, `chunk_days` at a time, newest first;
    the baseline's days (yesterday re-read each morning) override. Publishes
    pages/live_history.json. Returns the number of days still to fill."""
    hc = cfg["live"]["history"]
    today = now.date()
    yesterday = today - dt.timedelta(days=1)
    first = today - dt.timedelta(days=hc["days"])
    cache = store.get_json("cache/live/history.json") or {}
    if cache.get("logic") != SALES_LOGIC:
        cache = {"logic": SALES_LOGIC, "days": {}, "empty": []}
    days: dict = cache.get("days") or {}
    empty = set(cache.get("empty") or [])
    changed = False
    for d, v in base.items():  # the baseline's days are the freshest copy
        if d < today.isoformat() and all(k in v for k in ("orders", "gmv", "sessions", "atc")):
            new = {k: v[k] for k in ("orders", "gmv", "sessions", "atc")}
            if days.get(d) != new:
                days[d], changed = new, True
    wanted = [
        (first + dt.timedelta(days=i)).isoformat()
        for i in range((yesterday - first).days + 1)
    ]
    missing = sorted((d for d in wanted if d not in days and d not in empty), reverse=True)
    names = [n for n in cfg["orders"]["exclude_name_regex"].split("|") if n]
    for _ in range(hc["chunks_per_run"]):
        if not missing:
            break
        end = dt.date.fromisoformat(missing[0])
        start = max(first, end - dt.timedelta(days=hc["chunk_days"] - 1))
        a, b = start.isoformat(), end.isoformat()
        try:
            sales = shop.sales_hourly(a, b, names)
            sess = shop.sessions_hourly_range(a, b)
        except Exception as exc:
            notes["history"] = f"Past days for comparison could not all be read yet ({a} to {b}): {exc}"
            break
        for d in [x for x in missing if a <= x <= b]:
            sd, ss = sales.get(d), sess.get(d)
            if sd is None and ss is None:
                empty.add(d)
            else:
                days[d] = {
                    "orders": (sd or {}).get("orders") or [0] * 24,
                    "gmv": [round(x, 2) for x in (sd or {}).get("gmv") or [0.0] * 24],
                    "sessions": (ss or {}).get("sessions") or [0] * 24,
                    "atc": (ss or {}).get("atc") or [0] * 24,
                }
        missing = [x for x in missing if not a <= x <= b]
        changed = True
    days = {d: v for d, v in days.items() if d >= first.isoformat()}
    # each filled day's actual spend and Total sales from the media plan, and
    # the spend so far the live tab saved on each run (from 25 Nov 2026 on):
    # the team fills the sheet the next day, so these change after the day
    actual = {}
    for d in sorted(days):
        a = plan_actual_day(plan_actuals, d)
        if a:
            actual[d] = [round(a["spend"], 2), round(a["gmv"], 2)]
    spend = {d: v for d, v in (spend_snaps or {}).items() if d in days}
    extra = {"actual": actual, "spend": spend}
    if channels:
        # {date: {platform: [orders by hour, Total sales by hour] | None}}:
        # the app's share of each day (channel_hours), for the App / Web switch
        extra["channels"] = {d: v for d, v in channels.get("days", {}).items() if d in days}
    if extra != cache.get("extra"):
        changed = True
    if changed or cache.get("built") != today.isoformat():
        store.put_json(
            "cache/live/history.json",
            {"logic": SALES_LOGIC, "built": today.isoformat(), "days": days,
             "empty": sorted(e for e in empty if e >= first.isoformat()), "extra": extra},
        )
        store.put_json(
            "pages/live_history.json",
            {
                "title": "Today: past days",
                "generated_at": now.isoformat(),
                "as_of": yesterday.isoformat(),
                "fields": ["orders", "gmv", "sessions", "atc"],
                "days": {d: [v["orders"], v["gmv"], v["sessions"], v["atc"]] for d, v in sorted(days.items())},
                "phases": {d: phases[d] for d in days if d in phases},
                "perf": {d: v for d, v in perf_snaps.items() if d in days},
                # {date: [actual Performance spend, actual Total sales]}: the
                # media plan's Target vs Achieved, days the team has filled
                "actual": actual,
                # {date: [[hour, Performance spend so far], ...]} as the live tab showed it
                "spend": spend,
                **({"channels": extra["channels"]} if "channels" in extra else {}),
                "pending_days": len(missing),
                "notes": [
                    "Orders and Total sales: Shopify's Sales report by hour, as on D-1 (influencer and sample orders left out).",
                    "Sessions and add-to-carts: Shopify sessions by hour.",
                    "Perf sessions so far exist only for days the live tab ran on (kept from now on).",
                    "Full-day Performance spend and Total sales: the actuals typed into the media plan's Target vs Achieved tab, once the day is filled.",
                    "Spend so far (for a same-time ROAS) exists only for days the live tab saved it on, from 25 Nov 2026.",
                ],
            },
        )
    return len(missing)


def collect(cfg: dict, store, now: dt.datetime) -> dict:
    today = now.date()
    day = today.isoformat()
    tomorrow = (today + dt.timedelta(days=1)).isoformat()
    yesterday = (today - dt.timedelta(days=1)).isoformat()
    unavailable: dict[str, str] = {}
    notes: dict[str, str] = {}
    inp: dict = {"unavailable": unavailable, "notes": notes, "base": {}}

    # phases from the Daily tab's last build, so sale days compare with sale
    days = store.get_json("pages/days.json") or {}
    inp["phases"] = {
        d: p for d, p in zip(days.get("dates", []), days.get("phase", [])) if p
    }
    if days.get("dates"):
        keep = (
            "gmv",
            "affiliate_spend",
            "crm_spend",
            "reddit_spend",
            "all_spend",
            "perf_all_spend",
            "sessions",
            "meta_perf_spend",
            "google_perf_spend",
        )
        vals = days.get("values") or {}
        inp["days_manual"] = {
            "dates": days["dates"],
            "phase": days.get("phase") or [],
            "values": {
                k: vals.get(k) or [None] * len(days["dates"]) for k in keep
            },
        }
        # GMV is Shopify's Total sales, as on D-1 (ROAS, the affiliate share)
        if vals.get("sh_sales"):
            inp["days_manual"]["values"]["gmv"] = vals["sh_sales"]
    # Google awareness campaigns by id, the same list the other tabs use
    cd = store.get_json("pages/campaign_days.json") or {}
    g_names = (cd.get("google") or {}).get("names", [])
    extra_ids = {str(i) for i in cfg["sessions"].get("google_awareness_extra_ids") or []}
    aware_ids = {
        str(n["id"]) for n in g_names if n.get("kind") == "awareness" or n.get("awareness")
    } | extra_ids
    known_ids = {str(n["id"]) for n in g_names} | extra_ids
    inp["google_aware_ids"] = sorted(aware_ids)
    # today's target spends from the media plan's Target vs Achieved sheet
    # (read by the refresh into pages/plan_days.json): CRM is flow +
    # broadcast. Reddit falls back to its block's Target Spend column.
    ms = store.get_json("cache/manual_spends.json") or {}
    plan_days = store.get_json("pages/plan_days.json") or {}
    inp["spend_targets"] = spend_targets(plan_days, (ms.get("reddit") or {}).get("targets") or {})
    inp["plan_actuals"] = plan_days.get("actuals") or {}
    # the team types a day's actuals in channel by channel through the next
    # morning (CRM and affiliates often last): read them again on every run,
    # so a late entry or a correction reaches Today within 15 minutes instead
    # of waiting for the refresh's next sheet read
    try:
        _, fresh, why = sheets.load_plan_all(cfg)
    except Exception as exc:  # never fail the live run over the sheet
        fresh, why = {}, f"{type(exc).__name__}: {exc}"
    if fresh:
        inp["plan_actuals"] = {**inp["plan_actuals"], **fresh}
    if why:
        notes["plan_actuals"] = f"Media-plan actuals could not be read again ({why}); using the refresh's copy"
    inp["phases_eff"] = {
        d: p
        for d, p in zip(days.get("dates", []), days.get("phase_eff", []))
        if p
    }

    shop = None
    try:
        shop = _shop(cfg)
        inp["base"] = baseline(cfg, store, shop, now, notes)
        names = [n for n in cfg["orders"]["exclude_name_regex"].split("|") if n]
        try:
            # Orders and Total sales as Shopify's Sales report counts them:
            # the same numbers as the D-1 tab and the team's sheet
            sh = shop.sales_hourly(day, day, names).get(day) or {
                "orders": [0] * 24,
                "gmv": [0.0] * 24,
            }
            counts, gmv = sh["orders"], sh["gmv"]
        except Exception as exc:
            notes["today_sales"] = (
                "Shopify's sales report could not be read, so today counts "
                f"orders without cancellations instead: {exc}"
            )
            orders = shop.orders_between(
                f"{day}T00:00:00+05:30", f"{tomorrow}T00:00:00+05:30"
            )
            counts, gmv = order_hours(
                orders, day, cfg["orders"]["exclude_name_regex"]
            )
        today_arr = {
            "orders": counts,
            "gmv": gmv,
            "sessions": [0] * 24,
            "atc": [0] * 24,
        }
        try:
            s, a, _ = shop.sessions_hourly(day)
            today_arr.update(sessions=s, atc=a, sessions_ok=True)
        except Exception as exc:
            today_arr["sessions_ok"] = False
            unavailable["shopify_sessions"] = f"Shopify sessions: {exc}"
        inp["today"] = today_arr
        # Perf. sessions so far, saved on every run: Shopify cannot split
        # yesterday's sessions by hour and UTM, so the saved runs are what
        # today is compared with (same time yesterday, typical days)
        snaps = store.get_json("cache/live/perf_sessions.json") or {}
        try:
            sd = shop.sessions_day(day, cfg["sessions"]["breakdown_limit"])
            perf = report_perf_sessions(sd["rows"], day, aware_ids, known_ids, cfg)
            inp["session_rows"] = sd["rows"]
            t_now = round(now.hour + now.minute / 60, 3)
            snaps[day] = [x for x in snaps.get(day, []) if x[0] < t_now] + [[t_now, perf]]
            keep = sorted(snaps)[-cfg["live"]["history"]["days"]:]
            snaps = {d: snaps[d] for d in keep}
            store.put_json("cache/live/perf_sessions.json", snaps)
            inp["perf_sessions"] = {"value": perf, "truncated": sd.get("truncated")}
        except Exception as exc:
            unavailable["perf_sessions"] = f"Shopify sessions by UTM: {exc}"
        inp["perf_snapshots"] = snaps
        chans = None
        try:  # App vs Web: the app's orders by hour; never stops the live page
            chans = channel_hours(cfg, store, shop, now, notes)
            if chans:
                inp["channels"] = {"tags": chans["tags"], "today": chans["today"]}
        except Exception as exc:
            notes["channels"] = f"App orders by hour not updated: {type(exc).__name__}: {exc}"
        try:  # past days for "compare with a past day"; never stops the live page
            history(cfg, store, shop, now, inp["base"], inp["phases"], snaps, notes,
                    inp.get("plan_actuals"),
                    same_time_spend(store.get_json(ADS_HOURS_PATH) or {}, inp.get("plan_actuals"),
                                    store.get_json("cache/live/spend_snaps.json") or {}),
                    chans)
        except Exception as exc:
            notes["history"] = f"Past days for comparison not updated: {exc}"
    except Exception as exc:
        unavailable["shopify_orders"] = f"Shopify API: {exc}"

    # Today fixes (flag today_fixes_v2): extra reads only when the flag is on
    if shop is not None and features.on("today_fixes_v2", store):
        try:
            inp["v2"] = collect_v2(cfg, store, shop, now, inp, aware_ids, known_ids)
        except Exception as exc:  # never stops the live page
            notes["v2"] = f"Today fixes data not updated: {type(exc).__name__}: {exc}"

    # GoKwik: latest load per day, last 8 days plus today
    try:
        rows = bq.run(
            "gokwik_live",
            start_date=today - dt.timedelta(days=8),
            end_date=today,
        )
        inp["gokwik"] = {"rows": {r["date"]: r for r in rows}}
    except Exception as exc:
        unavailable["gokwik"] = f"BigQuery: {exc}"

    # Meta, campaign level, yesterday and today
    mcfg = cfg["meta"]
    token = secrets.get_secret(mcfg["token_secret"])
    if not token:
        unavailable["meta"] = "Meta system-user token not in Secret Manager"
    else:
        try:
            # reach is not shown on Today: leaving it out makes the query
            # lighter for Meta
            inp["meta_rows"] = meta.fetch_all(
                token, mcfg, yesterday, day, level="campaign", reach=False, patience="short"
            )
        except Exception as exc:
            # Meta keeps failing the full request: spend alone (no purchase
            # actions) still gives Performance spend and Blended ROAS
            try:
                inp["meta_rows"] = meta.fetch_all(
                    token, mcfg, yesterday, day, level="campaign", reach=False,
                    patience="short", spend_only=True,
                )
                notes["meta_spend_only"] = (
                    f"Meta purchases could not be read ({exc}); Meta spend is shown, "
                    "Meta ROAS and purchase value are not"
                )
            except Exception as exc2:
                unavailable["meta"] = f"Meta API: {exc} (spend alone also failed: {exc2})"

    gcfg = cfg["google_ads"]
    creds = {
        "client_id": secrets.get_secret(gcfg["client_id_secret"]),
        "client_secret": secrets.get_secret(gcfg["client_secret_secret"]),
        "refresh_token": secrets.get_secret(gcfg["refresh_token_secret"]),
    }
    if not all(creds.values()):
        unavailable["google"] = (
            "Google Ads API credentials not in Secret Manager"
        )
    else:
        try:
            inp["google_rows"] = google_ads.fetch_daily(
                gcfg, creds, yesterday, day
            )
        except Exception as exc:
            unavailable["google"] = f"Google Ads API: {exc}"
        # nothing for today yet: reporting late, or not running at all?
        if "google_rows" in inp and not any(r["date"] == day for r in inp["google_rows"]):
            try:
                inp["google_serving"] = google_ads.serving(gcfg, creds)
            except Exception as exc:
                notes["google_serving"] = f"Google Ads serving status could not be read: {exc}"
    # Today fixes: spend per hour today (Meta and Google, from their APIs)
    if "v2" in inp:
        ah: dict = {"errors": {}}
        if token:
            try:
                ah["meta"] = meta.fetch_hourly(token, mcfg, day)
            except Exception as exc:
                ah["errors"]["meta"] = f"Meta API: {exc}"
        else:
            ah["errors"]["meta"] = "Meta token not in Secret Manager"
        if all(creds.values()):
            try:
                ah["google"] = google_ads.fetch_hourly(gcfg, creds, day)
            except Exception as exc:
                ah["errors"]["google"] = f"Google Ads API: {exc}"
        else:
            ah["errors"]["google"] = "Google Ads credentials not in Secret Manager"
        inp["v2"]["ads_hourly"] = ah
    # past days' spend by hour (final), for comparing with a picked day at
    # the same time of day; never stops the live page
    if token and all(creds.values()):
        try:
            update_past_ads_hours(store, cfg, now, token, creds, set(inp.get("google_aware_ids") or []), notes)
        except Exception as exc:
            notes["ads_hours_past"] = f"Past days' spend by hour not updated: {type(exc).__name__}: {exc}"
    return inp


# the media plan's channel blocks that are neither Meta nor Google: their
# actual spend for a past day is spread over its hours by the clock
OTHER_SPEND_BLOCKS = ("reddit", "crm_flow", "crm_broadcast", "affiliate")
ADS_HOURS_PATH = "cache/live/ads_hours_past.json"


def perf_by_hour(rows: list[dict] | None, scfg: dict, aware: set) -> list[float]:
    """Sales-campaign spend per hour (awareness and Reach left out), as the
    Performance spend card counts it."""
    out = [0.0] * 24
    for r in rows or []:
        if _kind(r.get("campaign_name") or "", r.get("campaign_id"), scfg, aware) == "perf" and 0 <= r["hour"] <= 23:
            out[r["hour"]] += r["spend"]
    return [round(x, 2) for x in out]


def update_past_ads_hours(
    store, cfg: dict, now: dt.datetime, token: str, creds: dict, aware: set, notes: dict
) -> dict:
    """Meta and Google sales-campaign spend per hour of past days, from the
    platforms' own hourly reports once the day is over (final numbers).
    Yesterday is read again once after 09:00, when both have settled; older
    days are filled a few per run, newest first, back `spend_rebuild_days`."""
    lcfg = cfg["live"]["history"]
    cache = store.get_json(ADS_HOURS_PATH) or {}
    today = now.date()
    y = (today - dt.timedelta(days=1)).isoformat()
    todo = []
    c = cache.get(y)
    if not c or (now.hour >= 9 and c.get("at", "") < f"{today.isoformat()}T09:00"):
        todo.append(y)
    for k in range(2, lcfg.get("spend_rebuild_days", 60) + 1):
        d = (today - dt.timedelta(days=k)).isoformat()
        if d not in cache:
            todo.append(d)
    scfg = cfg["sessions"]
    done = 0
    for d in todo[: lcfg.get("spend_rebuild_per_run", 3)]:
        try:
            m = perf_by_hour(meta.fetch_hourly(token, cfg["meta"], d), scfg, set())
            g = perf_by_hour(google_ads.fetch_hourly(cfg["google_ads"], creds, d), scfg, aware)
        except Exception as exc:
            notes["ads_hours_past"] = f"Past days' spend by hour not updated ({d}): {exc}"
            break
        cache[d] = {"meta": m, "google": g, "at": now.isoformat(timespec="minutes")}
        done += 1
    if done:
        keep = sorted(cache)[-(lcfg.get("spend_rebuild_days", 60) + 1):]
        store.put_json(ADS_HOURS_PATH, {d: cache[d] for d in keep})
    return cache


def same_time_spend(ads_hours: dict, plan_actuals: dict | None, snaps: dict) -> dict:
    """{date: [[hour, Performance spend so far], ...]} for comparing today
    with a past day at the same time of day. A day the team has filled in the
    media plan is rebuilt from Meta's and Google's final hourly spend (sales
    campaigns) plus its actual Reddit, CRM and affiliate spend spread by the
    clock, every quarter hour; other days keep what the live tab saved on
    the day, which is wrong when a platform was reporting late or failing
    (14 Dec 2026: Meta's API failed all day)."""
    out = dict(snaps or {})
    for d, c in (ads_hours or {}).items():
        if not plan_actual_day(plan_actuals, d):
            continue
        blocks = (plan_actuals or {}).get(d) or {}
        other = sum(((blocks.get(k) or [0])[0] or 0) for k in OTHER_SPEND_BLOCKS)
        hourly = [c["meta"][h] + c["google"][h] + other / 24 for h in range(24)]
        pts, run = [], 0.0
        for h in range(24):
            for q in (0.25, 0.5, 0.75, 1.0):
                pts.append([round(h + q, 2), round(run + hourly[h] * q, 2)])
            run += hourly[h]
        out[d] = pts
    return out


def save_spend_snapshot(store, cfg: dict, now: dt.datetime, page: dict) -> None:
    """Performance spend so far, kept on every run (as Perf sessions are), so
    a later day can be compared with this one at the same time of day."""
    try:
        it = next((i for g in (page.get("scorecard") or {}).get("groups", []) for i in g["items"]
                   if i["key"] == "total_spend"), None)
        if not it or it.get("value") is None:
            return
        day = now.date().isoformat()
        t_now = round(now.hour + now.minute / 60, 3)
        snaps = store.get_json("cache/live/spend_snaps.json") or {}
        snaps[day] = [x for x in snaps.get(day, []) if x[0] < t_now] + [[t_now, round(it["value"], 2)]]
        keep = sorted(snaps)[-cfg["live"]["history"]["days"]:]
        store.put_json("cache/live/spend_snaps.json", {d: snaps[d] for d in keep})
    except Exception:  # never fail the live page over the comparison store
        pass


def run() -> int:
    cfg = settings.config()
    store = default_store()
    now = dt.datetime.now(IST)
    inp = collect(cfg, store, now)
    page = build(inp, cfg, now)
    store.put_json("pages/live.json", page)
    save_spend_snapshot(store, cfg, now, page)
    alert_not_serving(store, page, now)
    alerts.log(
        "Live refresh finished",
        unavailable=list(page["unavailable"]),
        at=page["generated_at"],
    )
    return 0


def alert_not_serving(store, page: dict, now: dt.datetime) -> bool:
    """Email once a day when an ad platform says it is not running at all
    (the dashboard's usual alert route). Returns whether one was sent."""
    msg = (page.get("google") or {}).get("alert")
    if not msg:
        return False
    sent = store.get_json("status/live_alerts.json") or {}
    if sent.get("google_not_serving") == now.date().isoformat():
        return False
    alerts.send(f"Asaya dashboard: Google Ads is not running ({now:%d %b %H:%M} IST)",
                [msg, "Google spend counts as ₹0 on the Today tab until campaigns serve again."])
    store.put_json("status/live_alerts.json", {**sent, "google_not_serving": now.date().isoformat()})
    return True


def _alert_crash(exc: Exception) -> None:
    now = dt.datetime.now(IST)
    try:
        store = default_store()
        last = (store.get_json("status/live_crash.json") or {}).get("alerted")
        if last and (now - dt.datetime.fromisoformat(last)) < dt.timedelta(
            hours=3
        ):
            return
        store.put_json("status/live_crash.json", {"alerted": now.isoformat()})
    except Exception:
        pass
    alerts.send(
        f"Asaya dashboard: the live refresh crashed at {now:%H:%M} IST",
        [
            f"{type(exc).__name__}: {str(exc)[:400]}",
            "The Today tab keeps showing the last good refresh and says how old it is.",
        ],
    )


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    try:
        return run()
    except Exception as exc:
        _alert_crash(exc)
        raise


if __name__ == "__main__":
    sys.exit(main())
