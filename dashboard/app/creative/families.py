"""One creative, however many times it was uploaded.

Meta gives a video a new id each time it is uploaded, so the same video in a
TOF, a MOF and a BOF campaign has three ids and used to be three creatives.
Creative ids are joined into one when their ads have the same name apart from
the placement prefix and the stage token, with the launch date in the name
and the same format (names.base). Catalogue ads are never joined by name.

apply() rewrites every ad's `ckey` to the family's main id (the one with the
most spend over the kept history), so each sub-tab counts the family once. The
other ids stay in creatives[main]["members"]: tags saved under any of them
still count.
"""

from __future__ import annotations

import re

from . import names

_DATED = re.compile(r"_\d{6}$")
_COPY = re.compile(r"\s*[-–—]\s*copy(\s*\d+)?\s*$", re.I)
JOINED = ("Video", "Image", "Carousel")


def apply(page: dict, cfg: dict) -> dict:
    """The page with its creatives joined. Safe to call twice."""
    if page.get("families"):
        return page
    ads, creatives = page["ads"], page["creatives"]
    up: dict = {}

    def root(x):
        up.setdefault(x, x)
        while up[x] != x:
            up[x] = up[up[x]]
            x = up[x]
        return x

    for a in ads:
        me = root(("c", a["ckey"]))
        fmt = (creatives.get(a["ckey"]) or {}).get("format")
        base = " ".join(names.base(_COPY.sub("", a.get("name") or ""), cfg).upper().split())
        if fmt in JOINED and _DATED.search(base):
            up[root(("n", base, fmt))] = me

    spend: dict[str, float] = dict.fromkeys(creatives, 0.0)
    top: dict[int, float] = {}
    for ai, s in zip(page["rows"]["a"], page["rows"]["spend"]):
        spend[ads[ai]["ckey"]] += s or 0
        top[ai] = top.get(ai, 0) + (s or 0)
    groups: dict = {}
    for k in creatives:
        groups.setdefault(root(("c", k)), []).append(k)
    main_of, out = {}, {}
    for keys in groups.values():
        keys.sort(key=lambda k: (-spend[k], k))
        main = dict(creatives[keys[0]])
        for k in keys[1:]:
            c = creatives[k]
            main["ads"] += c["ads"]
            main["accounts"] = [*main.get("accounts", []), *(x for x in c.get("accounts", []) if x not in main.get("accounts", []))]
            if c.get("launch") and (not main.get("launch") or c["launch"] < main["launch"]):
                main["launch"] = c["launch"]
            for f in ("thumb", "body", "title", "cta", "link"):
                main[f] = main.get(f) or c.get(f)
        if len(keys) > 1:
            main["members"] = keys[1:]
        out[keys[0]] = main
        main_of.update(dict.fromkeys(keys, keys[0]))
    best: dict[str, tuple[float, str]] = {}
    for i, a in enumerate(ads):
        a["ckey"] = main_of[a["ckey"]]
        if a["ckey"] not in best or top.get(i, 0) > best[a["ckey"]][0]:
            best[a["ckey"]] = (top.get(i, 0), a.get("name") or "")
    for k, (_, name) in best.items():
        out[k]["name"] = names.base(_COPY.sub("", name), cfg) or name  # no stage in it: it may run in several
    page["creatives"], page["families"] = out, True
    return page
