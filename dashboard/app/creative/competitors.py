"""The Competitor sub-tab: the followed brands' live Meta ads in India.

Where the ads come from, behind one interface (each gives a "sync document"):
  api        Meta's own ads_archive endpoint, tried by the Creative job once a
             week. Outside the EU it may refuse, or answer with nothing, for
             ordinary commercial ads; then it changes nothing.
  connector  the Meta Ads connector in Claude Code (/sync-competitors), saved
             as one file and uploaded on the tab.

What the connector gives per page: the number of live ads, the newest 50 of
them (headline, launch time, link) and, per theme in config.json ->
creative.competitor_themes, how many live ads mention it. No spend,
impressions, media, body copy, CTA, landing page, format or video length.
Meta drops most stopped ads in India from the library altogether.

Every sync is kept for good under creative/competitors/raw/ and never
overwritten; creative/competitors/ledger.json is folded from them and can be
rebuilt at any time. What can honestly be said from the newest 50:

  pace       launches per day = ads in the newest list ÷ the days it spans.
  est. life  live ads ÷ launches per day: how long an ad stays live on
             average if the brand's live count is steady.
  stopped    an ad is known to have stopped only when Meta lists it as
             inactive, or when it is missing from a newer list that reaches
             back past its launch. Older ads that simply dropped off the
             newest 50 are "not seen since", not "stopped".
  survival   from ads whose fate at day 14 / 30 is known; shown only with
             enough of them.
"""

from __future__ import annotations

import datetime as dt
import re
import statistics

from .engine import _div

RAW = "creative/competitors/raw/{}/{}.json"
LEDGER = "creative/competitors/ledger.json"
TYPES = "creative/competitors/types.json"
STATUS = "status/creative_competitors.json"
BOARDS = "creative_boards"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STATUSES = ("ACTIVE", "INACTIVE")
MAX_ADS, MAX_BYTES = 5000, 3_000_000
MEDIA = ("video", "image_and_meme", "image", "meme", "none")  # Meta's Ad Library filter, by its own names
MAX_MARKS = 5000
MIN_FATES = 10  # known fates a survival figure needs
GROUPS = {"product": "Product and body area", "claim": "Claim and angle", "offer": "Offer"}
PULSE = {"velocity": 0.30, "survival": 0.25, "format": 0.15, "coverage": 0.30}


def _iso(v) -> str | None:
    """Meta's unix seconds, or an ISO date, as an IST timestamp."""
    try:
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return dt.datetime.fromtimestamp(v, IST).isoformat(timespec="seconds")
        if isinstance(v, str) and v:
            d = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
            return (d if d.tzinfo else d.replace(tzinfo=IST)).astimezone(IST).isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _headline(v) -> str:
    """One headline: carousels repeat it as "a | a | a"."""
    parts = [" ".join(p.split()).strip('"“” ') for p in str(v or "").split(" | ")]
    return " | ".join(dict.fromkeys(p for p in parts if p))[:200]


def clean(doc, ccfg: dict, now: dt.datetime | None = None) -> dict:
    """A sync document with only what we use, checked field by field: the file
    comes from outside. Raises ValueError with a message for the person."""
    now = now or dt.datetime.now(IST)
    if not isinstance(doc, dict) or not isinstance(doc.get("pages"), dict):
        raise ValueError("This is not a competitor sync file")
    at = _iso(doc.get("synced_at"))
    if at is None or dt.datetime.fromisoformat(at) > now + dt.timedelta(hours=1):
        raise ValueError("The file has no usable sync time")
    follow = {c["page_id"] for c in ccfg["competitors"]}
    themes = {t["term"] for t in ccfg["competitor_themes"]}
    out: dict = {"source": "api" if doc.get("source") == "api" else "connector", "synced_at": at, "pages": {}}

    def total(v):
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 10**7 else None

    def ads(raw, pid):
        res = []
        for a in (raw if isinstance(raw, list) else [])[:MAX_ADS]:
            if not isinstance(a, dict) or not re.fullmatch(r"\d{5,25}", str(a.get("id") or "")):
                continue
            if str(a.get("page_id") or pid) != pid:
                continue
            created = _iso(a.get("ad_creation_time")) or _iso(a.get("ad_delivery_start_time"))
            start = _iso(a.get("ad_delivery_start_time")) or created
            if start is None:
                continue
            rec = {"id": str(a["id"]), "title": _headline(a.get("ad_creative_link_title")), "created": created, "start": start}
            for k in ("body", "domain", "stop"):
                if a.get(k):
                    rec[k] = _iso(a[k]) if k == "stop" else " ".join(str(a[k]).split())[:600]
            res.append(rec)
        return res

    for pid, p in doc["pages"].items():
        if str(pid) not in follow or not isinstance(p, dict):
            continue
        rec: dict = {}
        for st in STATUSES:
            if isinstance(p.get(st), dict):
                rec[st] = {"total": total(p[st].get("total")), "ads": ads(p[st].get("ads"), str(pid))}
        th = p.get("themes") if isinstance(p.get("themes"), dict) else {}
        rec["themes"] = {t: {"total": total(x.get("total")), "ads": ads(x.get("ads"), str(pid))[:3]}
                         for t, x in th.items() if t in themes and isinstance(x, dict) and total(x.get("total")) is not None}
        if rec.get("ACTIVE") or rec["themes"]:
            out["pages"][str(pid)] = rec
    if not out["pages"]:
        raise ValueError("The file has no ads from the followed brands")
    return out


