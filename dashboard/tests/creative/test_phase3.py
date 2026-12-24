"""Launch Decay and Competitor."""

import copy
import datetime as dt
import importlib.util
import json
import pathlib

import pytest

from app import settings
from app.creative import competitors as K
from app.creative import decay
from app.creative.engine import SUMS
from app.store import LocalStore

CC = settings.config()["creative"]
ACC = "act_1"
D0 = dt.date(2026, 10, 1)


def page(ads, days=40):
    """ads: {id: {"created", "days": {day index: {sum: value}}, ...}}."""
    dates = [(D0 + dt.timedelta(days=i)).isoformat() for i in range(days)]
    rows = {k: [] for k in ("d", "a", *SUMS)}
    meta = []
    for n, (aid, x) in enumerate(ads.items()):
        meta.append({"id": aid, "ckey": aid, "unit": f"{ACC}|TOF", "created": x.get("created", dates[min(x["days"])])})
        for di, s in x["days"].items():
            rows["d"].append(di)
            rows["a"].append(n)
            for k in SUMS:
                rows[k].append(s.get(k, 0))
    return {"dates": dates, "ads": meta, "rows": rows, "creatives": {a: {"format": "Video", "name": a} for a in ads},
            "accounts": {ACC: {"role": "sales", "label": "Sales"}},
            "units": {f"{ACC}|TOF": {"account": ACC, "stage": "TOF", "label": "TOF"}}}


def day(roas, spend=1000.0, pur=2):
    return {"spend": spend, "val": spend * roas, "pur": pur, "imp": 1000, "link": 20}


def test_decay_day_is_the_first_20_percent_drop_of_the_recent_average():
    # launched on index 5; ROAS 2 for 10 days, then 1
    steady = {i: day(2) for i in range(5, 40)}
    drops = {i: day(2 if i < 15 else 1) for i in range(5, 40)}
    r = decay.compute(page({"a": {"days": drops}, "b": {"days": steady}}), ACC, metric="roas")
    by = {x["key"]: x for x in r["rows"]}
    # purchases come at 2 a day and 5 are needed, so the average is 3 days wide:
    # day 11 = (2+2+1)/3 = 1.67 is still within 20%... below 1.6 only on day 12
    assert by["a"]["day"] == 12 and by["a"]["base"] == pytest.approx(2)
    assert by["a"]["change"] == pytest.approx(4 / 3 / 2 - 1)
    assert by["b"]["day"] is None
    assert r["launched"] == 2 and r["judged"] == 2 and r["decayed"] == 1
    assert by["a"]["stage_too"] is False  # the other creative held the stage up


def test_costs_get_worse_upwards_and_a_thin_first_week_is_not_judged():
    d = {i: {"spend": 1000, "pur": 4 if i < 15 else 2, "val": 1} for i in range(5, 30)}
    r = decay.compute(page({"a": {"days": d}, "thin": {"days": {i: day(2, 10, 0) for i in range(5, 30)}}}), ACC, metric="cpa")
    assert [x["key"] for x in r["rows"]] == ["a"] and r["launched"] == 2
    assert r["rows"][0]["base"] == pytest.approx(250) and r["rows"][0]["change"] > 0.2


def test_creatives_older_than_the_history_have_no_launch():
    pg = page({"old": {"created": "2026-08-01", "days": {i: day(2) for i in range(40)}},
               "undated": {"created": None, "days": {i: day(2) for i in range(40)}},
               "new": {"days": {i: day(2) for i in range(9, 40)}}})
    assert {k[0] for k in decay.launches(pg)} == {"new"}


def test_survival_counts_young_creatives_only_while_they_ran():
    rows = [{"day": 10, "seen": 30}, {"day": None, "seen": 9}, {"day": None, "seen": 30}]
    s = decay.survival(rows, 30)
    assert s[8] == 1 and s[9] == pytest.approx(0.5) and s[29] == pytest.approx(0.5)


# ------------------------------------------------------------- competitors
PAGE, OWN = CC["competitors"][0]["page_id"], next(c["page_id"] for c in CC["competitors"] if c.get("own"))
NOW = dt.datetime(2026, 12, 30, 12, tzinfo=K.IST)


def ts(d, h=10):
    return int(dt.datetime(2026, 12, d, h, tzinfo=K.IST).timestamp())


