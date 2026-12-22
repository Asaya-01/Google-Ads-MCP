"""Creative tab: name parsing, creative identity, metric formulas, quadrants
(gates, hard rule, per-campaign Top Funnel lines, Refresh vs Cut, learning),
fatigue, the job's day plan, saved reports and the web routes."""

from __future__ import annotations

import datetime as dt
import json
import pathlib

import pytest

from app import settings
from app.creative import build, engine, job, meta_pull, model, names, reports
from app.store import LocalStore

from .fake import SALES, TF, ad_object, image, insight, video

CFG = settings.config()
FIX = pathlib.Path(__file__).resolve().parent.parent / "fixtures" / "creative"
OLD = "2026-11-01T10:00:00+0530"


# ---------------------------------------------------------------- names
def test_the_seven_naming_examples():
    p = names.parse("Adv_UAS_Parameshwari_RollOnVsSpray_Collab_Video_UGC_211226", "WOA_Conv_TOF_UAS", CFG)
    assert p["prefix"] == ["Adv"] and p["creator"] == "Parameshwari" and p["concept_tokens"] == ["RollOnVsSpray"]
    assert p["format"] == "Video" and p["ugc"] and p["collab"] and p["launch"] == "2026-12-21"
    assert [s["code"] for s in p["skus"]] == ["UAS"]

    p = names.parse("MOF_ITB_NipunKapur_VisualHook_Video_UGC_041226", "WOA_Conv_MOF", CFG)
    assert p["stage_token"] == "MOF" and p["creator"] == "NipunKapur" and p["concept_tokens"] == ["VisualHook"]
    assert p["launch"] == "2026-12-04" and not p["collab"]

    p = names.parse("BOF_UAS+ITB+KNE_Buy3@999_Static1_Offer_091226", "WOA_BOF", CFG)
    assert p["stage_token"] == "BOF" and {s["code"] for s in p["skus"]} == {"UAS", "ITB", "KNE"}
    assert p["offer"] == {"type": "Bundle/Tiered Savings", "units": 3, "price": 999, "token": "Buy3@999"}
    assert p["format"] == "Static" and p["format_n"] == 1 and p["creator"] is None

    p = names.parse("ATCSkincare_UAS_HariniSI_Tamil_RollOnVsSpray_Collab_Video_UGC_171226", "WOA_ATC_TN", CFG)
    assert p["prefix"] == ["ATCSkincare"] and p["creator"] == "HariniSI" and p["language"] == "Tamil"
    assert p["geo"] == "Tamil Nadu"

    p = names.parse("MG_Broad_UAS_MBM_Buy2@699_Story1_Offer_Video_UGC_131226", "x", CFG)
    assert p["prefix"] == ["MG", "Broad"] and p["format"] == "Story" and p["format_n"] == 1 and p["video"]
    assert p["offer"]["units"] == 2 and p["offer"]["price"] == 699

    p = names.parse("AdvSets_EvenToneTrio_ClinicallyProven_Static3_231126", "x", CFG)
    assert p["prefix"] == ["AdvSets"] and [s["code"] for s in p["skus"]] == ["TRIO"] and p["format_n"] == 3
    assert p["concept_tokens"] == ["ClinicallyProven"] and p["creator"] is None

    p = names.parse("AdvMys_UAS_BinduShree_B/A_Collab_Video_English_UGC_101226", "WOA_TOF_MYSORE", CFG)
    assert p["prefix"] == ["AdvMys"] and p["creator"] == "BinduShree" and p["concept_tokens"] == ["B/A"]
    assert p["language"] == "English" and p["collab"]


def test_short_offer_tokens_and_stripped_names():
    assert names.parse("BOF_UAS_B2@699_Static1_091226", "x", CFG)["offer"]["price"] == 699
    # the same creative under a placement prefix and under a stage token
    assert names.stripped("Adv_UAS_Subha_Gym_Video_UGC_011226", CFG) == names.stripped("MOF_UAS_Subha_Gym_Video_UGC_011226", CFG)


