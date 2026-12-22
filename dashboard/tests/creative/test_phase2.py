"""Creative tab, Phase 2: tags and their precedence, saved settings, the
enrich job (evidence, one model call per creative, the spending cap), the
Elemental and Audience arithmetic, and their web routes."""

from __future__ import annotations

import copy
import datetime as dt
import json
import shutil
import subprocess
from types import SimpleNamespace as NS

import pytest

from app import meta, settings
from app.creative import audience, build, docs, elemental, engine, enrich, job, meta_pull, overrides, tags
from app.store import LocalStore

from .fake import SALES, TF, ad_object, image, insight, video

CFG = settings.config()
CC = CFG["creative"]
DAY, BEFORE = "2026-12-10", "2026-12-03"
OLD = "2026-10-01T10:00:00+0530"
REVIEW = CC["tags"]["review"]
C1, C2 = ("11", "WOA_Conv_TOF_Sales_UAS"), ("12", "WOA_Conv_BOF_Sales")
# ad id, campaign, name, spend, purchases, value, creative
ADS = [
    ("1", C1, "Adv_UAS_NipunKapur_GreenScreen_Video_UGC_011026", 1000, 5, 1500, video("c1", "101", "short copy here")),
    ("2", C1, "Adv_UAS_BinduShree_GreenScreen_Video_UGC_011026", 1000, 5, 1000, video("c2", "102", "word " * 20)),
    ("3", C1, "Adv_ITB_HariniSI_GreenScreen_Video_UGC_011026", 2000, 5, 2000, video("c3", "103", "word " * 60)),
    ("4", C2, "BOF_UAS_Subha_Application_Video_UGC_011026", 1000, 5, 2000, video("c4", "104")),
    ("5", C2, "BOF_UAS_Meera_Application_Video_UGC_011026", 1000, 5, 3000, video("c5", "105")),
    ("6", C2, "BOF_ITB_Kavya_Application_Video_UGC_011026", 2000, 5, 5500, video("c6", "106")),
    ("7", C2, "BOF_UAS+ITB+KNE_Buy3@999_Static1_Offer_011026", 1000, 5, 4000, image("c7", "H7")),
    ("8", C2, "BOF_UAS_Asha_GreenScreen_Video_UGC_011026", 10, 0, 0, video("c8", "108")),  # too small to judge
]


def _page():
    days = {}
    for day in (BEFORE, DAY):
        rows = [{**meta_pull.row_of(insight(day, SALES, c[0], c[1], a, n, sp, 10000, link=200, pur=pur, val=val, atc=20,
                                            v3s=3000, plays=8000, thru=900), CFG), "campaign_name": c[1], "adset_name": "AS", "ad_name": n}
                for a, c, n, sp, pur, val, _ in ADS]
        days[day] = rows
    return build.build(days, {"ads": {a: ad_object(a, n, OLD, cr) for a, _, n, _, _, _, cr in ADS}}, None, CFG)


# ---------------------------------------------------------------- tags
def test_name_and_meta_tags():
    t = tags.merged(_page(), None, None, CFG, CC)
    one = t["v:101"]
    assert one["format"] == {"value": "Green Screen", "source": "name_parse", "confidence": 0.9}
    assert one["category"]["value"] == "Underarm Pigmentation" and one["creator"]["value"] == "NipunKapur"
    assert one["cta"] == {"value": "Shop now", "source": "meta", "confidence": 1.0}
    assert [t[f"v:10{i}"]["copy"]["value"] for i in (1, 2, 3)] == CC["tags"]["dimensions"]["copy"]["values"]
    assert one["hook"] == {"value": tags.PENDING, "source": None, "confidence": None}
    assert t["v:104"]["structure"]["value"] == "Application demo"
    combo = t["i:H7"]
    assert combo["category"]["value"] == "Combo/Bundle" and combo["hero"]["value"] == tags.MULTI
    assert combo["offer"]["value"] == "Bundle/Tiered Savings"
    assert "structure" not in combo and "length" not in combo  # a still has neither