def ad(i, d, title="Tan gone", **k):
    return {"id": str(10000 + i), "page_id": int(PAGE), "ad_creation_time": ts(d), "ad_delivery_start_time": ts(d), "ad_creative_link_title": title, **k}


def sync(day_, active, total, inactive=(), themes=None, pid=PAGE):
    return K.clean({"synced_at": f"2026-12-{day_:02d}T12:00:00+05:30", "pages": {pid: {
        "ACTIVE": {"total": total, "ads": active}, "INACTIVE": {"total": len(inactive), "ads": list(inactive)}, "themes": themes or {}}}}, CC, NOW)


def test_missing_ads_are_stopped_only_when_the_list_reaches_them():
    led = K.fold(None, sync(10, [ad(3, 9), ad(2, 8), ad(1, 7)], 100))
    # the next list goes back to the 8th: ad 3 should be on it, ad 1 is out of reach
    led = K.fold(led, sync(12, [ad(5, 11), ad(2, 8)], 100))
    ads = led["pages"][PAGE]["ads"]
    assert ads["10003"]["stopped"] and "stopped" not in ads["10001"] and "stopped" not in ads["10002"]
    state = {a["id"]: a["state"] for a in K.feed(led, CC)}
    assert state == {"10001": "Not seen since", "10002": "Live", "10003": "Stopped", "10005": "Live"}
    # when every live ad is listed, whatever is missing has stopped
    led = K.fold(led, sync(13, [ad(5, 11)], 1))
    assert led["pages"][PAGE]["ads"]["10001"]["stopped"]


def test_survival_needs_enough_known_fates():
    ads = {str(i): {"start": "2026-12-01T00:00:00+05:30", "last_live": "2026-12-20T00:00:00+05:30"} for i in range(9)}
    assert K.survival(ads, 14) == {"known": 9, "share": None}
    ads["x"] = {"start": "2026-12-01T00:00:00+05:30", "last_live": "2026-12-04T00:00:00+05:30",
                "stopped": "2026-12-06T00:00:00+05:30", "stopped_after": "2026-12-04T00:00:00+05:30"}
    assert K.survival(ads, 14) == {"known": 10, "share": 0.9}


def test_gaps_compare_shares_and_pulse_drops_what_it_lacks():
    th = lambda n: {"tan": {"total": n, "ads": [ad(900 + n, 9)] if n else []}, "sweat": {"total": 5, "ads": []}}  # noqa: E731
    led = K.fold(None, sync(10, [ad(i, 9) for i in range(4)], 100, themes=th(50)))
    own = sync(10, [ad(50, 9, page_id=int(OWN))], 10, themes={**th(0), "junk": {"total": 3}}, pid=OWN)
    assert "junk" not in own["pages"][OWN]["themes"]
    v = K.view(K.fold(led, own), CC)
    by = {g["term"]: g for g in v["gaps"]}
    assert by["tan"]["verdict"] == "Gap" and by["tan"]["share"] == 0.5 and by["sweat"]["verdict"] == "Covered"
    assert v["gaps"][0]["term"] == "tan"
    for b in v["brands"]:  # one followed brand is no median to compare with
        assert b["pulse"]["score"] is None


def test_the_upload_is_checked():
    with pytest.raises(ValueError):
        K.clean({"pages": {}}, CC, NOW)
    with pytest.raises(ValueError):
        K.clean({"synced_at": "2027-06-01T00:00:00", "pages": {PAGE: {}}}, CC, NOW)
    d = sync(10, [ad(1, 9, "a | a | b"), {"id": "x<script>"}, ad(2, 9, page_id=999)], 3)
    assert [(a["id"], a["title"]) for a in d["pages"][PAGE]["ACTIVE"]["ads"]] == [("10001", "a | b")]


def test_syncs_are_kept_and_never_overwritten(tmp_path):
    st = LocalStore(str(tmp_path))
    K.save(st, sync(10, [ad(1, 9)], 5), "me")
    with pytest.raises(ValueError):
        K.save(st, sync(10, [ad(2, 9)], 5), "me")
    K.save(st, sync(11, [ad(2, 10)], 5), "me")
    assert len(list((tmp_path / "creative/competitors/raw").rglob("*.json"))) == 2