# ---------------------------------------------------------------- identity
def test_creative_key_order():
    assert model.creative_key(video("c1", "V1"), "anything", CFG) == ("v:V1", "video")
    assert model.creative_key(image("c2", "H1"), "anything", CFG) == ("i:H1", "image")
    oss = {"id": "c3", "object_story_spec": {"video_data": {"video_id": "V9"}}}
    assert model.creative_key(oss, "x", CFG)[0] == "v:V9"
    afs1 = {"asset_feed_spec": {"videos": [{"video_id": "B"}, {"video_id": "A"}], "images": [{"hash": "h"}]}}
    afs2 = {"asset_feed_spec": {"images": [{"hash": "h"}], "videos": [{"video_id": "A"}, {"video_id": "B"}]}}
    k1, how = model.creative_key(afs1, "x", CFG)
    assert how == "assets" and k1 == model.creative_key(afs2, "y", CFG)[0]  # sorted assets
    assert model.creative_key({"product_set_id": "PS1", "asset_feed_spec": {"bodies": [{"text": "a"}]}}, "x", CFG) == ("ps:PS1", "product_set")
    # a partnership ad Meta hides: the name without prefix / stage token
    hidden = {"id": "c4", "object_type": "PRIVACY_CHECK_FAIL"}
    a = model.creative_key(hidden, "Adv_UAS_Subha_Gym_Video_UGC_011226", CFG)
    b = model.creative_key(hidden, "BOF_UAS_Subha_Gym_Video_UGC_011226", CFG)
    assert a == b and a[1] == "name"


def test_raw_fixtures_parse():
    raw = json.loads((FIX / "insights.json").read_text())
    rows = [meta_pull.row_of(r, CFG) for r in raw["data"]]
    r = rows[0]
    assert r["account_id"].startswith("act_") and r["purchases"] == 5 and r["value"] == 4000
    # hook uses actions[video_view] (3-second plays), never video_play_actions
    assert r["v3s"] == 9000 and r["plays"] == 45000
    ads = json.loads((FIX / "ads.json").read_text())["data"]
    keys = {a["id"]: model.creative_key(a.get("creative"), a["name"], CFG)[0] for a in ads}
    assert keys["901"] == keys["902"]  # one video in two stages = one creative


# ---------------------------------------------------------------- formulas
def test_derive_sums_not_averages():
    s = {k: 0.0 for k in engine.SUMS}
    s.update(spend=1000, imp=20000, link=400, pur=5, val=4000, atc=50, lpv=300, v3s=6000, thru=1500, plays=18000, watch=18000 * 5)
    m = engine.derive(s)
    assert m["roas"] == 4 and m["cpa"] == 200 and m["aov"] == 800 and m["ctr"] == 0.02
    assert m["cpm"] == 50 and m["cvr"] == 5 / 400 and m["cpatc"] == 20 and m["hook"] == 0.3
    assert m["hold"] == 0.25 and m["avg_watch"] == 5 and m["cpr"] is None
    assert engine.derive(s, "atc")["cpr"] == 20 and engine.derive(s, "thruplay")["results"] == 1500
    assert engine.derive({k: 0.0 for k in engine.SUMS})["roas"] is None


# ---------------------------------------------------------------- quadrants
CUR, PREV = "2026-12-10", "2026-12-03"
TOF_CAMP = ("11", "WOA_Conv_TOF_Sales_UAS")


def _sales_rows(day, hook_d=None):
    c, n = TOF_CAMP
    spec = [  # ad, spend, purchases, value, created
        ("A", 10000, 10, 15000), ("B", 2000, 4, 3000), ("C", 9000, 5, 7500), ("D", 8000, 4, 4000),
        ("E", 1500, 3, 600), ("F", 200, 0, 0), ("G", 7000, 0, 0), ("H", 5000, 5, 10000),
    ]
    out = []
    for ad, sp, pur, val in spec:
        v3s = (hook_d or {}).get(ad, 3000)
        out.append(insight(day, SALES, c, n, f"1{ad}", f"Adv_UAS_Creator{ad}_Gym_Video_UGC_011126", sp, 10000,
                           link=200, pur=pur, val=val, v3s=v3s, plays=9000, thru=600))
    return out


