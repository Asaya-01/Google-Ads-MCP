"""Meta Marketing API pull for the two allowlisted ad accounts only.

The allowlist lives in config.json (meta.accounts); any other account ID is
refused here, so Offers, marketplace, partner and agency accounts can never be
pulled by accident. Results are cached per day in the snapshot store and
never written to BigQuery.
"""

from __future__ import annotations

import datetime as dt
import json
import time

import requests

FIELDS = (
    "date_start,account_id,campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,"
    "spend,impressions,clicks,reach,frequency,actions,action_values"
)

# Funnel actions kept from the `actions` array we already receive. Each list
# is in priority order and only the first type present is used: Meta reports
# the same number under several names (landing_page_view and
# omni_landing_page_view; add_to_cart, the pixel's and omni_add_to_cart), so
# adding them up would double count.
ACTION_TYPES = {
    "link_clicks": ["link_click"],
    "lpv": ["landing_page_view", "omni_landing_page_view"],
    "atc": ["omni_add_to_cart", "add_to_cart", "offsite_conversion.fb_pixel_add_to_cart"],
    "video_3s": ["video_view"],
}


SPEND_FIELDS = "date_start,account_id,campaign_id,campaign_name,spend,impressions,clicks"


def _fields(level: str, reach: bool, spend_only: bool = False) -> str:
    if spend_only:
        return SPEND_FIELDS
    f = FIELDS if level == "ad" else FIELDS.replace("adset_id,adset_name,ad_id,ad_name,", "")
    return f if reach else f.replace(",reach,frequency", "")


class MetaError(RuntimeError):
    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


# Error codes Meta documents as temporary (unknown error, service
# unavailable, rate limits, "reduce the amount of data"): worth asking again,
# and for Insights worth asking in smaller pieces or as a background report.
TRANSIENT_CODES = {1, 2, 4, 17, 32, 341, 613, 80000, 80003, 80004}
TRANSIENT_WORDS = ("temporarily unavailable", "reduce the amount of data", "please retry", "try again")

# waits between attempts and while a background report runs (seconds)
RETRY_WAITS = (5, 15, 45)
ASYNC_POLL = 10
ASYNC_TIMEOUT = 300
SHORT_WAITS = (3, 10)
SHORT_ASYNC_TIMEOUT = 90


def _error(err: dict) -> MetaError:
    """A readable error that keeps what Meta needs to trace it."""
    msg = err.get("error_user_msg") or err.get("message") or "Meta API error"
    bits = [f"code {err['code']}" if "code" in err else ""]
    if err.get("error_subcode"):
        bits.append(f"subcode {err['error_subcode']}")
    if err.get("fbtrace_id"):
        bits.append(f"trace {err['fbtrace_id']}")
    detail = ", ".join(b for b in bits if b)
    transient = bool(err.get("is_transient")) or err.get("code") in TRANSIENT_CODES or any(
        w in str(err.get("message", "")).lower() for w in TRANSIENT_WORDS
    )
    return MetaError(f"{msg} ({detail})" if detail else msg, transient=transient)


def _call(
    url: str, params: dict | None, method: str = "get", waits: tuple = None, data: dict | None = None
) -> dict:
    """One Graph API call. Asks again after a wait when Meta says the
    failure is temporary (HTTP 5xx or 429, or an error body Meta marks as
    transient), and raises MetaError once it gives up."""
    waits = RETRY_WAITS if waits is None else waits
    err: MetaError | None = None
    for attempt in range(len(waits) + 1):
        if attempt:
            time.sleep(waits[attempt - 1])
        try:
            extra = {"data": data} if data is not None else {}
            resp = requests.request(method, url, params=params, timeout=120, **extra)
        except requests.RequestException as exc:
            # the exception text can carry the URL, token included: name
            # the kind of failure only
            err = MetaError(
                f"Meta API could not be reached ({type(exc).__name__})", transient=True
            )
            continue
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if isinstance(body, dict) and "error" in body:
            err = _error(body["error"])
        elif resp.status_code >= 500 or resp.status_code == 429:
            err = MetaError(f"Meta API HTTP {resp.status_code}", transient=True)
        else:
            return body
        if not err.transient:
            raise err
    raise err  # type: ignore[misc]


def _pages(url: str, params: dict | None, waits: tuple = None) -> list[dict]:
    """Every row of a paged Graph API answer."""
    out: list[dict] = []
    while url:
        body = _call(url, params, waits=waits)
        out.extend(body.get("data", []))
        url = (body.get("paging") or {}).get("next")
        params = None  # the "next" URL already carries every parameter
    return out