def test_every_configured_tag_value_is_allowed():
    dims = CC["tags"]["dimensions"]
    for tok, tg in CC["tags"]["concept_tags"].items():
        for d, v in tg.items():
            assert v in dims[d]["values"], (tok, d, v)
    codes = {c["code"] for c in CFG["meta_view"]["sku_codes"]}
    for sku, cat in CC["tags"]["sku_category"].items():
        assert sku in codes and cat in dims["category"]["values"], sku
    for sec in CC["tags"]["sections"].values():
        assert all(d in dims or d == "length" for d in sec["dims"])


def test_manual_wins_and_clearing_brings_the_automatic_tag_back(tmp_path):
    db, page = docs.backend(LocalStore(str(tmp_path))), _page()
    index = {"items": {"v:101": {"state": "tagged", "tags": {"hook": {"value": "Myth Buster", "confidence": 0.6}, "zone": {"value": REVIEW, "confidence": 0.3}}}}}
    tags.save(db, page, "v:101", {"format": "Meme/Reel Trend", "hook": "Problem Callout"}, "a@example.com", CFG, CC)
    t = tags.merged(page, index, db.all(tags.COLL), CFG, CC)["v:101"]
    assert t["format"]["value"] == "Meme/Reel Trend" and t["hook"]["source"] == "manual"
    assert t["zone"] == {"value": REVIEW, "source": None, "confidence": None}
    tags.save(db, page, "v:101", {"format": None, "hook": None}, "b@example.com", CFG, CC)
    t = tags.merged(page, index, db.all(tags.COLL), CFG, CC)["v:101"]
    assert t["format"]["source"] == "name_parse" and t["hook"] == {"value": "Myth Buster", "source": "ai_vision", "confidence": 0.6}
    audit = db._load()["audit"]
    assert [a["user"] for a in audit] == ["a@example.com", "b@example.com"] and audit[0]["changes"]["hook"] == "Problem Callout"
    for bad in ({"hook": "Nonsense"}, {"cta": "Shop now"}, {"nope": "x"}, {}):
        with pytest.raises(ValueError):
            tags.save(db, page, "v:101", bad, "a@example.com", CFG, CC)
    with pytest.raises(KeyError):
        tags.save(db, page, "v:nope", {"hook": "Myth Buster"}, "a@example.com", CFG, CC)


def test_length_buckets():
    assert [tags.length_bucket(s, CC) for s in (None, 8, 15, 16, 60, 61, 120, 121)] == [
        None, "0-15s", "0-15s", "16-30s", "31-60s", "1-2m", "1-2m", "2m+"]


# ---------------------------------------------------------------- settings
def test_settings_are_checked_and_laid_over_the_defaults(tmp_path):
    db = docs.backend(LocalStore(str(tmp_path)))
    before = copy.deepcopy(CC)
    overrides.save(db, {"benchmarks_roas": {"TOF": 1.4}, "monthly_cap_inr": 900,
                        "concept_tags": {"greenscreen": {"format": "Meme/Reel Trend"}}}, CC, "a@example.com")
    c = overrides.apply(CC, overrides.load(db))
    assert c["benchmarks_roas"]["TOF"] == 1.4 and c["benchmarks_roas"]["MOF"] == CC["benchmarks_roas"]["MOF"]
    assert c["ai"]["monthly_cap_inr"] == 900 and CC == before
    assert tags.merged(_page(), None, None, CFG, c)["v:101"]["format"]["value"] == "Meme/Reel Trend"
    for bad in ({"benchmarks_roas": {"TOF": -1}}, {"benchmarks_roas": {"XOF": 1}}, {"gates": {"learning_hours": "72"}},
                {"monthly_cap_inr": True}, {"monthly_cap_inr": float("nan")}, {"concept_tags": {"X": {"format": "nope"}}}):
        with pytest.raises(ValueError):
            overrides.save(db, bad, CC, "a@example.com")
    overrides.save(db, {"reset": True}, CC, "a@example.com")
    assert overrides.apply(CC, overrides.load(db)) == CC


