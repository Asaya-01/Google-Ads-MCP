"""Every creative's Elemental tags, each with its value, source and
confidence. Sources, strongest first:

  manual      set by a person in the tab (Firestore creative_tags)
  meta        Meta's own field: CTA and copy length, never guessed
  name_parse  the ad name: SKU, creator, language, offer, and the concept map
  ai_vision   the tagging model, from the cover, frames, transcript and copy

A field nothing could fill is "Needs Asset Review" once the enrich job has
looked at the creative, and "Not tagged yet" before that.
"""

from __future__ import annotations

from . import docs

PENDING = "Not tagged yet"
COLL = "creative_tags"
MULTI = "Multiple, no single hero"
NAME_CONF = 0.9
_KIT = ("set", "kit")


def sku_labels(cfg: dict) -> list[str]:
    seen: dict[str, None] = {}
    for c in cfg["meta_view"]["sku_codes"]:
        if c["type"] != "range":
            seen.setdefault(c["display_name"])
    return [*seen, MULTI]


def allowed(dim: str, cfg: dict, ccfg: dict | None = None) -> list[str] | None:
    """The values a dimension may take, or None when it is free text."""
    v = (ccfg or cfg["creative"])["tags"]["dimensions"][dim]["values"]
    return sku_labels(cfg) if v == "sku" else v


def copy_length(body: str | None, ccfg: dict) -> str | None:
    words = len((body or "").split())
    if not words:
        return None
    lo, hi = ccfg["tags"]["copy_words"]
    short, medium, long_ = ccfg["tags"]["dimensions"]["copy"]["values"]
    return short if words < lo else medium if words <= hi else long_


def length_bucket(seconds: float | None, ccfg: dict) -> str | None:
    if not seconds:
        return None
    for top, label in ccfg["tags"]["length_buckets"]:
        if top is None or seconds < top + 0.5:
            return label
    return None


def top_ads(page: dict) -> dict[str, dict]:
    """{creative key: its biggest-spend ad} over the whole history."""
    spend = [0.0] * len(page["ads"])
    for ai, s in zip(page["rows"]["a"], page["rows"]["spend"]):
        spend[ai] += s or 0
    best: dict[str, tuple[float, dict]] = {}
    for i, a in enumerate(page["ads"]):
        cur = best.get(a["ckey"])
        if cur is None or spend[i] > cur[0]:
            best[a["ckey"]] = (spend[i], a)
    return {k: v[1] for k, v in best.items()}


def from_name(ad: dict, creative: dict, cfg: dict, ccfg: dict) -> dict[str, dict]:
    """The tags the ad name and Meta's own fields give."""
    out: dict[str, dict] = {}
    t = ccfg["tags"]
    names_ = {c["code"]: c for c in cfg["meta_view"]["sku_codes"]}
    concept_map = {k.upper(): v for k, v in t["concept_tags"].items()}

    def put(dim, value, source="name_parse", conf=NAME_CONF):
        if value and dim not in out:
            out[dim] = {"value": value, "source": source, "confidence": conf}

    code = ad.get("sku")
    rec = names_.get(code)
    if rec and rec["type"] != "range":
        put("hero", rec["display_name"])
    elif ad.get("sku_kind") == "multi" or "+" in str(code or ""):
        put("hero", MULTI)
    if rec and rec["type"] in _KIT or "+" in str(code or "") or ad.get("sku_kind") == "multi":
        put("category", "Combo/Bundle")
    elif rec:
        put("category", t["sku_category"].get(code))
    parsed = ad.get("tags") or {}
    for tok in str(ad.get("name") or "").split("_"):
        for dim, value in (concept_map.get(tok.upper()) or {}).items():
            if creative.get("format") == "Video" or not t["dimensions"][dim].get("video_only"):
                put(dim, value)
    put("creator", parsed.get("creator"))
    put("language", parsed.get("language"))
    if parsed.get("offer"):
        put("offer", parsed["offer"].get("type"))
    cta = creative.get("cta")
    put("cta", cta.replace("_", " ").capitalize() if cta else None, "meta", 1.0)
    put("copy", copy_length(creative.get("body"), ccfg), "meta", 1.0)
    return out