def _tf_rows(day):
    return [
        insight(day, TF, "21", "WOA_ATC_Skincare_TN", "2P", "ATCSkincare_UAS_P_Video_011126", 1000, 20000, link=300, atc=100),
        insight(day, TF, "21", "WOA_ATC_Skincare_TN", "2Q", "ATCSkincare_UAS_Q_Video_011126", 3000, 20000, link=300, atc=100),
        insight(day, TF, "22", "WOA_LPV_Skincare", "2R", "Adv_UAS_R_Video_011126", 500, 20000, link=600, lpv=500),
        insight(day, TF, "22", "WOA_LPV_Skincare", "2S", "Adv_UAS_S_Video_011126", 500, 20000, link=600, lpv=250),
        # the same video as Sales ad A runs in Top Funnel too
        insight(day, TF, "23", "WOA_Awareness_TOF_Sales_SkinCare_VideoViews_ASS", "2T", "VVSkincare_ASS_T_Video_011126", 800, 40000, thru=4000, v3s=9000),
    ]


def _objects():
    ads = {}
    for ad in "ABCDEFGH":
        created = "2026-12-09T10:00:00+0530" if ad == "H" else OLD
        ads[f"1{ad}"] = ad_object(f"1{ad}", "", created, video(f"c{ad}", f"VID{ad}"))
    for ad in "PQRST":
        ads[f"2{ad}"] = ad_object(f"2{ad}", "", OLD, video(f"c{ad}", "VIDA" if ad == "T" else f"VID{ad}"))
    return {"ads": ads}


def _page(prev_hooks=None, reach=None):
    days = {}
    for d, hooks in ((CUR, None), (PREV, prev_hooks)):
        raw = _sales_rows(d, hooks) + _tf_rows(d)
        days[d] = [{**meta_pull.row_of(r, CFG), "campaign_name": r["campaign_name"], "adset_name": r["adset_name"],
                    "ad_name": r["ad_name"]} for r in raw]
    return build.build(days, _objects(), reach, CFG, thumbs={"cA"})


def _q(v, ad_letter, acct=SALES):
    key = f"v:VID{ad_letter}"
    hits = [it for it in v["items"] if it["key"] == key and v["units"][it["unit"]]["account"] == acct]
    assert len(hits) == 1, (ad_letter, hits)
    return hits[0]


def test_sales_quadrants_gates_hard_rule_and_learning():
    v = engine.view(_page(), [CUR], [], "creative")
    q = {a: (_q(v, a)["quadrant"], _q(v, a)["sub"]) for a in "ABCDEFGH"}
    assert q["A"] == ("Winner", None)
    assert q["B"] == ("Scale", None)
    assert q["C"] == ("Bleeding", "Refresh")  # ROAS 0.83 >= 0.8 x the TOF benchmark
    assert q["D"] == ("Bleeding", "Cut")
    assert q["E"] == ("Retire", None)
    assert q["F"] == ("Not enough data", None)  # 0 purchases, spend under 2 x CPA
    assert q["G"] == ("Retire", None) and _q(v, "G")["hard"]  # spend >= 3 x CPA with no purchases
    assert q["H"] == ("Learning", None)  # launched under 72 h before the window ends
    u = v["units"][f"{SALES}|TOF"]
    assert u["line"] == 1.0 and u["split"] == 7500  # median spend of the eligible, non-learning creatives
    assert u["bleeding"] == 17000 and u["ungated"] == 1 and u["counts"]["Learning"] == 1
    assert u["top3_share"] == pytest.approx((10000 + 9000 + 8000) / 42700)