# ---------------------------------------------------------------- the enrich job
class FakeClient:
    """Answers the first allowed value of every field it is asked for."""

    def __init__(self, tokens=(3000, 200), stop="end_turn"):
        self.calls, self.tokens, self.stop = [], tokens, stop
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        props = kw["output_config"]["format"]["schema"]["properties"]
        out = {d: {"value": p["properties"]["value"]["enum"][0], "confidence": "high"} for d, p in props.items()}
        return NS(stop_reason=self.stop, model=kw["model"], content=[NS(type="text", text=json.dumps(out))],
                  usage=NS(input_tokens=self.tokens[0], output_tokens=self.tokens[1], cache_read_input_tokens=0, cache_creation_input_tokens=0))


NOW = dt.datetime(2026, 12, 11, 8, 20, tzinfo=job.IST)


@pytest.fixture
def store(tmp_path, monkeypatch):
    st = LocalStore(str(tmp_path))
    st.put_json(job.PAGE, _page())
    st.put_json(job.OBJECTS, {"ads": {a: ad_object(a, n, OLD, cr) for a, _, n, _, _, _, cr in ADS}})
    monkeypatch.setattr(enrich.secrets, "get_secret", lambda name: "tok")
    monkeypatch.setattr(enrich, "video_files", lambda *a: {})
    return st


def test_enrich_asks_once_per_creative_and_only_for_what_is_missing(store):
    ai = FakeClient()
    s = enrich.run(store, now=NOW, client=ai)
    assert s["errors"] == {} and s["backlog"] == 0
    # the seven videos have copy; the still has no picture or copy to look at
    assert len(ai.calls) == 7 and s["no_asset"] == 1
    asked = ai.calls[0]["output_config"]["format"]["schema"]["properties"]
    # copy only: nothing visual, and what the name already says is not asked
    assert set(asked) == {"claim", "offer"}
    assert REVIEW in asked["claim"]["properties"]["value"]["enum"]
    assert ai.calls[0]["model"] == CC["ai"]["tagging_model"]
    said = json.dumps(ai.calls[0]["messages"])
    assert "video itself is not available" in said and "GreenScreen" not in said  # the ad name is not shown
    again = FakeClient()
    enrich.run(store, now=NOW, client=again)
    assert again.calls == []  # nothing changed: nothing is paid for twice
    page = store.get_json(job.PAGE)
    page["creatives"]["v:101"]["body"] = "brand new copy"
    store.put_json(job.PAGE, page)
    enrich.run(store, now=NOW, client=again)
    assert len(again.calls) == 1
    led = store.get_json(enrich.LEDGER)["2026-12"]
    assert led["calls"] == 8 and led["usd"] == pytest.approx(8 * (3000 * 2 + 200 * 10) / 1e6)


def test_the_cap_stops_calls_before_it_is_passed_and_a_new_month_goes_on(store):
    db = docs.backend(store)
    # room for one call only: each costs 500000 tokens x $2 = $1 = ₹88
    overrides.save(db, {"monthly_cap_inr": 90}, CC, "a@example.com")
    ai = FakeClient(tokens=(500000, 0))
    s = enrich.run(store, now=NOW, client=ai)
    assert len(ai.calls) == 1 and s["stopped"] == "the monthly AI cap" and s["spent_inr"] <= s["cap_inr"]
    assert s["backlog"] > 0
    assert enrich.run(store, now=NOW, client=ai)["stopped"] and len(ai.calls) == 1
    enrich.run(store, now=dt.datetime(2027, 1, 1, 1, tzinfo=job.IST), client=ai)
    assert len(ai.calls) == 2


def test_no_ai_when_the_saved_cap_cannot_be_read(store, monkeypatch):
    monkeypatch.setattr(enrich.overrides, "load", lambda db: 1 / 0)
    ai = FakeClient()
    s = enrich.run(store, now=NOW, client=ai)
    assert ai.calls == [] and "settings" in s["errors"]