def index_rec(items: dict, ckey: str, creative: dict) -> dict | None:
    """What the enrich job knows of a creative, under any of its ids: the
    one whose video it could read, else a tagged one, else its own."""
    recs = [r for k in (ckey, *creative.get("members", [])) if (r := items.get(k))]
    return max(recs, key=lambda r: (r.get("state") == "tagged" and r.get("video") == "read", r.get("state") == "tagged"), default=None)


def manual_rec(get, ckey: str, creative: dict) -> dict | None:
    """The saved manual tags of a creative: under its main id, else the
    latest under another. get: document id -> document."""
    own = get(docs.key_id(ckey))
    if own:
        return own
    recs = [r for k in creative.get("members", []) if (r := get(docs.key_id(k)))]
    return max(recs, key=lambda r: str(r.get("updated_at") or ""), default=None)


def merged(page: dict, index: dict | None, manual: dict[str, dict] | None, cfg: dict, ccfg: dict) -> dict:
    """{creative key: {dimension: {value, source, confidence}}} for every
    creative. index: the enrich job's cache/creative/enrich.json; manual:
    {document id: {"tags": {dimension: value}}}."""
    t = ccfg["tags"]
    items = (index or {}).get("items") or {}
    manual = manual or {}
    out = {}
    tops = top_ads(page)
    for ckey, c in page["creatives"].items():
        mine = (manual_rec(manual.get, ckey, c) or {}).get("tags") or {}
        named = from_name(tops.get(ckey) or {}, c, cfg, ccfg)
        rec = index_rec(items, ckey, c) or {}
        ai = rec.get("tags") or {}
        blank = t["review"] if rec and rec.get("state") not in ("waiting", "error") else PENDING
        row = {}
        for dim, spec in t["dimensions"].items():
            if spec.get("video_only") and c.get("format") != "Video":
                continue
            if dim in mine:
                row[dim] = {"value": mine[dim], "source": "manual", "confidence": 1.0}
            elif dim in named:
                row[dim] = named[dim]
            elif dim in ai and ai[dim]["value"] != t["review"]:
                row[dim] = {"value": ai[dim]["value"], "source": "ai_vision", "confidence": ai[dim]["confidence"]}
            else:
                # what the job never fills is simply not known, not "to do"
                row[dim] = {"value": blank if "ai" in spec["by"] else "Not given", "source": None, "confidence": None}
        if c.get("format") == "Video":
            row["length"] = {"value": length_bucket(rec.get("length"), ccfg) or "Length not known",
                             "source": "meta" if rec.get("length") else None, "confidence": None}
        out[ckey] = row
    return out


def known(tag: dict | None) -> bool:
    return bool(tag and tag.get("source"))


def save(db, page: dict, ckey: str, changes, user: str, cfg: dict, ccfg: dict) -> dict:
    """Manual edits for one creative: {dimension: value}, null puts the
    automatic tag back. Raises KeyError / ValueError."""
    if ckey not in page["creatives"]:
        raise KeyError(ckey)
    if not isinstance(changes, dict) or not changes:
        raise ValueError("Nothing to change")
    dims = ccfg["tags"]["dimensions"]
    did = docs.key_id(ckey)
    rec = manual_rec(lambda i: db.get(COLL, i), ckey, page["creatives"][ckey]) or {"tags": {}}
    tags = dict(rec.get("tags") or {})
    for dim, value in changes.items():
        if dim not in dims or dims[dim]["by"] == ["meta"]:
            raise ValueError(f"'{dim}' cannot be edited")
        if value is None or value == "":
            tags.pop(dim, None)
            continue
        vals = allowed(dim, cfg, ccfg)
        value = " ".join(str(value).split())[:60]
        if vals is not None and value not in vals:
            raise ValueError(f"'{value}' is not an allowed {dims[dim]['label']}")
        tags[dim] = value
    new = {"ckey": ckey, "tags": tags, "updated_by": user, "updated_at": docs.now()}
    db.put(COLL, did, new, user, "tags", {"creative": ckey, "changes": {k: changes[k] for k in sorted(changes)}})
    return new
