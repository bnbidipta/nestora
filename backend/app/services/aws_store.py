"""House storage on AWS, used by repository.py when NESTORA_TABLE is set.

- DynamoDB table NESTORA_TABLE holds each house's small state item: id, revision, status, owner (verified email),
  edit_token_hash, expires_at (TTL, unclaimed houses only), render_status / sim_status (the batch queues), twin_key
  and twin_sha (the current body).
- The twin itself is zlib JSON in the private bucket NESTORA_BODIES, a new object per save (twins/<id>/<uuid>.json.z):
  older objects are the version history. Bodies of unclaimed houses are tagged anon=1; a lifecycle rule expires them.
- Leads (waitlist, contact) go in NESTORA_TABLE + "-leads".
A save is a conditional update on the revision; the body is written first and removed again if the update loses.
"""
import hashlib
import os
import time
import uuid
import zlib
from typing import Any, Dict, List, Optional, Tuple

ANON_DAYS = 7
_ANON = "anon=1"


def enabled() -> bool:
    return bool(os.environ.get("NESTORA_TABLE"))


def _db():
    import boto3  # Lambda image and dev only; Render runs without it
    return boto3.client("dynamodb")


def _s3():
    import boto3
    return boto3.client("s3")


def _t() -> str:
    return os.environ["NESTORA_TABLE"]


def _b() -> str:
    return os.environ["NESTORA_BODIES"]


def _status(metadata: Dict[str, Any], kind: str) -> Optional[str]:
    v = (metadata.get(kind) or {}).get("status")
    return str(v) if v else None


def _put_body(hid: str, body: bytes, anon: bool) -> str:
    key = f"twins/{hid}/{uuid.uuid4().hex}.json.z"
    extra = {"Tagging": _ANON} if anon else {}
    _s3().put_object(Bucket=_b(), Key=key, Body=zlib.compress(body, 6), ContentType="application/zlib", **extra)
    return key


def _item(hid: str, fields: Optional[str] = None) -> Optional[Dict[str, Any]]:
    kw = {"ProjectionExpression": fields} if fields else {}
    return _db().get_item(TableName=_t(), Key={"id": {"S": hid}}, ConsistentRead=True, **kw).get("Item")


def _keys(hid: str) -> List[str]:
    out, kw = [], {"Bucket": _b(), "Prefix": f"twins/{hid}/"}
    while True:
        r = _s3().list_objects_v2(**kw)
        out += [o["Key"] for o in r.get("Contents", [])]
        if not r.get("IsTruncated"):
            return out
        kw["ContinuationToken"] = r["NextContinuationToken"]


