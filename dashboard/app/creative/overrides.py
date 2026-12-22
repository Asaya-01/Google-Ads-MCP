"""Creative settings: config.json -> creative holds the defaults, and what
people change in the tab's Settings panel is laid over them (collection
creative_settings, one document). Editable: the ROAS benchmarks, the gates,
the AI monthly cap and the concept -> tag map.
"""

from __future__ import annotations

import copy

COLL, DOC = "creative_settings", "current"
MAX_CAP = 100000
MAX_CONCEPTS = 200


def _num(v, lo: float, hi: float, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ValueError(f"{name} must be a number from {lo:g} to {hi:g}")
    return float(v)


def clean(raw, ccfg: dict) -> dict:
    """Only known settings with sensible values; raises ValueError."""
    if not isinstance(raw, dict):
        raise ValueError("Expected an object")
    if raw.get("reset") is True:
        return {}
    out: dict = {}
    for group, hi in (("benchmarks_roas", 50), ("gates", 1000)):
        if group in raw:
            if not isinstance(raw[group], dict):
                raise ValueError(f"{group} must be an object")
            unknown = set(raw[group]) - set(ccfg[group])
            if unknown:
                raise ValueError(f"Unknown {group}: {', '.join(sorted(unknown))}")
            out[group] = {k: _num(v, 0, hi, k) for k, v in raw[group].items()}
    if "monthly_cap_inr" in raw:
        out["monthly_cap_inr"] = _num(raw["monthly_cap_inr"], 0, MAX_CAP, "The AI cap")
    if "concept_tags" in raw:
        dims = ccfg["tags"]["dimensions"]
        cm = raw["concept_tags"]
        if not isinstance(cm, dict) or len(cm) > MAX_CONCEPTS:
            raise ValueError("The concept map must be an object")
        res = {}
        for tok, tags in cm.items():
            tok = str(tok).strip().upper()[:60]
            if not tok or not isinstance(tags, dict):
                raise ValueError("Each concept needs a name and its tags")
            for d, v in tags.items():
                vals = (dims.get(d) or {}).get("values")
                if not isinstance(vals, list) or v not in vals:
                    raise ValueError(f"{tok}: '{v}' is not an allowed {d} tag")
            res[tok] = dict(tags)
        out["concept_tags"] = res
    return out


def apply(ccfg: dict, over: dict | None) -> dict:
    """config.json -> creative with the saved overrides laid over it."""
    if not over:
        return ccfg
    out = copy.deepcopy(ccfg)
    for group in ("benchmarks_roas", "gates"):
        out[group].update({k: v for k, v in (over.get(group) or {}).items() if k in out[group]})
    if over.get("monthly_cap_inr") is not None:
        out["ai"]["monthly_cap_inr"] = over["monthly_cap_inr"]
    if over.get("concept_tags") is not None:
        out["tags"]["concept_tags"] = over["concept_tags"]
    return out


def load(db) -> dict:
    return db.get(COLL, DOC) or {}


def save(db, raw, ccfg: dict, user: str) -> dict:
    new = clean(raw, ccfg)
    rec = {} if isinstance(raw, dict) and raw.get("reset") is True else {**load(db), **new}
    db.put(COLL, DOC, rec, user, "settings", {"changed": sorted(new) or ["reset to defaults"]})
    return rec


def view(ccfg: dict) -> dict:
    """What the Settings panel shows."""
    return {"benchmarks_roas": ccfg["benchmarks_roas"], "gates": ccfg["gates"],
            "monthly_cap_inr": ccfg["ai"]["monthly_cap_inr"], "concept_tags": ccfg["tags"]["concept_tags"]}
