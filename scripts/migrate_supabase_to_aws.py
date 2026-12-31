"""Copies Nestora's data from Supabase to the AWS store. Supabase is only read; nothing there changes.

Houses (with revision, owner, edit token, expiry), their saved versions, leads, and render files. Owners become their
verified sign-in email, so people get their houses back when they sign in on AWS with the same email. Render URLs inside
each house are rewritten to the AWS renders address. Safe to re-run: a house edited on AWS since the last copy is kept.

Run from the repo root (reads SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY from backend/.env; AWS through the profile):
  AWS_PROFILE=nestora python scripts/migrate_supabase_to_aws.py --dry-run
  AWS_PROFILE=nestora python scripts/migrate_supabase_to_aws.py
Prints counts only (no emails, tokens or house contents).
"""
import argparse
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULTS = {"NESTORA_TABLE": "nestora-houses", "NESTORA_BODIES": "nestora-bodies-321321189253",
            "RENDERS_BUCKET": "nestora-renders-321321189253",
            "RENDERS_URL": "https://gkhjbbhswheqkay7h4sxlqiv3m0rejze.lambda-url.ap-south-1.on.aws/renders"}


def rewrite(twin_json: str, old: str, new: str) -> str:
    """Points render URLs at the new home (JSON escapes nothing in these URLs, so a plain replace is exact)."""
    return twin_json.replace(old, new.rstrip("/") + "/")


def owner_email(row: Dict[str, Any], users: Dict[str, str]) -> Optional[str]:
    e = users.get(row.get("owner_id") or "")
    return e.strip().lower() if e else None


def _epoch(ts: Optional[str]) -> Optional[int]:
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()) if ts else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    import httpx
    with open(os.path.join("backend", ".env"), encoding="utf-8") as f:
        env = dict(line.strip().split("=", 1) for line in f if "=" in line and not line.startswith("#"))
    url, key = env["SUPABASE_URL"].strip().strip('"').rstrip("/"), env["SUPABASE_SERVICE_ROLE_KEY"].strip().strip('"')
    for k, v in DEFAULTS.items():
        os.environ.setdefault(k, v)
    from backend.app.services import aws_store
    h = {"apikey": key, "Authorization": f"Bearer {key}"}
    db = httpx.Client(base_url=f"{url}/rest/v1", headers=h, timeout=60)

    def rows(table: str, select: str):
        out, start = [], 0
        while True:
            r = db.get(f"/{table}", params={"select": select, "order": "id"}, headers={"Range": f"{start}-{start + 99}"})
            r.raise_for_status()
            page = r.json()
            out += page
            if len(page) < 100:
                return out
            start += 100

    users: Dict[str, str] = {}
    page = 1
    while True:
        r = httpx.get(f"{url}/auth/v1/admin/users", params={"page": page, "per_page": 1000}, headers=h, timeout=60)
        r.raise_for_status()
        us = r.json().get("users", [])
        users.update({u["id"]: u["email"] for u in us if u.get("email") and u.get("email_confirmed_at")})
        if len(us) < 1000:
            break
        page += 1
    houses = rows("houses", "id,owner_id,edit_token_hash,status,twin,revision,created_at,expires_at")
    versions = rows("house_versions", "id,house_id,version,twin")
    leads = rows("waitlist", "*")
    print(f"supabase: {len(houses)} houses ({sum(1 for x in houses if x.get('owner_id'))} owned), {len(versions)} versions, "
          f"{len(leads)} leads, {len(users)} verified users")

    st = httpx.Client(base_url=f"{url}/storage/v1", headers=h, timeout=120)
    files = []
    for folder in [x["id"] for x in houses]:
        r = st.post("/object/list/renders", json={"prefix": folder, "limit": 1000})
        if r.status_code == 200:
            files += [f"{folder}/{o['name']}" for o in r.json() if o.get("id")]
    print(f"render files: {len(files)}")
    if a.dry_run:
        return

    import boto3
    s3 = boto3.client("s3")
    for p in files:
        s3.put_object(Bucket=os.environ["RENDERS_BUCKET"], Key=p, Body=st.get(f"/object/renders/{p}").raise_for_status().content,
                      ContentType="image/jpeg" if p.endswith(".jpg") else "image/png")
    old = f"{url}/storage/v1/object/public/renders/"
    hist: Dict[str, list] = {}
    for v in versions:
        hist.setdefault(v["house_id"], []).append((int(v["version"]), rewrite(json.dumps(v["twin"]), old, os.environ["RENDERS_URL"]).encode()))
    wrote = kept = 0
    for x in houses:
        body = rewrite(json.dumps(x["twin"]), old, os.environ["RENDERS_URL"])
        owner = owner_email(x, users)
        ok = aws_store.import_house(x["id"], body.encode(), int(x.get("revision") or 0), x.get("status") or "draft",
                                    json.loads(body).get("metadata", {}), owner, None if owner else x.get("edit_token_hash"),
                                    _epoch(x.get("created_at")) or 0, None if owner else _epoch(x.get("expires_at")),
                                    history=hist.get(x["id"], []))
        wrote, kept = wrote + ok, kept + (not ok)
    for lead in leads:
        row = {k: lead.get(k) for k in ("kind", "email", "city", "house_id", "topic", "message")}
        row["user_id"] = users.get(lead.get("user_id") or "")
        aws_store.add_lead({**row, "id": f"supabase-{lead['id']}"})  # same id on a re-run: no duplicates
    print(f"aws: {wrote} houses written, {kept} kept (edited on AWS), {len(files)} render files, {len(leads)} leads")


if __name__ == "__main__":
    main()
