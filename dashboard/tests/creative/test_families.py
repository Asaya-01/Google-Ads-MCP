"""One creative however many times it was uploaded (app/creative/families.py)."""

import copy

import pytest

from app import settings
from app.creative import docs, engine, enrich, families, tags
from app.store import LocalStore

CFG = settings.config()
CC = CFG["creative"]
ACT = "act_1"


def page(rows):
    """rows: [(ad name, creative id, format, stage, spend, purchases, value)]"""
    ads, creatives, cols = [], {}, {k: [] for k in ("d", "a", *engine.SUMS)}
    for i, (name, key, fmt, stage, spend, pur, val) in enumerate(rows):
        ads.append({"id": str(i), "name": name, "ckey": key, "account": ACT, "unit": f"{ACT}|{stage}", "created": f"2026-12-0{i % 8 + 1}T00:00:00+05:30"})
        c = creatives.setdefault(key, {"name": name, "format": fmt, "ads": 0, "accounts": [ACT], "launch": None, "thumb": None})
        c["ads"] += 1
        for k in cols:
            cols[k].append({"d": 0, "a": i, "spend": spend, "pur": pur, "val": val, "imp": 1000}.get(k, 0))
    units = {f"{ACT}|{s}": {"account": ACT, "stage": s, "label": s, "goal": None} for s in ("TOF", "MOF", "BOF", "Catalog")}
    return {"dates": ["2026-12-20"], "as_of": "2026-12-20", "ads": ads, "creatives": creatives, "units": units, "rows": cols, "settings": CC}


NIPUN = [("Advantage_ITB_NipunKapur_VisualHook_Video_UGC_041226", "v:1", "Video", "TOF", 9000, 9, 9000),
         ("MOF_ITB_NipunKapur_VisualHook_Video_UGC_041226", "v:2", "Video", "MOF", 900, 3, 2700),
         ("BOF_ITB_NipunKapur_VisualHook_Video_UGC_041226 - Copy", "v:3", "Video", "BOF", 300, 2, 1200)]


def test_the_same_video_uploaded_for_each_stage_is_one_creative():
    p = families.apply(page(NIPUN), CFG)
    assert list(p["creatives"]) == ["v:1"] and {a["ckey"] for a in p["ads"]} == {"v:1"}
    c = p["creatives"]["v:1"]
    assert c["members"] == ["v:2", "v:3"] and c["ads"] == 3 and c["name"] == "ITB_NipunKapur_VisualHook_Video_UGC_041226"
    v = engine.view(p, ["2026-12-20"], [], "creative")
    assert {(i["key"], i["unit"].split("|")[1], i["s"]["spend"]) for i in v["items"]} == {("v:1", "TOF", 9000), ("v:1", "MOF", 900), ("v:1", "BOF", 300)}


def test_joining_never_changes_a_stage_total():
    raw = page(NIPUN)
    a = engine.view(copy.deepcopy(raw), ["2026-12-20"], [], "creative")
    b = engine.view(families.apply(raw, CFG), ["2026-12-20"], [], "creative")
    assert {k: u["totals"] for k, u in a["units"].items()} == {k: u["totals"] for k, u in b["units"].items()}
    assert engine.format_table(families.apply(raw, CFG), b, ACT)[0]["creatives"] == 1


@pytest.mark.parametrize("other", [
    ("MOF_ITB_NipunKapur_VisualHook_Video_UGC_051226", "v:2", "Video"),  # another launch
    ("MOF_ITB_NipunKapur_VisualHook_Video_UGC_041226", "i:2", "Image"),  # not the same kind of ad
    ("MOF_ITB_RiyaKapur_VisualHook_Video_UGC_041226", "v:2", "Video")])
def test_different_creatives_stay_apart(other):
    assert len(families.apply(page([NIPUN[0], (*other, "MOF", 10, 0, 0)]), CFG)["creatives"]) == 2


def test_names_without_a_date_and_catalogue_ads_are_not_joined_by_name():
    for name, fmt in (("Static1", "Image"), ("ITB_Set_041226", "Catalogue")):
        assert len(families.apply(page([(f"MOF_{name}", "x:1", fmt, "MOF", 1, 0, 0), (f"BOF_{name}", "x:2", fmt, "BOF", 1, 0, 0)]), CFG)["creatives"]) == 2


def test_applying_twice_changes_nothing():
    p = families.apply(page(NIPUN), CFG)
    assert families.apply(copy.deepcopy(p), CFG) == p


def test_tags_saved_under_any_upload_still_count(tmp_path):
    p = families.apply(page(NIPUN), CFG)
    db = docs.backend(LocalStore(str(tmp_path)))
    db.put(tags.COLL, docs.key_id("v:2"), {"ckey": "v:2", "tags": {"creator": "Nipun K"}, "updated_at": "2026-12-20"}, "me", "tags", {})
    manual = {docs.key_id("v:2"): db.get(tags.COLL, docs.key_id("v:2"))}
    assert tags.merged(p, None, manual, CFG, CC)["v:1"]["creator"]["value"] == "Nipun K"
    new = tags.save(db, p, "v:1", {"language": "Hindi"}, "me", CFG, CC)
    assert new["tags"] == {"creator": "Nipun K", "language": "Hindi"} and new["ckey"] == "v:1"


def test_an_upload_already_tagged_is_not_paid_for_again():
    p = families.apply(page(NIPUN), CFG)
    done = {"v:3": {"state": "tagged", "tags": {}, "video": "read"}}
    c = p["creatives"]["v:1"]
    assert enrich._known_elsewhere(done, "v:1", c) and not enrich._known_elsewhere({}, "v:1", c)
    assert tags.index_rec(done, "v:1", c)["video"] == "read"
