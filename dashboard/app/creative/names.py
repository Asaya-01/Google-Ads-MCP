"""Ad-name parsing: what Asaya's naming convention says about a creative,
before any AI tagging. Tokens are matched by vocabulary, not by position:

    Adv_UAS_Parameshwari_RollOnVsSpray_Collab_Video_UGC_211226
    BOF_UAS+ITB+KNE_Buy3@999_Static1_Offer_091226

The vocabulary lives in config.json -> creative.names. SKUs and sets come
from the Meta view's sku_codes (meta_model), so a new product is a config
line; stage is never decided here (taxonomy.meta_stage does that).
"""

from __future__ import annotations

import datetime as dt
import re

from .. import meta_model

_DATE = re.compile(r"^(\d{2})(\d{2})(\d{2})$")
_FORMAT = re.compile(r"^([A-Z]+?)(\d*)$")


def _launch(tok: str) -> str | None:
    m = _DATE.match(tok)
    if not m:
        return None
    d, mo, y = (int(x) for x in m.groups())
    try:
        return dt.date(2000 + y, mo, d).isoformat()
    except ValueError:
        return None


def _creator_like(tok: str) -> bool:
    """A proper noun: letters only, at least 3, with a lower-case letter
    (NipunKapur, Subha, HariniSI). Codes (MBM, UAS) and tokens with digits
    (Packof1and2, Static3) are never creators."""
    return len(tok) >= 3 and tok.isalpha() and any(c.islower() for c in tok)


def parse(ad_name: str, campaign_name: str, cfg: dict) -> dict:
    """Everything the names say. cfg is the whole config (for meta_view's
    sku_codes); keys missing from a name are None / empty."""
    ncfg = cfg["creative"]["names"]
    mcfg = cfg["meta_view"]
    raw = [t for t in (ad_name or "").split("_") if t]
    prefixes = {p.upper() for p in ncfg["placement_prefixes"]}
    stages = {s.upper() for s in ncfg["stage_tokens"]}
    formats = {k.upper(): v for k, v in ncfg["formats"].items()}
    flags = {k.upper(): v for k, v in ncfg["flags"].items()}
    langs = {l.upper(): l for l in ncfg["languages"]}
    concepts = {k.upper(): v for k, v in ncfg["concepts"].items()}
    ignore = {i.upper() for i in ncfg.get("ignore", [])}
    offer_rx = re.compile(ncfg["offer_regex"], re.I)

    out: dict = {
        "prefix": [], "stage_token": None, "skus": [], "creator": None, "concepts": [],
        "concept_tokens": [], "format": None, "format_n": None, "ugc": False, "collab": False,
        "language": None, "geo": None, "video": False, "offer": None, "launch": None, "other": [],
    }
    sku_tokens = set()
    for c in meta_model.codes_in(ad_name, mcfg):
        out["skus"].append({"code": c["code"], "label": c["display_name"], "type": c["type"]})
        for m in c["match_tokens"]:
            sku_tokens.add(m.upper())
    leading = True  # placement prefixes only count at the start of the name
    for i, tok in enumerate(raw):
        up = tok.upper()
        if leading and up in prefixes:
            out["prefix"].append(tok)
            continue
        leading = False
        if i == len(raw) - 1 and _launch(tok):
            out["launch"] = _launch(tok)
            continue
        if up in stages:
            out["stage_token"] = out["stage_token"] or up
            continue
        parts = set(meta_model.tokens(tok))
        if parts and all(any(p == s or re.fullmatch(re.escape(s) + r"(\d+|PACK\w*)?", p) for s in sku_tokens) for p in parts):
            continue  # the SKU / set token(s), already read above
        m = offer_rx.match(tok)
        if m:
            out["offer"] = {"type": "Bundle/Tiered Savings", "units": int(m.group(1)), "price": int(m.group(2)), "token": tok}
            continue
        if up in concepts:
            out["concepts"].append(concepts[up])
            out["concept_tokens"].append(tok)
            continue
        if up in flags:
            out["ugc"] = out["ugc"] or flags[up] == "UGC"
            out["collab"] = out["collab"] or flags[up] == "Collab"
            continue
        if up in langs:
            out["language"] = langs[up]
            continue
        fm = _FORMAT.match(up)
        if fm and fm.group(1) in formats:
            if out["format"] is None:
                out["format"] = formats[fm.group(1)]
                out["format_n"] = int(fm.group(2)) if fm.group(2) else None
            elif formats[fm.group(1)] == "Video":
                out["video"] = True  # Story1_..._Video: a video story
            continue
        if up in ignore:
            continue
        if out["creator"] is None and _creator_like(tok) and out["stage_token"] not in ("CATALOG", "CATALOGUE"):
            out["creator"] = tok
            continue
        if _creator_like(tok):
            # an angle the concept map does not know yet: kept as written
            out["concepts"].append(tok)
            out["concept_tokens"].append(tok)
            continue
        out["other"].append(tok)
    geos = {k.upper(): v for k, v in ncfg["geos"].items()}
    for tok in re.split(r"[^A-Za-z0-9]+", campaign_name or ""):
        if tok.upper() in geos:
            out["geo"] = geos[tok.upper()]
    return out


def base(ad_name: str, cfg: dict) -> str:
    """The ad name without its placement prefix and stage token."""
    ncfg = cfg["creative"]["names"]
    drop = {p.upper() for p in ncfg["placement_prefixes"]} | {s.upper() for s in ncfg["stage_tokens"]}
    toks = [t for t in (ad_name or "").split("_") if t]
    while toks and toks[0].upper() in drop:
        toks.pop(0)
    return "_".join(t for t in toks if t.upper() not in {s.upper() for s in ncfg["stage_tokens"]})


def stripped(ad_name: str, cfg: dict) -> str:
    """base() in capitals: the last resort for telling which ads carry the
    same creative."""
    return base(ad_name, cfg).upper()