def fold(ledger: dict | None, doc: dict) -> dict:
    """The ledger with one more sync laid on it. Syncs must come in time order."""
    led = ledger or {"pages": {}}
    at = doc["synced_at"]
    for pid, p in doc["pages"].items():
        L = led["pages"].setdefault(pid, {"ads": {}, "syncs": [], "themes": {}})
        act = p.get("ACTIVE")
        if act:
            live = {a["id"] for a in act["ads"]}
            whole = act["total"] is not None and len(act["ads"]) >= act["total"]
            floor = min((a["created"] for a in act["ads"]), default=None)
            for a in act["ads"]:
                rec = L["ads"].setdefault(a["id"], {"first_seen": at})
                rec.update({k: v for k, v in a.items() if k != "id"}, last_live=at)
                rec.pop("stopped", None)
            for aid, rec in L["ads"].items():
                # the list is newest first: whatever is newer than its oldest ad must be on it
                if aid not in live and not rec.get("stopped") and act["ads"] and (whole or rec["created"] > floor):
                    rec["stopped"], rec["stopped_after"] = at, rec.get("last_live")
            span = None
            if act["ads"] and not whole:
                span = (dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(floor)).total_seconds() / 86400
            L["syncs"].append({"at": at, "source": doc["source"], "live": act["total"], "listed": len(act["ads"]),
                               "floor": floor, "whole": whole, "pace": _div(len(act["ads"]), max(span, 0.25)) if span else None})
        for a in (p.get("INACTIVE") or {}).get("ads", []):
            rec = L["ads"].setdefault(a["id"], {"first_seen": at})
            rec.update({k: v for k, v in a.items() if k != "id"})
            if not rec.get("stopped"):
                # first seen already stopped: when it stopped is not known
                rec["stopped"], rec["stopped_after"] = at, rec.get("last_live")
        for t, x in p["themes"].items():
            L["themes"].setdefault(t, []).append({"at": at, "total": x["total"], "ads": x["ads"]})
            L["themes"][t] = L["themes"][t][-60:]
    led["synced_at"] = at
    return led


def save(store, doc: dict, user: str) -> dict:
    """Keeps the raw sync for good and folds it in. Raises ValueError for a
    sync that is already there or older than the latest one."""
    led = store.get_json(LEDGER)
    if led and doc["synced_at"] <= led.get("synced_at", ""):
        raise ValueError(f"The tab already has a sync from {led['synced_at'][:16].replace('T', ' ')} IST, as new as this file or newer")
    stamp = doc["synced_at"][:19].replace(":", "")
    path = RAW.format(stamp[:7], f"{stamp}_{doc['source']}")
    if store.get_json(path) is not None:
        raise ValueError("This sync is already saved")
    store.put_json(path, {**doc, "saved_by": user, "saved_at": dt.datetime.now(IST).isoformat(timespec="seconds")})
    led = fold(led, doc)
    store.put_json(LEDGER, led)
    return led