def test_top_funnel_is_judged_per_campaign_on_cost_per_result():
    v = engine.view(_page(), [CUR], [], "creative")
    atc = v["units"][f"{TF}|c:21"]
    lpv = v["units"][f"{TF}|c:22"]
    assert atc["metric"] == "cpr" and atc["line"] == 20 and lpv["line"] == pytest.approx(1000 / 750)
    assert _q(v, "P", TF)["quadrant"] == "Scale"
    q = _q(v, "Q", TF)
    assert (q["quadrant"], q["sub"]) == ("Bleeding", "Cut")  # 30 > 1.25 x 20
    # never ROAS for Top Funnel
    assert all(v["units"][it["unit"]]["metric"] == "cpr" for it in v["items"] if v["units"][it["unit"]]["account"] == TF)


def test_one_video_is_one_creative_across_stages_and_accounts():
    page = _page()
    v = engine.view(page, [CUR], [], "creative")
    a_units = {it["unit"] for it in v["items"] if it["key"] == "v:VIDA"}
    assert a_units == {f"{SALES}|TOF", f"{TF}|c:23"}
    assert page["creatives"]["v:VIDA"]["ads"] == 2 and page["creatives"]["v:VIDA"]["thumb"] == "cA"
    by_ad = engine.view(page, [CUR], [], "ad")
    assert {it["key"] for it in by_ad["items"]} >= {"1A", "2T"}


def test_fatigue_turns_cut_into_refresh():
    reach = {"as_of": CUR, "windows": {"7": {"1D": {"reach": 1000, "impressions": 3000}}}}
    # the comparison week: D's hook rate was higher (3,000 -> 5,000 three-second plays)
    v = engine.view(_page(prev_hooks={"D": 5000}, reach=reach), [CUR], [PREV], "creative")
    d = _q(v, "D")
    assert d["freq"] == 3 and any("hook rate down" in r for r in d["fatigue"])
    assert (d["quadrant"], d["sub"]) == ("Bleeding", "Refresh")
    # without enough frequency there is no flag
    v2 = engine.view(_page(prev_hooks={"D": 5000}), [CUR], [PREV], "creative")
    assert _q(v2, "D")["fatigue"] == [] and _q(v2, "D")["sub"] == "Cut"


def test_format_table_totals_tie_to_the_items():
    page = _page()
    v = engine.view(page, [CUR], [PREV], "creative")
    rows = engine.format_table(page, v, SALES)
    overall = rows[0]
    assert overall["format"] == "Overall" and overall["s"]["spend"] == 42700
    assert sum(r["s"]["spend"] for r in rows[1:]) == 42700
    assert overall["pm"]["roas"] is not None


def test_reach_and_amazon_campaigns_are_left_out():
    days = {CUR: [{**meta_pull.row_of(r, CFG), "campaign_name": r["campaign_name"], "adset_name": "x", "ad_name": r["ad_name"]}
                  for r in [insight(CUR, SALES, "31", "WOA_Reach_Brand", "3A", "Adv_X_Video_011126", 500, 1000)]]}
    page = build.build(days, {"ads": {}}, None, CFG)
    assert page["ads"] == [] and page["excluded_spend"] == 500


# ---------------------------------------------------------------- job, reports
def test_plan_days_trailing_plus_backfill():
    latest = dt.date(2026, 12, 20)
    have = {(latest - dt.timedelta(days=i)).isoformat() for i in range(0, 30)}
    plan = job.plan_days(have, latest, history=90, trailing=7, per_run=5)
    assert plan[-7:] == sorted((latest - dt.timedelta(days=i)).isoformat() for i in range(7))
    assert len(plan) == 12 and min(plan) == (latest - dt.timedelta(days=34)).isoformat()