def _async_rows(
    base: str, account_id: str, params: dict, waits: tuple = None, timeout: int = None
) -> list[dict]:
    """The same Insights query run as a background report, which Meta
    recommends when the direct query keeps failing."""
    q = {k: v for k, v in params.items() if k != "limit"}
    timeout = ASYNC_TIMEOUT if timeout is None else timeout
    job = _call(f"{base}/{account_id}/insights", q, method="post", waits=waits)
    run_id = job.get("report_run_id")
    if not run_id:
        raise MetaError("Meta background report did not start")
    token = {"access_token": params["access_token"]}
    waited = 0
    while True:
        st = _call(f"{base}/{run_id}", token, waits=waits)
        status = st.get("async_status")
        if status == "Job Completed" and int(st.get("async_percent_completion") or 0) >= 100:
            break
        if status in ("Job Failed", "Job Skipped"):
            raise MetaError(f"Meta background report: {status}", transient=True)
        if waited >= timeout:
            raise MetaError("Meta background report took too long", transient=True)
        time.sleep(ASYNC_POLL)
        waited += max(ASYNC_POLL, 1)
    return _pages(f"{base}/{run_id}/insights", {**token, "limit": 500}, waits=waits)


def _insights(
    base: str, account_id: str, params: dict, waits: tuple = None, async_timeout: int = None
) -> list[dict]:
    """Insights rows: asked directly first; if Meta keeps failing with a
    temporary error, asked again day by day in smaller pages, and as a last
    try as a background report."""
    url = f"{base}/{account_id}/insights"
    try:
        return _pages(url, params, waits)
    except MetaError as exc:
        if not exc.transient:
            raise
        first = exc
    tr = json.loads(params.get("time_range") or "{}")
    try:
        if tr.get("since") and tr.get("since") != tr.get("until"):
            d, end = tr["since"], tr["until"]
            out: list[dict] = []
            day = dt.date.fromisoformat(d)
            last = dt.date.fromisoformat(end)
            while day <= last:
                one = json.dumps({"since": day.isoformat(), "until": day.isoformat()})
                out.extend(_pages(url, {**params, "time_range": one, "limit": 100}, waits))
                day += dt.timedelta(days=1)
            return out
        return _pages(url, {**params, "limit": 100}, waits)
    except MetaError as exc:
        if not exc.transient:
            raise
    try:
        return _async_rows(base, account_id, params, waits, async_timeout)
    except MetaError as exc:
        raise MetaError(f"{first} (also failed day by day and as a background report: {exc})") from exc


def _first_action(entries: list[dict] | None, action_types: list[str]) -> float:
    """Value of the highest-priority purchase action type present. Only one
    type is used, because omni_purchase already includes the pixel purchase."""
    by_type = {e.get("action_type"): e.get("value") for e in entries or []}
    for t in action_types:
        if t in by_type:
            return float(by_type[t])
    return 0.0


def fetch_insights(
    token: str,
    cfg: dict,
    account_id: str,
    since: str,
    until: str,
    level: str = "ad",
    reach: bool = True,
    patience: str = "full",
    spend_only: bool = False,
) -> list[dict]:
    """Daily rows per ad (or campaign). spend_only=True asks for spend,
    impressions and clicks alone (campaign level), without the purchase
    actions: the live job's fallback when Meta keeps failing the full
    request; purchases and purchase value then come back as None. reach=False leaves out reach and
    frequency, the slowest fields for Meta to work out, where they are not
    used (the live Today pull). patience="short" waits less between tries
    and on a background report, for the live job, which must finish well
    inside its 15 minutes."""
    waits, async_timeout = (SHORT_WAITS, SHORT_ASYNC_TIMEOUT) if patience == "short" else (None, None)
    if account_id not in cfg["accounts"]:
        raise MetaError(f"{account_id} is not on the Meta account allowlist")
    params = {
        "level": level,
        "time_increment": 1,
        "time_range": json.dumps({"since": since, "until": until}),
        "fields": _fields(level, reach, spend_only),
        "limit": 500,
        "access_token": token,
    }
    rows: list[dict] = []
    base = f"https://graph.facebook.com/{cfg['graph_api_version']}"
    for r in _insights(base, account_id, params, waits, async_timeout):
        if spend_only:
            rows.append(
                {
                    "date": r["date_start"],
                    "account_id": account_id,
                    "account_name": cfg["accounts"][account_id],
                    "campaign_id": r.get("campaign_id"),
                    "campaign_name": r.get("campaign_name") or "",
                    "spend": float(r.get("spend") or 0),
                    "impressions": int(r.get("impressions") or 0),
                    "clicks": int(r.get("clicks") or 0),
                    "purchases": None,
                    "purchase_value": None,
                    "spend_only": True,
                }
            )
            continue
        rows.append(
            {
                "date": r["date_start"],
                "account_id": account_id,
                "account_name": cfg["accounts"][account_id],
                "campaign_id": r.get("campaign_id"),
                "campaign_name": r.get("campaign_name") or "",
                "adset_id": r.get("adset_id"),
                "adset_name": r.get("adset_name") or "",
                "ad_id": r.get("ad_id"),
                "ad_name": r.get("ad_name") or "",
                "spend": float(r.get("spend") or 0),
                "impressions": int(r.get("impressions") or 0),
                "clicks": int(r.get("clicks") or 0),
                "purchases": _first_action(
                    r.get("actions"), cfg["purchase_action_types"]
                ),
                "purchase_value": _first_action(
                    r.get("action_values"), cfg["purchase_action_types"]
                ),
                **{
                    k: _first_action(r.get("actions"), types)
                    for k, types in ACTION_TYPES.items()
                },
                # reach does not add up across days or rows: kept per
                # row for that row only
                "reach": int(r.get("reach") or 0),
            }
        )
    return rows