def mark(store, kind, ids, user: str, off: bool = False) -> dict:
    """Puts a media type on ads, or takes it off. An ad can hold several: one
    with a video version and an image version is under both at Meta. Ads the
    ledger does not have yet are kept too, for when a sync brings them."""
    if kind not in MEDIA:
        raise ValueError("Unknown media type")
    good = list(dict.fromkeys(i for i in ids if isinstance(i, str) and re.fullmatch(r"\d{5,25}", i))) if isinstance(ids, list) else []
    if not good or len(good) > MAX_MARKS:
        raise ValueError("No Library IDs in that text" if not good else f"Over {MAX_MARKS} ads at once")
    doc = store.get_json(TYPES) or {"ads": {}}
    have = set()
    for p in ((store.get_json(LEDGER) or {}).get("pages") or {}).values():
        have.update(p["ads"], (a["id"] for h in p["themes"].values() for a in h[-1]["ads"]))
    changed = []
    for i in good:
        cur = doc["ads"].get(i, [])
        if (kind in cur) != off:
            continue
        changed.append(i)
        new = [k for k in cur if k != kind] if off else sorted([*cur, kind])
        if new:
            doc["ads"][i] = new
        else:
            doc["ads"].pop(i, None)
    doc.update(updated_by=user, updated_at=dt.datetime.now(IST).isoformat(timespec="seconds"))
    store.put_json(TYPES, doc)
    return {"ads": len(good), "listed": sum(i in have for i in good), "changed": changed}


def _age(start: str, at: str) -> int:
    return max(0, (dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(start)).days)


def survival(ads: dict[str, dict], days: int) -> dict:
    """Share still live `days` after launch, over ads whose fate is known."""
    lived = died = 0
    for a in ads.values():
        if a.get("last_live") and _age(a["start"], a["last_live"]) >= days:
            lived += 1
        elif a.get("stopped") and a.get("stopped_after") and _age(a["start"], a["stopped"]) <= days:
            died += 1
    n = lived + died
    return {"known": n, "share": lived / n if n >= MIN_FATES else None}


def _titles(live: list[dict]) -> list[dict]:
    by: dict[str, list[dict]] = {}
    for a in live:
        if a["title"]:
            by.setdefault(a["title"].casefold(), []).append(a)
    rows = [{"title": xs[0]["title"], "ads": len(xs), "ids": [x["id"] for x in xs[:20]]} for xs in by.values()]
    return sorted(rows, key=lambda r: -r["ads"])


def brand(rec: dict, L: dict, ccfg: dict) -> dict:
    """One brand's page from its ledger."""
    ads = L["ads"]
    last = L["syncs"][-1] if L["syncs"] else None
    at = last["at"] if last else None
    live = [{"id": i, **a} for i, a in ads.items() if at and a.get("last_live") == at and not a.get("stopped")]
    live.sort(key=lambda a: a["start"], reverse=True)
    # launches come in batches: average the pace over the last two weeks' syncs
    paces = [s["pace"] for s in L["syncs"] if s["pace"] and _age(s["at"], at) <= 14]
    pace = sum(paces) / len(paces) if paces else None
    prev = next((s for s in reversed(L["syncs"][:-1]) if at and _age(s["at"], at) >= 6), None)
    themes = {}
    for t in ccfg["competitor_themes"]:
        h = L["themes"].get(t["term"])
        if h:
            themes[t["term"]] = {"total": h[-1]["total"], "at": h[-1]["at"], "ads": h[-1]["ads"],
                                 "share": _div(h[-1]["total"], last["live"]) if last and last["live"] else None}
    new = {}
    for n in (7, 14):
        # exact only when the list reaches back that far
        known = [a for a in ads.values() if at and _age(a["start"], at) < n]
        new[str(n)] = {"n": len(known), "at_least": not (last and (last["whole"] or _age(last["floor"], at) >= n))} if last and last["listed"] else None
    ages = [_age(a["start"], at) for a in live]
    return {
        "brand": rec["brand"], "page": rec["page"], "page_id": rec["page_id"], "own": bool(rec.get("own")),
        "at": at, "live": last and last["live"], "live_before": prev and {"at": prev["at"], "live": prev["live"]},
        "listed": last["listed"] if last else 0, "span_days": _div(last["listed"], last["pace"]) if last and last["pace"] else None,
        "pace": pace, "life": _div(last["live"], pace) if last and pace and last["live"] else None,
        "new": new, "stopped_seen": sum(1 for a in ads.values() if a.get("stopped") and a.get("stopped_after")),
        "survival": {str(n): survival(ads, n) for n in (14, 30)},
        "oldest_days": max(ages, default=None), "tracked": len(ads),
        "headlines": _titles(live)[:15], "no_headline": sum(1 for a in live if not a["title"]),
        "themes": themes,
        "history": [{"at": s["at"], "live": s["live"], "pace": s["pace"]} for s in L["syncs"][-60:]],
    }


