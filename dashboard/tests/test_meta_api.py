"""The Meta pull asks again when Meta fails for a moment, instead of leaving
spend blank until the next run."""

import json

import pytest

from app import meta

CFG = {
    "graph_api_version": "v24.0",
    "accounts": {"act_1": "Sales"},
    "purchase_action_types": ["omni_purchase"],
}

ROW = {"date_start": "2026-12-14", "campaign_id": "c1", "campaign_name": "C", "spend": "100",
       "impressions": "10", "clicks": "1",
       "action_values": [{"action_type": "omni_purchase", "value": "300"}]}


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body


def unavailable(transient=True):
    return Resp({"error": {"message": "Service temporarily unavailable", "code": 2,
                           "is_transient": transient, "fbtrace_id": "AbC"}}, 500 if transient else 400)


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    monkeypatch.setattr(meta.time, "sleep", lambda s: None)


def fake(monkeypatch, answers):
    calls = []

    def request(method, url, params=None, timeout=None):
        calls.append((method, url, dict(params or {})))
        a = answers(method, url, params or {}, len(calls))
        return a

    monkeypatch.setattr(meta.requests, "request", request)
    return calls


def test_a_temporary_error_is_asked_again(monkeypatch):
    calls = fake(monkeypatch, lambda m, u, p, n: unavailable() if n < 3 else Resp({"data": [ROW]}))
    rows = meta.fetch_all("t", CFG, "2026-12-13", "2026-12-14", level="campaign", reach=False)
    assert len(calls) == 3
    assert rows[0]["spend"] == 100 and rows[0]["purchase_value"] == 300
    assert "reach" not in calls[0][2]["fields"] and "frequency" not in calls[0][2]["fields"]


def test_a_failing_range_is_asked_day_by_day(monkeypatch):
    def answers(m, u, p, n):
        tr = json.loads(p.get("time_range", "{}"))
        if tr.get("since") != tr.get("until"):
            return unavailable()
        return Resp({"data": [{**ROW, "date_start": tr["since"]}]})

    calls = fake(monkeypatch, answers)
    rows = meta.fetch_all("t", CFG, "2026-12-13", "2026-12-14", level="campaign")
    assert [r["date"] for r in rows] == ["2026-12-13", "2026-12-14"]
    assert calls[-1][2]["limit"] == 100


def test_a_background_report_is_the_last_try(monkeypatch):
    def answers(m, u, p, n):
        if m == "post":
            return Resp({"report_run_id": "777"})
        if u.endswith("/777"):
            return Resp({"async_status": "Job Completed", "async_percent_completion": 100})
        if u.endswith("/777/insights"):
            return Resp({"data": [ROW]})
        return unavailable()

    calls = fake(monkeypatch, answers)
    rows = meta.fetch_all("t", CFG, "2026-12-14", "2026-12-14", level="campaign", patience="short")
    assert rows[0]["spend"] == 100
    assert any(c[0] == "post" for c in calls)


def test_a_lasting_failure_says_what_meta_said(monkeypatch):
    fake(monkeypatch, lambda m, u, p, n: unavailable() if m == "get" else Resp({"report_run_id": "9"}))
    with pytest.raises(meta.MetaError) as e:
        meta.fetch_all("t", CFG, "2026-12-14", "2026-12-14", patience="short")
    assert "Service temporarily unavailable" in str(e.value) and "trace AbC" in str(e.value)


def test_a_real_error_is_not_asked_again(monkeypatch):
    bad = Resp({"error": {"message": "Invalid OAuth access token", "code": 190}}, 400)
    calls = fake(monkeypatch, lambda m, u, p, n: bad)
    with pytest.raises(meta.MetaError, match="Invalid OAuth"):
        meta.fetch_all("t", CFG, "2026-12-14", "2026-12-14")
    assert len(calls) == 1


def test_hourly_and_account_total_retry_too(monkeypatch):
    def answers(m, u, p, n):
        if n == 1:
            return unavailable()
        if "breakdowns" in p:
            return Resp({"data": [{"campaign_id": "c1", "spend": "5",
                                   "hourly_stats_aggregated_by_advertiser_time_zone": "09:00:00 - 09:59:59"}]})
        return Resp({"data": [{"spend": "42"}]})

    fake(monkeypatch, answers)
    assert meta.fetch_hourly("t", CFG, "2026-12-14")[0]["hour"] == 9
    assert meta.day_total("t", CFG, "2026-12-14") == 42


def test_a_network_failure_never_shows_the_token(monkeypatch):
    def boom(method, url, params=None, timeout=None):
        raise meta.requests.ConnectionError(f"failed: {url}?access_token=SECRET123")

    monkeypatch.setattr(meta.requests, "request", boom)
    with pytest.raises(meta.MetaError) as e:
        meta.day_total("SECRET123", CFG, "2026-12-14")
    assert "SECRET123" not in str(e.value)


def test_spend_only_asks_for_no_purchase_actions(monkeypatch):
    calls = fake(monkeypatch, lambda m, u, p, n: Resp({"data": [ROW]}))
    rows = meta.fetch_all("t", CFG, "2026-12-14", "2026-12-14", level="campaign", spend_only=True)
    assert "actions" not in calls[0][2]["fields"]
    assert rows[0]["spend"] == 100 and rows[0]["purchase_value"] is None and rows[0]["spend_only"]
