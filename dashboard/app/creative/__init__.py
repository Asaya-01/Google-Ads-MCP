"""The Creative tab: creative-level Meta analytics (branch dashboard-creative).

Its own job (python -m app.creative.job) pulls ad x day Insights with the
video and funnel fields the D2C cache drops, the ad / creative objects and
the audience breakdowns, into cache/creative/ in the dashboard bucket, and
builds pages/creative.json. It never reads or writes cache/meta/ or any page
the other tabs use. The quadrant engine (engine.py) runs in the web service
for whatever dates the date bar picks.
"""

from __future__ import annotations

from .. import settings


def config() -> dict:
    return settings.config()["creative"]