def test_refusals_are_not_paid_for_twice_and_a_broken_service_stops_the_run(store, monkeypatch):
    no = FakeClient(stop="refusal")
    enrich.run(store, now=NOW, client=no)
    n = len(no.calls)
    enrich.run(store, now=NOW, client=no)
    assert len(no.calls) == n == 7
    assert store.get_json(enrich.LEDGER)["2026-12"]["calls"] == 7  # a refusal is still billed

    monkeypatch.setattr(enrich, "MAX_STREAK", 2)
    store.put_json(enrich.INDEX, {"items": {}})
    bad = FakeClient(stop="max_tokens")
    s = enrich.run(store, now=NOW, client=bad)
    assert "tagging" in s["errors"] and s["stopped"] == "2 failures in a row" and len(bad.calls) == 2


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_enrich_reads_a_shared_video(store, monkeypatch, tmp_path):
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x568:rate=10:duration=8", "-f", "lavfi", "-i", "sine=duration=8", "-pix_fmt", "yuv420p", str(clip)], check=True)
    monkeypatch.setattr(enrich, "video_files", lambda cfg, tok, ids, log: {"103": {"source": "https://x.fbcdn.net/v.mp4", "length": 8}})
    monkeypatch.setattr(enrich, "fetch_video", lambda url, dst, mb: shutil.copy(clip, dst))
    monkeypatch.setattr(enrich, "transcribe", lambda path, ecfg, tmp: ("Stop scrubbing your underarms", "en"))
    ai = FakeClient()
    s = enrich.run(store, now=NOW, client=ai, limit=1)  # the biggest spender: ad 3
    rec = store.get_json(enrich.INDEX)["items"]["v:103"]
    assert rec["evidence"] == ["frames", "transcript", "copy"] and rec["video"] == "read" and rec["length"] == pytest.approx(8, abs=0.2)
    body = ai.calls[0]["messages"][0]["content"]
    assert sum(b["type"] == "image" for b in body) == len(CC["enrich"]["hook_frames"]) + 1
    assert "Stop scrubbing" in body[-1]["text"]
    asked = ai.calls[0]["output_config"]["format"]["schema"]["properties"]
    assert {"hook", "structure", "language", "zone"} <= set(asked) and "format" not in asked
    assert store.get_json(enrich.ASSET.format(docs.key_id("v:103")))["transcript"].startswith("Stop")
    assert s["videos_read"] == 1
    t = tags.merged(store.get_json(job.PAGE), store.get_json(enrich.INDEX), {}, CFG, CC)["v:103"]
    assert t["length"]["value"] == "0-15s" and t["hook"]["source"] == "ai_vision"


def test_video_files_uses_page_tokens_only_for_what_the_token_cannot_read(monkeypatch):
    asked = []

    def multi(cfg, ids, params, token, size=50):
        asked.append((token, list(ids)))
        have = {"tok": {"101": "https://a.fbcdn.net/1.mp4", "102": "https://evil.example.com/2.mp4"}, "page": {"102": "https://a.fbcdn.net/2.mp4"}}[token]
        return {i: {"source": have[i], "length": 9} for i in ids if i in have}, []

    monkeypatch.setattr(meta_pull, "multi_get", multi)
    monkeypatch.setattr(meta, "_pages", lambda url, params: [{"id": "1", "access_token": "page"}])
    log = []
    got = enrich.video_files(CFG, "tok", ["101", "102", "103"], log)
    assert got["101"]["source"].endswith("1.mp4") and got["102"]["source"] == "https://a.fbcdn.net/2.mp4" and "103" not in got
    assert asked == [("tok", ["101", "102", "103"]), ("page", ["102", "103"])]
    assert "page" not in " ".join(log)  # no token in the log


