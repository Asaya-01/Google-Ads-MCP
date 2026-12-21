"""Creative Custom Reports: saved Overview views (account, stage, filters,
grouping, view, sort) that anyone on the allowlist can open from a link.

Stored in Firestore (collection creative_reports) when the dashboard runs on
Cloud Run, else in the local store (dev and the offline preview). Every
create, rename, star, settings change and delete is also written to
creative_audit with who did it and when.
"""

from __future__ import annotations

import datetime as dt
import json
import secrets as _secrets

from .. import settings

COLLECTION = "creative_reports"
AUDIT = "creative_audit"
MAX_SETTINGS_BYTES = 8000
MAX_NAME = 80
MAX_REPORTS = 200


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def clean_settings(raw) -> dict:
    """Keep only plain JSON (no code, small)."""
    if not isinstance(raw, dict):
        raise ValueError("settings must be an object")
    text = json.dumps(raw, separators=(",", ":"))
    if len(text) > MAX_SETTINGS_BYTES:
        raise ValueError("settings are too large")
    return json.loads(text)


def clean_name(raw) -> str:
    name = " ".join(str(raw or "").split())[:MAX_NAME]
    if not name:
        raise ValueError("a report needs a name")
    return name


class LocalReports:
    """The same API on the local store (creative/reports.json)."""

    def __init__(self, store):
        self.store = store

    def _load(self) -> dict:
        return self.store.get_json("creative/reports.json") or {"reports": {}, "audit": []}

    def _save(self, data: dict) -> None:
        data["audit"] = data["audit"][-500:]
        self.store.put_json("creative/reports.json", data)

    def list(self) -> list[dict]:
        return list(self._load()["reports"].values())

    def get(self, rid: str) -> dict | None:
        return self._load()["reports"].get(rid)

    def put(self, rec: dict, user: str, action: str) -> None:
        data = self._load()
        data["reports"][rec["id"]] = rec
        data["audit"].append({"at": _now(), "user": user, "action": action, "report": rec["id"], "name": rec["name"]})
        self._save(data)

    def delete(self, rid: str, user: str) -> None:
        data = self._load()
        rec = data["reports"].pop(rid, None)
        data["audit"].append({"at": _now(), "user": user, "action": "delete", "report": rid, "name": (rec or {}).get("name")})
        self._save(data)


class FirestoreReports:
    def __init__(self):
        from google.cloud import firestore

        self.db = firestore.Client(project=settings.config()["gcp"]["project"])

    def _audit(self, user: str, action: str, rid: str, name: str | None) -> None:
        self.db.collection(AUDIT).add({"at": _now(), "user": user, "action": action, "report": rid, "name": name})

    def list(self) -> list[dict]:
        return [d.to_dict() for d in self.db.collection(COLLECTION).limit(MAX_REPORTS).stream()]

    def get(self, rid: str) -> dict | None:
        d = self.db.collection(COLLECTION).document(rid).get()
        return d.to_dict() if d.exists else None

    def put(self, rec: dict, user: str, action: str) -> None:
        self.db.collection(COLLECTION).document(rec["id"]).set(rec)
        self._audit(user, action, rec["id"], rec["name"])

    def delete(self, rid: str, user: str) -> None:
        rec = self.get(rid)
        self.db.collection(COLLECTION).document(rid).delete()
        self._audit(user, "delete", rid, (rec or {}).get("name"))


def backend(store):
    return FirestoreReports() if hasattr(store, "bucket") else LocalReports(store)


def view_of(rec: dict, user: str) -> dict:
    return {"id": rec["id"], "name": rec["name"], "owner": rec.get("owner"), "settings": rec.get("settings") or {},
            "starred": user in (rec.get("starred_by") or []), "updated_at": rec.get("updated_at")}


def listing(db, user: str) -> list[dict]:
    out = [view_of(r, user) for r in db.list()]
    return sorted(out, key=lambda r: (not r["starred"], r["name"].lower()))


def create(db, user: str, name, settings_raw) -> dict:
    if len(db.list()) >= MAX_REPORTS:
        raise ValueError(f"there are already {MAX_REPORTS} reports; delete some first")
    rec = {"id": _secrets.token_urlsafe(8), "name": clean_name(name), "owner": user,
           "settings": clean_settings(settings_raw), "starred_by": [], "created_at": _now(), "updated_at": _now()}
    db.put(rec, user, "create")
    return view_of(rec, user)


def update(db, user: str, rid: str, body: dict) -> dict:
    rec = db.get(rid)
    if rec is None:
        raise KeyError(rid)
    actions = []
    if "name" in body:
        rec["name"] = clean_name(body["name"])
        actions.append("rename")
    if "settings" in body:
        rec["settings"] = clean_settings(body["settings"])
        actions.append("settings")
    if "star" in body:
        stars = set(rec.get("starred_by") or [])
        (stars.add if body["star"] else stars.discard)(user)
        rec["starred_by"] = sorted(stars)
        actions.append("star" if body["star"] else "unstar")
    if not actions:
        raise ValueError("nothing to change")
    rec["updated_at"] = _now()
    db.put(rec, user, "+".join(actions))
    return view_of(rec, user)
