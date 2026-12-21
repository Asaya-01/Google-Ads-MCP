"""What each ad is, for the Creative tab: its account role, whether it is
judged at all (Reach and Amazon campaigns never are), its stage, Top Funnel
goal, SKU, offer, the name-parse tags, and which creative it carries.

Stage uses taxonomy.meta_stage, the same function as the Marketing tab (the
Catalog rule first, then MOF_ / BOF_ at the start of the ad name, then the
campaign name). SKU and offer use meta_model, as the Meta view does.
"""

from __future__ import annotations

import hashlib

from .. import meta_model, rules, taxonomy
from . import names


def goal_of(campaign: str, cfg: dict) -> dict | None:
    """The Top Funnel goal a campaign name carries (ATC / LPV / video
    views), else None (judged on ROAS like the Sales account)."""
    toks = set(meta_model.tokens(campaign))
    for g in cfg["creative"]["top_funnel_goals"]:
        if toks & {t.upper() for t in g["tokens"]}:
            return g
    return None


def tags(row: dict, cfg: dict) -> dict:
    """row: account_id, campaign_id, campaign_name, adset_name, ad_name."""
    ccfg = cfg["creative"]
    acct = ccfg["accounts"].get(row["account_id"], {})
    camp, adset, ad = row.get("campaign_name") or "", row.get("adset_name") or "", row.get("ad_name") or ""
    excluded = rules.is_social_name(camp, cfg["sessions"])
    stage = taxonomy.meta_stage(camp, ad, cfg["taxonomy"])
    role = acct.get("role", "sales")
    goal = goal_of(camp, cfg) if role == "top_funnel" else None
    sku = meta_model.sku_of(camp, adset, ad, stage, cfg["meta_view"])
    if goal:
        unit = f"{row['account_id']}|c:{row.get('campaign_id')}"
    else:
        unit = f"{row['account_id']}|{stage}"
    return {
        "role": role,
        "excluded": excluded,
        "stage": stage,
        "goal": goal["goal"] if goal else None,
        "unit": unit,
        "sku": sku,
        "offer": meta_model.offer_of(camp, adset, ad, cfg["meta_view"]),
        "parsed": names.parse(ad, camp, cfg),
    }


def _afs_assets(afs: dict | None) -> list[str]:
    if not afs:
        return []
    out = [f"v:{v.get('video_id')}" for v in afs.get("videos") or [] if v.get("video_id")]
    out += [f"i:{i.get('hash')}" for i in afs.get("images") or [] if i.get("hash")]
    return sorted(set(out))


def media_of(creative: dict | None) -> dict:
    """The creative's media ids, wherever Meta keeps them."""
    c = creative or {}
    oss = c.get("object_story_spec") or {}
    vid = c.get("video_id") or (oss.get("video_data") or {}).get("video_id")
    img = c.get("image_hash") or (oss.get("link_data") or {}).get("image_hash") or (oss.get("photo_data") or {}).get("image_hash")
    return {"video_id": vid, "image_hash": img, "assets": _afs_assets(c.get("asset_feed_spec")),
            "product_set_id": c.get("product_set_id"),
            "carousel": bool((oss.get("link_data") or {}).get("child_attachments"))}


def creative_key(creative: dict | None, ad_name: str, cfg: dict) -> tuple[str, str]:
    """(key, how): the creative an ad carries. In order: its video or image;
    the sorted asset list of a dynamic / Advantage+ creative with several
    assets; a catalog ad's product set; else the ad name without its
    placement prefix and stage token."""
    m = media_of(creative)
    if m["video_id"]:
        return f"v:{m['video_id']}", "video"
    if m["image_hash"]:
        return f"i:{m['image_hash']}", "image"
    if len(m["assets"]) == 1:
        return m["assets"][0], "asset"
    if len(m["assets"]) > 1:
        return "afs:" + hashlib.sha1("|".join(m["assets"]).encode()).hexdigest()[:16], "assets"
    if m["product_set_id"]:
        return f"ps:{m['product_set_id']}", "product_set"
    return "n:" + names.stripped(ad_name, cfg), "name"


def format_of(creative: dict | None, parsed: dict, stage: str) -> str:
    """Image / Video / Carousel / Catalogue, for the format table."""
    m = media_of(creative)
    ot = (creative or {}).get("object_type") or ""
    if stage == "Catalog" or m["product_set_id"]:
        return "Catalogue"
    if m["carousel"] or parsed.get("format") == "Carousel":
        return "Carousel"
    if m["video_id"] or ot == "VIDEO" or any(a.startswith("v:") for a in m["assets"]):
        return "Video"
    if m["image_hash"] or ot == "PHOTO" or m["assets"]:
        return "Image"
    # no media readable (a partnership ad Meta hides from the API): the name
    if parsed.get("format") in ("Video",) or parsed.get("video"):
        return "Video"
    if parsed.get("format") in ("Static", "Story"):
        return "Image"
    return "Unknown"