def fetch_hourly(token: str, cfg: dict, day: str) -> list[dict]:
    """Spend per campaign per hour of one day (the account's time zone,
    IST), for the two allowlisted accounts. Meta allows no other breakdown
    with the hourly one."""
    rows: list[dict] = []
    for account_id in cfg["accounts"]:
        url = f"https://graph.facebook.com/{cfg['graph_api_version']}/{account_id}/insights"
        params = {
            "level": "campaign",
            "time_range": json.dumps({"since": day, "until": day}),
            "breakdowns": "hourly_stats_aggregated_by_advertiser_time_zone",
            "fields": "campaign_id,campaign_name,spend",
            "limit": 500,
            "access_token": token,
        }
        for r in _pages(url, params, SHORT_WAITS):
            slot = str(r.get("hourly_stats_aggregated_by_advertiser_time_zone") or "")
            if not slot[:2].isdigit():
                continue
            rows.append({"account_id": account_id, "campaign_id": r.get("campaign_id"),
                         "campaign_name": r.get("campaign_name") or "", "hour": int(slot[:2]),
                         "spend": float(r.get("spend") or 0)})
    return rows


def fetch_all(
    token: str,
    cfg: dict,
    since: str,
    until: str,
    level: str = "ad",
    reach: bool = True,
    patience: str = "full",
    spend_only: bool = False,
) -> list[dict]:
    rows: list[dict] = []
    for account_id in cfg["accounts"]:
        rows.extend(
            fetch_insights(
                token, cfg, account_id, since, until, level, reach, patience, spend_only
            )
        )
    return rows


def day_total(token: str, cfg: dict, day: str) -> float:
    """Spend for one day straight from each account's own total (no campaign
    or ad breakdown), to check the row-level pull did not drop anything."""
    total = 0.0
    for account_id in cfg["accounts"]:
        url = (
            f"https://graph.facebook.com/{cfg['graph_api_version']}"
            f"/{account_id}/insights"
        )
        params = {
            "level": "account",
            "time_increment": 1,
            "time_range": json.dumps({"since": day, "until": day}),
            "fields": "date_start,spend",
            "access_token": token,
        }
        total += sum(float(r.get("spend") or 0) for r in _pages(url, params))
    return total


OBJECT_FIELDS = {
    "campaigns": "id,name,objective,effective_status,daily_budget,lifetime_budget,created_time",
    "adsets": "id,name,campaign_id,effective_status,daily_budget,lifetime_budget,created_time",
    "ads": "id,name,adset_id,campaign_id,effective_status,created_time",
}


def fetch_objects(token: str, cfg: dict) -> dict:
    """Status, budget and launch date of every campaign, ad set and ad in the
    allowlisted accounts (object reads, not Insights). Budgets come back in
    the account currency's minor unit (paise) and as 0 when not set; a
    campaign budget sits on the campaign, otherwise on its ad sets."""
    out: dict[str, dict] = {"campaigns": {}, "adsets": {}, "ads": {}}
    for account_id in cfg["accounts"]:
        for kind, fields in OBJECT_FIELDS.items():
            url = f"https://graph.facebook.com/{cfg['graph_api_version']}/{account_id}/{kind}"
            params = {"fields": fields, "limit": 500, "access_token": token}
            for o in _pages(url, params):
                rec = {
                    "account_id": account_id,
                    "status": o.get("effective_status"),
                    "created": (o.get("created_time") or "")[:10] or None,
                }
                for k in ("name", "objective", "campaign_id", "adset_id"):
                    if o.get(k):
                        rec[k] = o[k]
                for k in ("daily_budget", "lifetime_budget"):
                    v = int(o.get(k) or 0)
                    if v:
                        rec[k] = v / 100
                out[kind][o["id"]] = rec
    return out


def reach_for(
    token: str, cfg: dict, since: str, until: str, ad_ids: list[str] | None = None
) -> dict:
    """Unique reach and frequency over a whole period, for all ads or a set of
    ads (reach cannot be added up from days or rows, so every rollup asks
    Meta). Summed over the allowlisted accounts, which share no people-level
    de-duplication: across both accounts it is an upper bound."""
    reach = impressions = 0
    for account_id in cfg["accounts"]:
        params = {
            "level": "account",
            "time_range": json.dumps({"since": since, "until": until}),
            "fields": "reach,impressions",
            "access_token": token,
        }
        if ad_ids:
            params["filtering"] = json.dumps(
                [{"field": "ad.id", "operator": "IN", "value": ad_ids}]
            )
        url = f"https://graph.facebook.com/{cfg['graph_api_version']}/{account_id}/insights"
        # asked while someone waits on the page: one quick retry only
        for r in _pages(url, params, waits=(2,)):
            reach += int(r.get("reach") or 0)
            impressions += int(r.get("impressions") or 0)
    return {"reach": reach, "impressions": impressions, "frequency": impressions / reach if reach else None}