# ---------------------------------------------------------------- Elemental
def test_elemental_compares_each_tag_with_its_own_stage_line():
    page = _page()
    v = engine.view(page, [DAY], [BEFORE], "creative", CC)
    t = tags.merged(page, None, None, CFG, CC)
    d = elemental.compute(page, v, t, CC, SALES, media="Video", section="attention", metric="roas")
    rows = {r["value"]: r for r in next(c for c in d["cards"] if c["dim"] == "format")["rows"]}
    green, demo = rows["Green Screen"], rows["Product Demo/Texture"]
    # TOF: 4500 / 4000 = 1.125 against 1.0; BOF: 10500 / 4000 = 2.625 against 3.5
    assert green["metric"] == pytest.approx(1.125) and green["index"] == pytest.approx(1.125)
    assert demo["metric"] == pytest.approx(2.625) and demo["index"] == pytest.approx(0.75)
    assert green["score"] == 100 and demo["score"] == 67  # the higher raw ROAS does not win
    assert (green["verdict"], demo["verdict"]) == ("Winner", "Underperforming")
    assert green["creatives"] == 3 and d["judged"] == 6 and d["creatives"] == 7  # the ₹10 one is not judged
    assert green["share"] == pytest.approx(0.5) and green["prev"] == pytest.approx(1.125)
    # only one stage's worth of tags pairs up often enough, and it is under its line
    assert d["combos"] == {"2": [], "3": []}
    pair = elemental.compute(page, v, t, CC, SALES, metric="hook")["combos"]["2"][0]
    assert {x["value"] for x in pair["tags"]} == {"Product Demo/Texture", "Application demo"} and pair["creatives"] == 3
    # creators appear once each: below the 3-creative minimum, so no score
    assert all(r["score"] is None for r in next(c for c in d["cards"] if c["dim"] == "creator")["rows"])


def test_elemental_costs_and_retention():
    page = _page()
    v = engine.view(page, [DAY], [], "creative", CC)
    t = tags.merged(page, None, None, CFG, CC)
    d = elemental.compute(page, v, t, CC, SALES, section="mix", metric="cpa", unit=v["items"][0]["unit"])
    assert d["higher"] is False and d["overall"]["index"] == pytest.approx(1)
    r = elemental.compute(page, v, t, CC, SALES, section="retention", media="Image")
    assert r["media"] == "Video" and r["metric"] == "hold" and r["overall"]["value"] == pytest.approx(0.3)
    assert [c["dim"] for c in r["cards"]] == ["structure", "length"] and len(r["retention"]["all"]) == 5
    img = elemental.compute(page, v, t, CC, SALES, section="attention", media="Image")
    assert img["metric"] == "roas" and "hook" not in img["metrics"] and "structure" not in [c["dim"] for c in img["cards"]]


def test_top_funnel_is_never_judged_on_roas():
    for media in ("Video", "Image"):
        assert not {"roas", "cpa", "cvr"} & set(elemental.metrics_for("top_funnel", media))
    assert not {"roas", "cpa"} & set(audience.metrics_for("top_funnel"))


# ---------------------------------------------------------------- Audience
def _aud(page):
    def r(ad, seg, spend, pur, val):
        return {"ad_id": ad, "segment": seg, "spend": spend, "impressions": 1000, "link_clicks": 10, "purchases": pur, "value": val, "atc": 0, "v3s": 0}

    rows = {DAY: [r("1", "female", 100, 10, 300), r("2", "female", 100, 10, 100), r("4", "male", 100, 20, 100), r("4", "unknown", 5, 1, 900), r("gone", "male", 999, 1, 1)]}
    return audience.pack(audience.build({"gender": rows, "age": {}}, [a["id"] for a in page["ads"]]))


def test_audience_scores_against_the_best_segment_with_enough_results():
    page = _page()
    d = audience.compute(_aud(page), page, CC, SALES, [DAY, "2026-12-09"], [BEFORE])
    g = d["dims"]["gender"]
    rows = {x["segment"]: x for x in g["rows"]}
    assert rows["female"]["metric"] == 2 and rows["female"]["score"] == 100
    assert rows["male"]["score"] == 50 and rows["male"]["spend"] == 100  # an ad outside the tab is left out
    assert rows["unknown"]["metric"] == 180 and rows["unknown"]["score"] is None  # one purchase sets no scale
    assert g["average"] == pytest.approx(1400 / 305) and g["days"] == 1 and g["days_asked"] == 2 and not g["compared"]
    one = audience.compute(_aud(page), page, CC, SALES, [DAY], ckey="v:101")
    assert [x["segment"] for x in one["dims"]["gender"]["rows"]] == ["female"]
    cost = audience.compute(_aud(page), page, CC, SALES, [DAY], metric="cpa")
    r = {x["segment"]: x["score"] for x in cost["dims"]["gender"]["rows"]}
    assert r["male"] == 100 and r["female"] == 50
    assert cost["dims"]["age"]["rows"] == []