def gaps(brands: list[dict], ccfg: dict) -> list[dict]:
    """Per theme: how many live ads each brand has, against ours. Ranked by how
    many brands run it and how much of their live ads it is."""
    own = next((b for b in brands if b["own"]), None)
    rows = []
    for t in ccfg["competitor_themes"]:
        them = [b for b in brands if not b["own"] and t["term"] in b["themes"]]
        if not them:
            continue
        mine = own["themes"].get(t["term"]) if own else None
        run = [b for b in them if b["themes"][t["term"]]["total"]]
        shares = [b["themes"][t["term"]]["share"] or 0 for b in them]
        avg = sum(shares) / len(shares)
        ours = mine["share"] if mine else None
        if mine is None:
            verdict = None
        elif not run:
            verdict = "Only Asaya" if mine["total"] else "Nobody runs it"
        elif not mine["total"]:
            verdict = "Gap"
        elif ours is not None and ours < avg / 2:
            verdict = "Thin"
        else:
            verdict = "Covered"
        rows.append({**t, "group_label": GROUPS[t["group"]], "ours": mine and {"total": mine["total"], "share": ours},
                     "brands": sorted(({"brand": b["brand"], "total": b["themes"][t["term"]]["total"],
                                        "share": b["themes"][t["term"]]["share"]} for b in them), key=lambda x: -x["total"]),
                     "running": len(run), "share": avg, "verdict": verdict,
                     "examples": [{**a, "brand": b["brand"]} for b in sorted(run, key=lambda b: -b["themes"][t["term"]]["total"])
                                  for a in b["themes"][t["term"]]["ads"][:1]][:5]})
    order = {"Gap": 0, "Thin": 1, "Covered": 2, "Only Asaya": 3, "Nobody runs it": 4, None: 5}
    rows.sort(key=lambda r: (order[r["verdict"]], -r["running"], -r["share"]))
    return rows


def pulse(brands: list[dict], ccfg: dict) -> None:
    """0-100 against the followed brands' median (the median scores 50); parts
    without data are left out, the rest re-weighted, and the tab says which."""
    offer_claim = [t["term"] for t in ccfg["competitor_themes"] if t["group"] in ("offer", "claim")]

    def part(b, k):
        if k == "velocity":
            return b["pace"]
        if k == "survival":
            return b["survival"]["30"]["share"]
        if k == "coverage":
            have = [b["themes"][t]["total"] for t in offer_claim if t in b["themes"]]
            return sum(1 for x in have if x) / len(have) if have else None
        return None  # formats: neither source says what an ad looks like

    vals = {k: [part(b, k) for b in brands] for k in PULSE}
    for i, b in enumerate(brands):
        parts, got = [], 0.0
        for k, w in PULSE.items():
            others = [v for v, x in zip(vals[k], brands) if v is not None and not x["own"]]
            med = statistics.median(others) if len(others) >= 2 else None
            v = vals[k][i]
            score = min(100.0, 50 * v / med) if v is not None and med else None
            parts.append({"part": k, "weight": w, "score": score, "value": v, "median": med})
            got += w if score is not None else 0
        b["pulse"] = {"parts": parts, "weight": got,
                      "score": round(sum(p["score"] * p["weight"] for p in parts if p["score"] is not None) / got) if got else None}


def feed(ledger: dict, ccfg: dict, types: dict | None = None) -> list[dict]:
    """Every ad ever listed, with what is known of it. types: TYPES."""
    out, marked = [], (types or {}).get("ads") or {}
    for c in ccfg["competitors"]:
        L = ledger["pages"].get(c["page_id"])
        if not L or not L["syncs"]:
            continue
        at = L["syncs"][-1]["at"]
        extra = {a["id"]: a for h in L["themes"].values() for a in h[-1]["ads"]}
        for aid, a in {**extra, **L["ads"]}.items():
            tracked = aid in L["ads"]
            state = "Live" if not tracked or (a.get("last_live") == at and not a.get("stopped")) else "Stopped" if a.get("stopped") else "Not seen since"
            seen = at if state == "Live" else a.get("last_live")
            out.append({"id": aid, "brand": c["brand"], "own": bool(c.get("own")), "title": a["title"], "start": a["start"],
                        "state": state, "seen": seen, "days": _age(a["start"], seen) if seen else None, "types": marked.get(aid, []),
                        **{k: a[k] for k in ("body", "domain") if a.get(k)}})
    return out


