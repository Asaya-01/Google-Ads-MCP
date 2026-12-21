"""Synthetic Creative inputs in Meta's own shapes (every id, name and figure
is made up: the repository is public)."""

from __future__ import annotations

SALES = "act_666565859450360"
TF = "act_1040064540569018"


def acts(**kv) -> list[dict]:
    return [{"action_type": k, "value": str(v)} for k, v in kv.items() if v is not None]


def insight(day, acct, camp_id, camp, ad_id, ad, spend, imp, link=0, pur=0, val=0.0, atc=0, lpv=0, v3s=0,
            thru=0, plays=0, adset="AS1", attribution="1d_view_7d_click_1d_ev") -> dict:
    """One raw ad x day insights row, as Meta returns it."""
    return {
        "date_start": day, "date_stop": day, "account_id": acct.replace("act_", ""),
        "campaign_id": camp_id, "campaign_name": camp, "adset_id": f"{camp_id}9", "adset_name": adset,
        "ad_id": ad_id, "ad_name": ad, "spend": f"{spend:.2f}", "impressions": str(imp), "reach": str(imp // 2),
        "inline_link_clicks": str(link), "outbound_clicks": acts(outbound_click=link),
        "actions": acts(omni_purchase=pur or None, purchase=pur or None, omni_add_to_cart=atc or None,
                        add_to_cart=atc or None, landing_page_view=lpv or None, video_view=v3s or None,
                        link_click=link or None),
        "action_values": acts(omni_purchase=val or None),
        "video_play_actions": acts(video_view=plays) if plays else [],
        "video_thruplay_watched_actions": acts(video_view=thru) if thru else [],
        "video_avg_time_watched_actions": acts(video_view=6) if plays else [],
        "attribution_setting": attribution,
    }


def ad_object(ad_id, name, created, creative) -> dict:
    return {"id": ad_id, "name": name, "created_time": created, "effective_status": "ACTIVE", "creative": creative}


def video(cid, vid, body="Synthetic copy"):
    return {"id": cid, "object_type": "VIDEO", "video_id": vid, "body": body, "call_to_action_type": "SHOP_NOW"}


def image(cid, h):
    return {"id": cid, "object_type": "PHOTO", "image_hash": h}
