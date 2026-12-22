"""Small shared records people edit in the Creative tab: manual tags and
Creative settings. Firestore on Cloud Run (collections creative_tags and
creative_settings), the local store in dev and tests. Every change is also
written to creative_audit with who made it and when.
"""

from __future__ import annotations

import datetime as dt
import hashlib

from .. import settings

AUDIT = "creative_audit"


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def key_id(key: str) -> str:
    """A safe document / file name for a creative key (names carry / and +)."""
    return hashlib.sha1(key.encode()).hexdigest()[:24]


class LocalDocs:
    PATH = "creative/docs.json"

    def __init__(self, store):
        self.store = store

    def _load(self) -> dict:
        return self.store.get_json(self.PATH) or {"audit": []}

    def all(self, coll: str) -> dict[str, dict]:
        return self._load().get(coll, {})

    def get(self, coll: str, did: str) -> dict | None:
        return self.all(coll).get(did)

    def put(self, coll: str, did: str, rec: dict, user: str, action: str, detail: dict) -> None:
        data = self._load()
        data.setdefault(coll, {})[did] = rec
        data["audit"] = (data["audit"] + [{"at": now(), "user": user, "action": action, **detail}])[-500:]
        self.store.put_json(self.PATH, data)


class FirestoreDocs:
    def __init__(self):
        from google.cloud import firestore

        self.db = firestore.Client(project=settings.config()["gcp"]["project"])

    def all(self, coll: str) -> dict[str, dict]:
        return {d.id: d.to_dict() for d in self.db.collection(coll).stream()}

    def get(self, coll: str, did: str) -> dict | None:
        d = self.db.collection(coll).document(did).get()
        return d.to_dict() if d.exists else None

    def put(self, coll: str, did: str, rec: dict, user: str, action: str, detail: dict) -> None:
        self.db.collection(coll).document(did).set(rec)
        self.db.collection(AUDIT).add({"at": now(), "user": user, "action": action, **detail})


def backend(store):
    return FirestoreDocs() if hasattr(store, "bucket") else LocalDocs(store)