def test_api_refusal_is_noted_and_retried_weekly(tmp_path, monkeypatch):
    st, log, calls = LocalStore(str(tmp_path)), [], []
    monkeypatch.setattr(K, "from_api", lambda *a: calls.append(1) or (None, "nothing"))
    for d in (0, 1, 8):
        K.job_step(st, "tok", settings.config(), NOW + dt.timedelta(days=d), log)
    assert len(calls) == 2 and st.get_json(K.STATUS)["api_ok"] is False and st.get_json(K.LEDGER) is None


def test_the_session_tool_reads_raw_answers():
    p = pathlib.Path(__file__).parents[2] / "tools/competitors_from_session.py"
    spec = importlib.util.spec_from_file_location("cfs", p)
    T = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(T)

    def pair(i, inp, res):
        return [json.dumps({"timestamp": f"2026-12-10T0{i}:00:00Z", "message": {"content": c}}) for c in (
            [{"type": "tool_use", "id": f"t{i}", "name": "mcp__Meta_Ads__ads_library_search", "input": inp}],
            [{"type": "tool_result", "tool_use_id": f"t{i}", "content": [{"type": "text", "text": json.dumps({"results": json.dumps(res)})}]}])]

    q = {"page_ids": [PAGE], "ad_active_status": "ACTIVE"}
    lines = pair(1, {**q, "limit": 50}, {"estimated_total_count": 9, "ads": [ad(1, 9), ad(2, 9)]}) \
        + pair(2, {**q, "limit": 5}, {"estimated_total_count": 9, "ads": [ad(1, 9)]}) \
        + pair(3, {**q, "limit": 2, "search_terms": "tan"}, {"estimated_total_count": 4, "ads": []})
    doc = T.collect(T.answers(lines), {PAGE})
    got = K.clean(copy.deepcopy(doc), CC, NOW)["pages"][PAGE]
    assert len(got["ACTIVE"]["ads"]) == 2 and got["themes"]["tan"]["total"] == 4


# ------------------------------------------- competitors' videos in the page
class Answer:
    def __init__(self, status, doc=None):
        self.status_code, self.doc = status, doc

    def json(self):
        if self.doc is None:
            raise ValueError
        return self.doc


FB = "https://video-lga3-1.xx.fbcdn.net/v/"


def test_an_ad_gives_its_videos_and_pictures_in_order():
    from app.creative import ad_media as M

    got = M.items({
        "videos": [{"video_hd_url": FB + "a.mp4?oe=1", "video_sd_url": FB + "as.mp4", "video_preview_image_url": FB + "a.jpg"}],
        "images": [{"original_image_url": "", "resized_image_url": FB + "b.jpg"}],
        "cards": [{"video_hd_url": None, "video_sd_url": FB + "c.mp4"}, {"original_image_url": FB + "b.jpg?again"},
                  {"original_image_url": "https://evil.example/x.jpg"}, {"video_hd_url": "javascript:alert(1)"}],
        "extra_images": None})
    assert [(i["type"], i["url"]) for i in got] == [("video", FB + "a.mp4?oe=1"), ("image", FB + "b.jpg"), ("video", FB + "c.mp4")]
    assert got[0]["alt"] == FB + "as.mp4" and got[0]["poster"] == FB + "a.jpg" and got[2]["alt"] is None


def test_a_lookup_is_kept_until_its_links_run_out(tmp_path, monkeypatch):
    from app.creative import ad_media as M

    st, asked, now = LocalStore(str(tmp_path)), [], 1_800_000_000
    doc = {"success": True, "snapshot": {"videos": [{"video_hd_url": f"{FB}a.mp4?oe={now + 7200:X}"}]}}
    monkeypatch.setattr(M.requests, "get", lambda url, **k: asked.append(k) or Answer(200, doc))
    a = M.resolve(st, "k", "123", PAGE, now)
    assert a["until"] == now + 3600 and M.resolve(st, "k", "123", PAGE, now + 3000) == a and len(asked) == 1
    assert asked[0]["params"] == {"id": "123"}  # nothing but the public ad id
    M.resolve(st, "k", "123", PAGE, now + 3700)
    assert len(asked) == 2


@pytest.mark.parametrize("answer, says", [(Answer(402), "out of credits"), (Answer(403), "refused"), (Answer(404), "taken down"),
                                          (Answer(500), "HTTP 500"), (Answer(200), "HTTP 200"), (Answer(200, {"success": True, "snapshot": {}}), "no video or picture")])
