"""
House Twin repository: the single place that persists House Twins.

Two backends, chosen by environment:
- AWS (services/aws_store.py: DynamoDB state + S3 bodies) when NESTORA_TABLE is set: production.
- JSON files under STORAGE_DIR otherwise: tests, the benchmark and offline dev. In file mode there is no ownership,
  so every house is editable (dev only).
"""
import hashlib
import json
import os
import re
from threading import Lock
from typing import Any, Dict, List, Optional


from backend.app.models.twin import HouseTwin
from backend.app.services import aws_store

# NESTORA_STORAGE_DIR lets tests and the benchmark write somewhere other than real-user storage.
STORAGE_DIR = os.environ.get(
    "NESTORA_STORAGE_DIR",
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "storage", "houses"),
)
os.makedirs(STORAGE_DIR, exist_ok=True)


_LOCK = Lock()
_CACHE: Dict[str, tuple] = {}  # file mode only: house id -> (revision, json)


class RevisionConflict(Exception):
    """The house changed since this copy was read: the save did not happen."""
    def __init__(self, house_id: str, current: Optional[int] = None):
        self.house_id, self.current = house_id, current
        super().__init__(f"House {house_id} changed since it was read (now revision {current}).")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()



class HouseTwinRepository:
    @staticmethod
    def _sanitize_id(house_id: str) -> str:
        """Rejects anything but [A-Za-z0-9_-] (blocks path traversal and filter injection)."""
        if not re.match(r"^[a-zA-Z0-9_\-]{1,64}$", house_id):
            raise ValueError(f"Invalid house_id format: '{house_id}'")
        return house_id

    # ---- public API -----------------------------------------------------------

    @classmethod
    def create(cls, twin: HouseTwin, edit_token: Optional[str] = None) -> HouseTwin:
        """First save of a new house. The edit token lets an anonymous creator modify it."""
        hid = cls._sanitize_id(twin.house_id)
        if aws_store.enabled():
            aws_store.save(hid, twin.model_dump_json().encode(), twin.status, twin.metadata, None,
                           edit_token_hash=hash_token(edit_token) if edit_token else None, create=True)
            twin._rev = 0
            return twin
        if edit_token:  # same access model as the AWS store: hash in a sidecar file
            with open(os.path.join(STORAGE_DIR, f"{hid}.access"), "w", encoding="utf-8") as f:
                json.dump({"owner_id": None, "edit_token_hash": hash_token(edit_token)}, f)
        return cls._file_save(twin)

    @classmethod
    def save(cls, twin: HouseTwin, expected: Optional[int] = None) -> HouseTwin:
        """Saves the twin if the house is still at the revision this copy was read at (or `expected`); otherwise raises
        RevisionConflict and saves nothing. A copy that was never read (a new house) saves unconditionally."""
        hid = cls._sanitize_id(twin.house_id)
        expected = twin._rev if expected is None else expected
        if aws_store.enabled():
            try:
                twin._rev = aws_store.save(hid, twin.model_dump_json().encode(), twin.status, twin.metadata, expected)
            except aws_store.Conflict as c:
                raise RevisionConflict(hid, c.current)
            return twin
        return cls._file_save(twin, expected)

    @classmethod
    def get(cls, house_id: str) -> Optional[HouseTwin]:
        hid = cls._sanitize_id(house_id)
        if aws_store.enabled():
            got = aws_store.get(hid)
            if got is None:
                return None
            t = HouseTwin.model_validate_json(got[0])
            t._rev = got[1]
            return t
        return cls._file_get(hid)

    @classmethod
    def update(cls, house_id: str, fn, tries: int = 4) -> Optional[HouseTwin]:
        """Read, change and save, retrying on a conflict with a fresh read. fn(twin) changes the twin in place and
        returns False to give up (e.g. the result belongs to an older brief or design). Returns the saved twin or None."""
        for _ in range(tries):
            twin = cls.get(house_id)
            if twin is None or fn(twin) is False:
                return None
            try:
                return cls.save(twin)
            except RevisionConflict:
                continue
        return None

    @classmethod
    def get_access(cls, house_id: str) -> Optional[Dict[str, Any]]:
        """{'owner_id', 'edit_token_hash'} for a house, or None when missing or in file mode without a token."""
        hid = cls._sanitize_id(house_id)
        if aws_store.enabled():
            return aws_store.get_access(hid)
        path = os.path.join(STORAGE_DIR, f"{hid}.access")
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    @classmethod
    def claim(cls, house_id: str, user_id: str) -> None:
        """Attach an anonymous house to a signed-in user and stop it expiring."""
        hid = cls._sanitize_id(house_id)
        if aws_store.enabled():
            aws_store.claim(hid, user_id)

    @classmethod
    def delete(cls, house_id: str) -> bool:
        hid = cls._sanitize_id(house_id)
        if aws_store.enabled():
            return aws_store.delete(hid)
        return cls._file_delete(hid)

    @classmethod
    def add_waitlist(cls, kind: str, email: Optional[str] = None, city: Optional[str] = None,
                     house_id: Optional[str] = None, user_id: Optional[str] = None,
                     topic: Optional[str] = None, message: Optional[str] = None) -> None:
        row = {"kind": kind, "email": email, "city": city, "house_id": house_id, "user_id": user_id, "topic": topic, "message": message}
        if aws_store.enabled():
            return aws_store.add_lead(row)
        # ponytail: file mode drops leads; dev only

    @classmethod
    def queued(cls, kind: str) -> List[str]:
        """Ids of houses waiting for a batch job: kind "render" (photo) or "sim" (EnergyPlus). AWS store only."""
        if kind not in ("render", "sim"):
            raise ValueError(kind)
        return aws_store.queued(kind)


    # ---- file backend ---------------------------------------------------------

    @classmethod
    def _file_rev(cls, hid: str) -> int:
        p = os.path.join(STORAGE_DIR, f"{hid}.rev")
        return int(open(p, encoding="utf-8").read() or 0) if os.path.exists(p) else 0

    @classmethod
    def _file_save(cls, twin: HouseTwin, expected: Optional[int] = None) -> HouseTwin:
        """Same contract as the AWS store: a save from a stale copy is refused (RevisionConflict) unless it is the
        same twin retried."""
        hid = twin.house_id
        path = os.path.join(STORAGE_DIR, f"{hid}.json")
        body = twin.model_dump_json(indent=2)
        with _LOCK:
            cur = cls._file_rev(hid)
            if expected is not None and expected != cur:
                if os.path.exists(path) and open(path, encoding="utf-8").read() == body:
                    twin._rev = cur
                    return twin
                raise RevisionConflict(hid, cur)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(body)
            os.replace(tmp, path)  # atomic: a crash mid-write can't corrupt the house
            with open(os.path.join(STORAGE_DIR, f"{hid}.rev"), "w", encoding="utf-8") as f:
                f.write(str(cur + 1))
            twin._rev = cur + 1
            _CACHE[hid] = (cur + 1, body)
        return twin

    @classmethod
    def _file_get(cls, hid: str) -> Optional[HouseTwin]:
        with _LOCK:  # every read is its own copy, at the revision it was read
            if hid not in _CACHE:
                path = os.path.join(STORAGE_DIR, f"{hid}.json")
                if not os.path.exists(path):
                    return None
                with open(path, "r", encoding="utf-8") as f:
                    _CACHE[hid] = (cls._file_rev(hid), f.read())
            rev, body = _CACHE[hid]
        twin = HouseTwin.model_validate_json(body)
        twin._rev = rev
        return twin

    @classmethod
    def _file_delete(cls, hid: str) -> bool:
        path = os.path.join(STORAGE_DIR, f"{hid}.json")
        with _LOCK:
            _CACHE.pop(hid, None)
            rp = os.path.join(STORAGE_DIR, f"{hid}.rev")
            if os.path.exists(rp):
                os.remove(rp)
            if os.path.exists(path):
                os.remove(path)
                return True
        return False