def test_reports_local_backend_with_audit(tmp_path):
    store = LocalStore(str(tmp_path))
    db = reports.backend(store)
    r = reports.create(db, "a@example.com", "  Bleeding  TOF ", {"acct": SALES, "quad": "Bleeding"})
    assert r["name"] == "Bleeding TOF" and not r["starred"]
    r2 = reports.update(db, "b@example.com", r["id"], {"star": True, "name": "TOF bleeders"})
    assert r2["starred"] and r2["name"] == "TOF bleeders"
    assert not reports.listing(db, "a@example.com")[0]["starred"]  # stars are per person
    with pytest.raises(ValueError):
        reports.create(db, "a@example.com", "big", {"x": "y" * 9000})
    db.delete(r["id"], "a@example.com")
    data = store.get_json("creative/reports.json")
    assert data["reports"] == {} and [a["action"] for a in data["audit"]] == ["create", "rename+star", "delete"]


def test_routes_follow_the_feature_flag(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import features, main

    store = LocalStore(str(tmp_path))
    page = _page()
    store.put_json("pages/creative.json", page)
    monkeypatch.setattr(main, "store", lambda: store)
    main._creative_cache.update(at=0.0, page=None)
    features._cache.update(at=0.0, flags=None)
    main.app.dependency_overrides[main.current_user] = lambda: "someone@example.com"
    try:
        c = TestClient(main.app)
        assert c.post("/api/creative/view", json={"cur_days": [CUR]}).status_code == 404  # off by default
        assert "creative" not in [t["id"] for t in c.get("/api/config").json()["tabs"]]
        store.put_json("config/flags.json", {"creative": True})
        features._cache.update(at=0.0, flags=None)
        assert "creative" in [t["id"] for t in c.get("/api/config").json()["tabs"]]
        pg = c.get("/api/page/creative").json()
        assert "rows" not in pg and pg["dates"] == [PREV, CUR]
        v = c.post("/api/creative/view", json={"cur_days": [CUR, "nonsense"], "prev_days": [PREV]}).json()
        assert v["cur_days"] == [CUR] and v["formats"][SALES][0]["format"] == "Overall"
        r = c.post("/api/creative/reports", json={"name": "Mine", "settings": {"quad": "Winner"}}).json()
        assert c.get("/api/creative/reports").json()["reports"][0]["id"] == r["id"]
        assert c.get("/api/creative/thumb/../../x").status_code == 404
    finally:
        main.app.dependency_overrides.clear()
        features._cache.update(at=0.0, flags=None)
        main._creative_cache.update(at=0.0, page=None)


def test_creative_never_writes_the_d2c_meta_cache():
    code = "".join(f.read_text() for f in (pathlib.Path(job.__file__).parent).glob("*.py"))
    for path in ('"cache/meta/', "'cache/meta/", 'f"cache/meta/', '"pages/marketing', '"pages/meta_ads', '"pages/days'):
        assert path not in code, path
    assert "pages/creative.json" in code


def test_top_funnel_format_columns_use_only_their_goal_campaigns():
    page = _page()
    v = engine.view(page, [CUR], [PREV], "creative")
    overall = engine.format_table(page, v, TF)[0]
    g = overall["goals"]
    assert g["atc"]["results"] == 200 and g["atc"]["cpr"] == 20  # campaign 21 only
    assert g["lpv"]["results"] == 750 and g["thruplay"]["results"] == 4000
    assert g["atc"]["prev_cpr"] == 20


def test_features_on_turns_a_flag_on_for_one_service(monkeypatch):
    from app import features

    class Empty:
        def get_json(self, path):
            return None

    monkeypatch.setenv("FEATURES_ON", "creative, nonsense")
    on = features.flags(Empty(), fresh=True)
    assert on["creative"] is True and "nonsense" not in on
    monkeypatch.delenv("FEATURES_ON")
    assert features.flags(Empty(), fresh=True)["creative"] is False
    features._cache.update(at=0.0, flags=None)


def _batch_answer(data, answer):
    reqs = json.loads(data["batch"])
    ids = [r["relative_url"].split("?", 1)[0] for r in reqs]
    assert all(r["method"] == "GET" for r in reqs)
    return ids, [answer(i) for i in ids]


def test_objects_come_by_graph_batch_and_a_refused_id_is_left_out(monkeypatch):
    """Meta retired the ?ids= read (v26): objects come 50 to a batch
    request, each id answered on its own, so a hidden or deleted one is
    just left out; a temporary failure is asked again."""
    from app import meta

    bad, flaky, calls = {"c7", "c33"}, {"c12"}, []

    def answer(i):
        if i in bad:
            return {"code": 400, "body": json.dumps({"error": {"message": "Unsupported get request", "code": 100}})}
        if i in flaky and calls.count(i) < 1:
            calls.append(i)
            return None
        return {"code": 200, "body": json.dumps({"id": i, "thumbnail_url": f"https://x/{i}.jpg"})}

    def fake_call(url, params, method="get", waits=None, data=None):
        assert method == "post" and "ids" not in (params or {}) and "access_token" in params
        ids, out = _batch_answer(data, answer)
        assert len(ids) <= 50
        return out

    monkeypatch.setattr(meta, "_call", fake_call)
    monkeypatch.setattr(meta_pull.time, "sleep", lambda s: None)
    ids = [f"c{i}" for i in range(60)]
    urls, refused = meta_pull.thumbnails("tok", CFG, ids)
    assert set(urls) == set(ids) - bad and sorted(refused) == ["c33", "c7"]

    def temporary(url, params, method="get", waits=None, data=None):
        raise meta.MetaError("Service temporarily unavailable", transient=True)

    monkeypatch.setattr(meta, "_call", temporary)
    with pytest.raises(meta.MetaError):
        meta_pull.thumbnails("tok", CFG, ids)


def test_thumbnails_biggest_spend_first_skipping_hidden(tmp_path, monkeypatch):
    store = LocalStore(str(tmp_path))
    objects = {"ads": {
        "a1": {"creative": {"id": "11", "object_type": "VIDEO"}},
        "a2": {"creative": {"id": "22", "object_type": "PHOTO"}},
        "a3": {"creative": {"id": "33", "object_type": "PRIVACY_CHECK_FAIL"}},
        "a4": {"creative": {"id": "44", "object_type": "PHOTO"}},
    }}
    days = {"2026-12-20": [{"ad_id": "a1", "spend": 10}, {"ad_id": "a2", "spend": 900},
                           {"ad_id": "a3", "spend": 5000}, {"ad_id": "a4", "spend": 50}]}
    asked = []

    def fake_thumbs(token, cfg, cids):
        asked.extend(cids)
        return {c: f"https://x/{c}.jpg" for c in cids if c != "44"}, ["44"]

    class R:
        ok, content, headers = True, b"\xff\xd8jpeg", {"content-type": "image/jpeg"}

    monkeypatch.setattr(meta_pull, "thumbnails", fake_thumbs)
    monkeypatch.setattr(job.requests, "get", lambda url, timeout: R())
    log = []
    have = job.pull_thumbs(store, "tok", CFG, objects, log, days)
    assert asked == ["22", "44", "11"]  # by spend; the hidden one never asked
    assert have == {"11", "22"} and job.get_bytes(store, "cache/creative/thumbs/22.jpg") == b"\xff\xd8jpeg"
    assert "44" in store.get_json(job.THUMB_MISSES)
    asked.clear()
    job.pull_thumbs(store, "tok", CFG, objects, log, days)
    assert asked == []  # saved ones and this week's misses are not asked again


def test_a_request_meta_refuses_outright_is_an_error_not_silence(monkeypatch):
    from app import meta

    def wrong_field(url, params, method="get", waits=None, data=None):
        _, out = _batch_answer(data, lambda i: {"code": 400, "body": json.dumps(
            {"error": {"message": "(#100) Tried accessing nonexisting field", "code": 100}})})
        return out

    monkeypatch.setattr(meta, "_call", wrong_field)
    with pytest.raises(meta.MetaError, match="refused every one"):
        meta_pull.ads("tok", CFG, [str(i) for i in range(200)])


def test_play_uses_the_file_then_metas_preview(monkeypatch):
    from app import meta
    from app.creative import play

    ad = {"id": "11", "ckey": "v:777"}
    asked, source = [], {"source": "https://video.xx.fbcdn.net/v/a.mp4?x=1"}
    frame = '<iframe src="https://business.facebook.com/ads/api/preview_iframe.php?d=AB&amp;t=CD" width="335" height="450" allow="autoplay"></iframe>'

    def fake_call(url, params, method="get", waits=None, data=None):
        asked.append((url.rsplit("v24.0/", 1)[1], params.get("ad_format")))
        if url.endswith("/previews"):
            return {"data": [{"body": frame}]}
        if source is None:
            raise meta.MetaError("(#10) no permission")
        return source

    monkeypatch.setattr(meta, "_call", fake_call)
    play._cache.clear()
    assert play.resolve(CFG, "tok", ad) == {"kind": "video", "url": "https://video.xx.fbcdn.net/v/a.mp4?x=1"}
    play.resolve(CFG, "tok", ad)
    assert asked == [("777", None)]  # the second press is answered from memory

    source, want = None, {"kind": "preview", "format": "feed", "width": 335, "height": 450,
                          "url": "https://business.facebook.com/ads/api/preview_iframe.php?d=AB&t=CD"}
    play._cache.clear()
    assert play.resolve(CFG, "tok", ad) == want  # Meta keeps the file: its preview plays
    asked.clear()
    assert play.resolve(CFG, "tok", {"id": "12", "ckey": "n:hidden"})["kind"] == "preview"
    assert play.resolve(CFG, "tok", ad, "story")["format"] == "story"
    assert asked == [("12/previews", "MOBILE_FEED_STANDARD"), ("11/previews", "INSTAGRAM_STORY")]

    frame = '<iframe src="https://evil.example/facebook.com"></iframe>'
    play._cache.clear()
    with pytest.raises(meta.MetaError):
        play.resolve(CFG, "tok", ad)
    play._cache.clear()


def test_play_route_only_serves_ads_in_the_creative_data(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import features, main, meta
    from app.creative import play

    store = LocalStore(str(tmp_path))
    store.put_json("pages/creative.json", _page())
    monkeypatch.setattr(main, "store", lambda: store)
    monkeypatch.setenv("SECRET_" + CFG["meta"]["token_secret"].upper().replace("-", "_"), "tok-secret")
    main.secrets.get_secret.cache_clear()
    main._creative_cache.update(at=0.0, page=None)
    features._cache.update(at=0.0, flags=None)
    main.app.dependency_overrides[main.current_user] = lambda: "someone@example.com"
    try:
        c = TestClient(main.app)
        assert c.get("/api/creative/play/1A").status_code == 404  # flag off
        store.put_json("config/flags.json", {"creative": True})
        features._cache.update(at=0.0, flags=None)
        monkeypatch.setattr(play, "resolve", lambda cfg, token, ad, fmt: {"kind": "video", "url": ad["id"]})
        assert c.get("/api/creative/play/1A").json() == {"kind": "video", "url": "1A"}
        assert c.get("/api/creative/play/999").status_code == 404
        assert c.get("/api/creative/play/1A?fmt=other").status_code == 404

        def refuse(*a):
            raise meta.MetaError("no preview (code 100)")

        monkeypatch.setattr(play, "resolve", refuse)
        r = c.get("/api/creative/play/1A")
        assert r.status_code == 502 and "code 100" in r.json()["detail"] and "tok-secret" not in r.text
        main.app.dependency_overrides.clear()
        assert c.get("/api/creative/play/1A").status_code == 401  # signed in only
    finally:
        main.app.dependency_overrides.clear()
        main.secrets.get_secret.cache_clear()
        features._cache.update(at=0.0, flags=None)
        main._creative_cache.update(at=0.0, page=None)