def test_breakdown_drops_thruplays_when_meta_refuses_them(monkeypatch):
    asked = []

    def insights(base, account, params):
        asked.append(params["fields"])
        if "thruplay" in params["fields"]:
            raise meta.MetaError("(#100) not available with this breakdown")
        return [{**insight(DAY, SALES, "1", "x", "9", "x", 10, 100, lpv=3), "age": "25-34"}]

    monkeypatch.setattr(meta, "_insights", insights)
    rows = meta_pull.breakdown("tok", CFG, SALES, ["age"], DAY, DAY)
    assert len(asked) == 2 and rows[0]["lpv"] == 3 and rows[0]["segment"] == "25-34"


# ---------------------------------------------------------------- routes
def test_routes(store, monkeypatch):
    from fastapi.testclient import TestClient

    from app import features, main

    page = store.get_json(job.PAGE)
    aud = _aud(page)
    store.put_json(audience.PAGE, {**aud, "dims": {k: {**x, "rows": {c: list(v) for c, v in x["rows"].items()}} for k, x in aud["dims"].items()}})

    def reset():
        features._cache.update(at=0.0, flags=None)
        main._creative_cache.update(at=0.0, page=None)
        main._creative_docs.update(at=0.0, over=None, manual={}, na=None)
        main._creative_index.update(at=0.0, index=None)
        main._creative_aud.update(at=0.0, page=None)
        main._creative_views.clear()

    monkeypatch.setattr(main, "store", lambda: store)
    main.app.dependency_overrides[main.current_user] = lambda: "someone@example.com"
    try:
        c = TestClient(main.app)
        reset()
        for m, p in (("get", "tags"), ("get", "settings"), ("get", "transcript?ckey=x"), ("post", "elemental"), ("post", "audience")):
            assert getattr(c, m)(f"/api/creative/{p}").status_code == 404, p  # flag off
        store.put_json("config/flags.json", {"creative": True})
        reset()
        q = {"cur_days": [DAY], "prev_days": [BEFORE], "account": SALES}
        got = c.get("/api/creative/tags").json()
        assert got["tags"]["v:101"]["format"] == ["Green Screen", "name_parse", 0.9] and got["dims"]["cta"]["edit"] is False
        assert c.post("/api/creative/elemental", json={**q, "section": "attention"}).json()["metric"] == "hook"
        assert c.post("/api/creative/audience", json=q).json()["dims"]["gender"]["rows"]
        r = c.post("/api/creative/tags", json={"ckey": "v:101", "tags": {"hook": "Myth Buster"}})
        assert r.json()["tags"]["hook"] == ["Myth Buster", "manual", 1.0]
        assert c.get("/api/creative/tags").json()["tags"]["v:101"]["hook"][1] == "manual"
        s = c.post("/api/creative/settings", json={"benchmarks_roas": {"TOF": 2}}).json()
        assert s["current"]["benchmarks_roas"]["TOF"] == 2 and s["defaults"]["benchmarks_roas"]["TOF"] == CC["benchmarks_roas"]["TOF"]
        v = c.post("/api/creative/view", json=q).json()
        assert next(u for u in v["units"].values() if u["stage"] == "TOF")["line"] == 2  # the quadrants follow the new line
        assert c.get("/api/page/creative").json()["settings"]["benchmarks_roas"]["TOF"] == 2
        assert c.get("/api/creative/transcript", params={"ckey": "v:101"}).json()["transcript"] is None
        for path, body, code in (("tags", {"ckey": "v:101", "tags": {"hook": "x"}}, 400), ("tags", {"ckey": "nope", "tags": {"hook": "Myth Buster"}}, 404),
                                 ("elemental", {**q, "account": TF + "9"}, 400), ("elemental", {**q, "section": "x"}, 400),
                                 ("audience", {**q, "ckey": "nope"}, 404), ("settings", {"gates": {"x": 1}}, 400), ("elemental", [], 400)):
            assert c.post(f"/api/creative/{path}", json=body).status_code == code, (path, body)
    finally:
        main.app.dependency_overrides.clear()
        reset()