def test_a_failed_lookup_says_why_and_is_not_kept(tmp_path, monkeypatch, answer, says):
    from app.creative import ad_media as M

    st = LocalStore(str(tmp_path))
    monkeypatch.setattr(M.requests, "get", lambda url, **k: answer)
    with pytest.raises(M.MediaError, match=says) as e:
        M.resolve(st, "sekret", "123", PAGE)
    assert "sekret" not in str(e.value) and M.load(st, PAGE) == {}


def test_only_ads_in_the_ledger_can_be_looked_up():
    led = K.fold(None, sync(20, [ad(1, 19)], 1, themes={CC["competitor_themes"][0]["term"]: {"total": 1, "ads": [ad(2, 18)]}}))
    assert K.ad_pages(led) == {"10001": PAGE, "10002": PAGE} and {a["id"] for a in K.feed(led, CC)} == {"10001", "10002"} and K.ad_pages(None) == {}


@pytest.mark.parametrize("snap, fmt", [
    ({"display_format": "VIDEO", "videos": [{"video_sd_url": FB + "a.mp4"}]}, "Video"),
    ({"display_format": "IMAGE", "images": [{"original_image_url": FB + "a.jpg"}]}, "Image"),
    ({"display_format": "CAROUSEL", "cards": [{"video_sd_url": FB + "a.mp4"}, {"original_image_url": FB + "b.jpg"}]}, "Carousel"),
    ({"display_format": "MULTI_IMAGES_CAROUSEL"}, "Carousel"),
    ({"display_format": "DPA", "cards": [{"original_image_url": FB + "b.jpg"}]}, "Catalogue"),
    ({"display_format": "DCO", "cards": [{"video_sd_url": FB + "a.mp4"}]}, "Video"),
    ({"display_format": "DCO", "cards": [{"original_image_url": FB + "a.jpg"}]}, "Image"),
    ({}, "Other")])
def test_an_ads_format(snap, fmt):
    from app.creative import ad_media as M

    assert M.format_of(snap, M.items(snap)) == fmt


def test_finding_formats_stops_when_done_or_at_the_cap_and_keeps_what_it_paid_for(tmp_path, monkeypatch):
    from app.creative import ad_media as M

    st, asked, now = LocalStore(str(tmp_path)), [], 1_800_000_000

    def row(i):
        return {"ad_archive_id": str(i), "snapshot": {"display_format": "IMAGE", "images": [{"original_image_url": f"{FB}{i}.jpg?oe={now + 7200:X}"}]}}

    def get(url, params, **k):
        asked.append(params)
        n = int(params.get("cursor") or 0)
        return Answer(200, {"success": True, "results": [row(n), row(900 + n)], "cursor": str(n + 1)})

    monkeypatch.setattr(M.requests, "get", get)
    ids = {"0", "1", "77"}
    assert M.scan(st, "k", PAGE, ids, {"0", "1"}, now) == {"found": 2, "left": 0, "credits": 2}
    assert set(M.load(st, PAGE)) == {"0", "1"}  # ads we do not list are not kept
    assert M.scan(st, "k", PAGE, ids, {"0", "1"}, now)["credits"] == 0
    assert M.scan(st, "k", PAGE, ids, {"77"}, now) == {"found": 0, "left": 1, "credits": M.MAX_PAGES}
    assert asked[0]["pageId"] == PAGE and asked[0]["country"] == "IN" and "cursor" not in asked[0]

    view = {"follow": [{"page_id": PAGE}], "feed": [{"id": "0"}, {"id": "77"}]}
    M.annotate(st, view, now)
    assert view["feed"][0]["format"] == "Image" and view["feed"][0]["thumb"].startswith(FB) and view["feed"][1] == {"id": "77", "format": None}
    M.annotate(st, view2 := {"follow": view["follow"], "feed": [{"id": "0"}]}, now + 9000)
    assert view2["feed"] == [{"id": "0", "format": "Image"}]  # the picture's link ran out, the format stays

    def out(url, params, **k):
        return get(url, params) if not params.get("cursor") else Answer(402)

    monkeypatch.setattr(M.requests, "get", out)
    st2 = LocalStore(str(tmp_path / "b"))
    with pytest.raises(M.MediaError):
        M.scan(st2, "k", PAGE, ids, {"0", "1"}, now)
    assert set(M.load(st2, PAGE)) == {"0"}