def get(hid: str) -> Optional[Tuple[bytes, int]]:
    """(twin JSON, revision), or None when missing (or its body already expired)."""
    it = _item(hid, "twin_key, revision")
    if not it:
        return None
    try:
        raw = _s3().get_object(Bucket=_b(), Key=it["twin_key"]["S"])["Body"].read()
    except Exception as e:  # noqa: BLE001 - an expired anonymous body reads as a missing house
        if getattr(e, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise
    return zlib.decompress(raw), int(it["revision"]["N"])


def save(hid: str, body: bytes, status: str, metadata: Dict[str, Any], expected: Optional[int],
         edit_token_hash: Optional[str] = None, create: bool = False) -> int:
    """Stores a new body and moves the house to it if it is still at `expected` (None: whatever it is now).
    Returns the new revision. Raises Conflict(current) when another save got there first."""
    sha = hashlib.sha256(body).hexdigest()
    head = None if create else _db().get_item(TableName=_t(), Key={"id": {"S": hid}}, ConsistentRead=True,
                                               ProjectionExpression="revision, #o", ExpressionAttributeNames={"#o": "owner"}).get("Item")
    new = create or head is None
    anon = new or "owner" not in head
    key = _put_body(hid, body, anon)
    now = int(time.time())
    vals: Dict[str, Any] = {":k": {"S": key}, ":h": {"S": sha}, ":s": {"S": status}, ":now": {"N": str(now)}}
    sets = ["twin_key = :k", "twin_sha = :h", "#st = :s", "updated_at = :now"]
    names = {"#st": "status"}
    removes = []
    for kind in ("render", "sim"):
        v = _status(metadata, kind)
        if v:
            vals[f":{kind}"] = {"S": v}
            sets.append(f"{kind}_status = :{kind}")
        else:
            removes.append(f"{kind}_status")
    if new:
        rev = 0 if create else 1
        vals.update({":rev": {"N": str(rev)}, ":exp": {"N": str(now + ANON_DAYS * 86400)}})
        sets += ["revision = :rev", "created_at = :now", "expires_at = :exp"]
        if edit_token_hash:
            vals[":eth"] = {"S": edit_token_hash}
            sets.append("edit_token_hash = :eth")
        cond = "attribute_not_exists(id)"
    else:
        exp = int(head["revision"]["N"]) if expected is None else expected
        rev = exp + 1
        vals.update({":exp": {"N": str(exp)}, ":one": {"N": "1"}})
        sets.append("revision = revision + :one")
        cond = "revision = :exp"
    expr = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
    try:
        _db().update_item(TableName=_t(), Key={"id": {"S": hid}}, UpdateExpression=expr, ConditionExpression=cond,
                          ExpressionAttributeValues=vals, ExpressionAttributeNames=names)
        return rev
    except Exception as e:  # noqa: BLE001
        if getattr(e, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        _s3().delete_object(Bucket=_b(), Key=key)  # the losing body is never kept
        now_it = _item(hid, "revision, twin_sha")
        current = int(now_it["revision"]["N"]) if now_it else None
        if now_it and now_it.get("twin_sha", {}).get("S") == sha:
            return current  # the same save, retried after it already landed
        raise Conflict(current)


class Conflict(Exception):
    def __init__(self, current: Optional[int]):
        self.current = current
        super().__init__(f"revision is now {current}")


def get_access(hid: str) -> Optional[Dict[str, Any]]:
    it = _db().get_item(TableName=_t(), Key={"id": {"S": hid}}, ConsistentRead=True,
                        ProjectionExpression="#o, edit_token_hash", ExpressionAttributeNames={"#o": "owner"}).get("Item")
    if it is None:
        return None
    return {"owner_id": it.get("owner", {}).get("S"), "edit_token_hash": it.get("edit_token_hash", {}).get("S")}


def claim(hid: str, owner: str) -> None:
    """An unclaimed house becomes `owner`'s and stops expiring (its bodies too); an owned house is left alone."""
    try:
        _db().update_item(TableName=_t(), Key={"id": {"S": hid}}, UpdateExpression="SET #o = :o REMOVE edit_token_hash, expires_at",
                          ConditionExpression="attribute_exists(id) AND attribute_not_exists(#o)",
                          ExpressionAttributeNames={"#o": "owner"}, ExpressionAttributeValues={":o": {"S": owner}})
    except Exception as e:  # noqa: BLE001
        if getattr(e, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return
        raise
    for k in _keys(hid):
        _s3().delete_object_tagging(Bucket=_b(), Key=k)


def delete(hid: str) -> bool:
    r = _db().delete_item(TableName=_t(), Key={"id": {"S": hid}}, ReturnValues="ALL_OLD")
    keys = _keys(hid)
    for i in range(0, len(keys), 1000):
        _s3().delete_objects(Bucket=_b(), Delete={"Objects": [{"Key": k} for k in keys[i:i + 1000]], "Quiet": True})
    return bool(r.get("Attributes"))


def queued(kind: str) -> List[str]:
    """Ids of houses whose metadata[kind].status is "queued" (render: the photo batch, sim: EnergyPlus)."""
    # ponytail: a scan of small items; add a sparse GSI on <kind>_status past ~10k houses
    out, kw = [], {"TableName": _t(), "FilterExpression": f"{kind}_status = :q", "ProjectionExpression": "id",
                   "ExpressionAttributeValues": {":q": {"S": "queued"}}}
    while True:
        r = _db().scan(**kw)
        out += [i["id"]["S"] for i in r.get("Items", [])]
        if "LastEvaluatedKey" not in r:
            return sorted(out)
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def add_lead(row: Dict[str, Any]) -> None:
    item = {k: {"S": str(v)} for k, v in row.items() if v is not None}
    item.update({"id": {"S": str(row.get("id") or uuid.uuid4().hex)}, "created_at": {"N": str(int(time.time()))}})
    _db().put_item(TableName=_t() + "-leads", Item=item)


def hit(key: str, ttl: int = 120) -> Optional[int]:
    """Adds one to a shared counter (rate limiting across Lambda copies); None if the table can't be reached."""
    try:
        r = _db().update_item(TableName=_t() + "-hits", Key={"id": {"S": key}}, UpdateExpression="ADD n :one SET expires_at = :e",
                              ExpressionAttributeValues={":one": {"N": "1"}, ":e": {"N": str(int(time.time()) + ttl)}},
                              ReturnValues="UPDATED_NEW")
        return int(r["Attributes"]["n"]["N"])
    except Exception:  # noqa: BLE001 - the caller falls back to its own count; a limiter must never fail a request
        return None


def import_house(hid: str, body: bytes, revision: int, status: str, metadata: Dict[str, Any], owner: Optional[str],
                 edit_token_hash: Optional[str], created_at: int, expires_at: Optional[int],
                 history: List[Tuple[int, bytes]] = ()) -> bool:
    """Copies one house from Supabase (scripts/migrate_supabase_to_aws.py). Writes only if the house is absent here
    or still exactly as last imported, so a re-run never overwrites a house edited on AWS. True if written."""
    anon = not owner
    key = f"twins/{hid}/import-r{revision}.json.z"
    _s3().put_object(Bucket=_b(), Key=key, Body=zlib.compress(body, 6), ContentType="application/zlib",
                     **({"Tagging": _ANON} if anon else {}))
    item: Dict[str, Any] = {"id": {"S": hid}, "twin_key": {"S": key}, "twin_sha": {"S": hashlib.sha256(body).hexdigest()},
                            "revision": {"N": str(revision)}, "import_rev": {"N": str(revision)}, "status": {"S": status},
                            "created_at": {"N": str(created_at)}, "updated_at": {"N": str(int(time.time()))}}
    if owner:
        item["owner"] = {"S": owner}
    else:
        if edit_token_hash:
            item["edit_token_hash"] = {"S": edit_token_hash}
        if expires_at:
            item["expires_at"] = {"N": str(expires_at)}
    for kind in ("render", "sim"):
        v = _status(metadata, kind)
        if v:
            item[f"{kind}_status"] = {"S": v}
    try:
        _db().put_item(TableName=_t(), Item=item, ConditionExpression="attribute_not_exists(id) OR revision = import_rev")
    except Exception as e:  # noqa: BLE001
        if getattr(e, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False  # edited here since the last import: leave it
        raise
    for v, b in history:
        _s3().put_object(Bucket=_b(), Key=f"twins/{hid}/v{v:05d}.json.z", Body=zlib.compress(b, 6), ContentType="application/zlib",
                         **({"Tagging": _ANON} if anon else {}))
    return True