def view(ledger: dict | None, ccfg: dict, types: dict | None = None) -> dict:
    themes = ccfg["competitor_themes"]
    follow = [{k: c.get(k) for k in ("brand", "page", "page_id")} | {"own": bool(c.get("own"))} for c in ccfg["competitors"]]
    if not ledger or not ledger.get("pages"):
        return {"synced_at": None, "follow": follow, "brands": [], "gaps": [], "feed": [], "themes": themes}
    brands = [brand(c, ledger["pages"][c["page_id"]], ccfg) for c in ccfg["competitors"] if c["page_id"] in ledger["pages"]]
    pulse(brands, ccfg)
    return {"synced_at": ledger["synced_at"], "follow": follow, "brands": brands, "gaps": gaps(brands, ccfg),
            "feed": feed(ledger, ccfg, types), "themes": themes, "min_fates": MIN_FATES}


# ------------------------------------------------------------- ads_archive
def from_api(token: str, cfg: dict, now: dt.datetime) -> tuple[dict | None, str]:
    """Every live ad per followed page from Meta's ads_archive, or (None, why).
    A page answered with nothing is left out, never read as "no live ads"."""
    from .. import meta
    from .meta_pull import _base

    pages: dict[str, dict] = {}
    for c in cfg["creative"]["competitors"]:
        rows = meta._pages(f"{_base(cfg)}/ads_archive", {
            "access_token": token, "search_page_ids": f"[{c['page_id']}]", "ad_reached_countries": '["IN"]',
            "ad_type": "ALL", "ad_active_status": "ACTIVE", "limit": 250,
            # no ad_snapshot_url: Meta puts the access token in it
            "fields": "id,page_id,ad_creation_time,ad_delivery_start_time,ad_creative_link_titles,ad_creative_bodies,ad_creative_link_captions",
        })
        if rows:
            first = lambda r, k: (r.get(k) or [None])[0]  # noqa: E731
            pages[c["page_id"]] = {"ACTIVE": {"total": len(rows), "ads": [
                {"id": r.get("id"), "page_id": r.get("page_id"), "ad_creation_time": r.get("ad_creation_time"),
                 "ad_delivery_start_time": r.get("ad_delivery_start_time"), "ad_creative_link_title": first(r, "ad_creative_link_titles"),
                 "body": first(r, "ad_creative_bodies"), "domain": first(r, "ad_creative_link_captions")} for r in rows]}}
    if not pages:
        return None, "Meta's ads_archive answered with no ads for any followed brand (it covers ordinary ads only in some countries)"
    return clean({"source": "api", "synced_at": now.isoformat(), "pages": pages}, cfg["creative"], now), "ok"


def job_step(store, token: str, cfg: dict, now: dt.datetime, log: list, every_days: int = 7) -> None:
    """Tries the API once a week; daily once it has worked. A refusal is
    noted, not an error: the uploads carry the tab."""
    st = store.get_json(STATUS) or {}
    last = st.get("api_tried_at")
    wait = 1 if st.get("api_ok") else every_days
    if last and (now.date() - dt.datetime.fromisoformat(last).date()).days < wait:
        return
    st["api_tried_at"] = now.isoformat(timespec="seconds")
    try:
        doc, why = from_api(token, cfg, now)
        if doc:
            save(store, doc, "creative job")
        st.update(api_ok=bool(doc), api_said=why)
    except Exception as exc:
        st.update(api_ok=False, api_said=f"{type(exc).__name__}: {exc}"[:300])
    store.put_json(STATUS, st)
    log.append(f"ad library api: {st['api_said']}")


# ------------------------------------------------------------------ boards
def boards(db) -> list[dict]:
    return sorted(({"id": k, **v} for k, v in db.all(BOARDS).items() if not v.get("deleted")), key=lambda b: b["name"].casefold())


def board_save(db, raw, user: str) -> list[dict]:
    """{name, ad, on}: puts an ad on, or takes it off, a named board."""
    from . import docs

    name = " ".join(str((raw or {}).get("name") or "").split())[:60]
    ad = str((raw or {}).get("ad") or "")
    if not name or not re.fullmatch(r"\d{5,25}", ad):
        raise ValueError("A board needs a name and an ad")
    did = docs.key_id(name.casefold())
    rec = db.get(BOARDS, did) or {"name": name, "ads": []}
    ads = [a for a in rec["ads"] if a != ad]
    if raw.get("on", True):
        ads = [ad, *ads][:500]
    db.put(BOARDS, did, {"name": rec["name"], "ads": ads, "updated_by": user, "updated_at": docs.now(), "deleted": not ads},
           user, "board", {"board": rec["name"], "ad": ad, "on": bool(raw.get("on", True))})
    return boards(db)
