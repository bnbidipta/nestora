"""The AWS house store (DynamoDB state + S3 bodies), against moto's fake AWS. Skipped where moto isn't installed."""
import time

import pytest

moto = pytest.importorskip("moto")
import boto3  # noqa: E402

from backend.app.models.twin import HouseTwin  # noqa: E402
from backend.app.services import repository as repo  # noqa: E402
from backend.app.services.repository import HouseTwinRepository as R, RevisionConflict  # noqa: E402

T, B = "t-houses", "t-bodies"


@pytest.fixture()
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("NESTORA_TABLE", T)
    monkeypatch.setenv("NESTORA_BODIES", B)
    with moto.mock_aws():
        db = boto3.client("dynamodb")
        for name in (T, T + "-leads", T + "-hits"):
            db.create_table(TableName=name, AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
                            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}], BillingMode="PAY_PER_REQUEST")
        boto3.client("s3").create_bucket(Bucket=B, CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        yield


def _bodies(hid):
    s3 = boto3.client("s3")
    return [o["Key"] for o in s3.list_objects_v2(Bucket=B, Prefix=f"twins/{hid}/").get("Contents", [])]


def _item(hid):
    return boto3.client("dynamodb").get_item(TableName=T, Key={"id": {"S": hid}}, ConsistentRead=True).get("Item")


def test_roundtrip(aws):
    R.create(HouseTwin(house_id="h1", metadata={"a": 1}), edit_token="tok")
    t = R.get("h1")
    assert t.metadata == {"a": 1} and t._rev == 0
    assert R.get_access("h1")["edit_token_hash"] == repo.hash_token("tok") and R.get_access("h1")["owner_id"] is None
    assert R.get("nope") is None


def test_race(aws):
    R.create(HouseTwin(house_id="h1"))
    R.save(R.get("h1"))
    a, b = R.get("h1"), R.get("h1")
    a.metadata["x"] = 1
    b.metadata["x"] = 2
    assert R.save(a)._rev == 2
    n = len(_bodies("h1"))
    with pytest.raises(RevisionConflict) as e:
        R.save(b)
    assert e.value.current == 2 and len(_bodies("h1")) == n  # the losing body is not kept
    assert R.get("h1").metadata["x"] == 1


def test_retry_same(aws):
    R.create(HouseTwin(house_id="h1"))
    t = R.get("h1")
    t.metadata["x"] = 1
    again = t.model_copy(deep=True)
    again._rev = t._rev
    R.save(t)
    n = len(_bodies("h1"))
    assert R.save(again)._rev == 1 and len(_bodies("h1")) == n


def test_history(aws):
    R.create(HouseTwin(house_id="h1"))
    for i in range(2):
        t = R.get("h1")
        t.metadata["i"] = i
        R.save(t)
    assert len(_bodies("h1")) == 3  # created + 2 saves: older bodies are the versions


def test_claim_clears_expiry(aws):
    R.create(HouseTwin(house_id="h1"), edit_token="tok")
    R.save(R.get("h1"))
    assert abs(int(_item("h1")["expires_at"]["N"]) - (time.time() + 7 * 86400)) < 60
    s3 = boto3.client("s3")
    assert all(s3.get_object_tagging(Bucket=B, Key=k)["TagSet"] == [{"Key": "anon", "Value": "1"}] for k in _bodies("h1"))
    R.claim("h1", "a@b.c")
    it = _item("h1")
    assert it["owner"]["S"] == "a@b.c" and "expires_at" not in it and "edit_token_hash" not in it
    assert all(s3.get_object_tagging(Bucket=B, Key=k)["TagSet"] == [] for k in _bodies("h1"))
    R.claim("h1", "other@b.c")  # already owned: unchanged
    assert R.get_access("h1")["owner_id"] == "a@b.c"
    t = R.get("h1")
    R.save(t)  # an owner's save stays untagged and never expires
    assert "expires_at" not in _item("h1") and all(s3.get_object_tagging(Bucket=B, Key=k)["TagSet"] == [] for k in _bodies("h1"))


def test_delete_prefix(aws):
    R.create(HouseTwin(house_id="h1"))
    R.save(R.get("h1"))
    assert R.delete("h1") and R.get("h1") is None and _bodies("h1") == []
    assert not R.delete("h1")


def test_queued(aws):
    R.create(HouseTwin(house_id="h1", metadata={"render": {"status": "queued"}}))
    R.create(HouseTwin(house_id="h2", metadata={"render": {"status": "done"}, "sim": {"status": "queued"}}))
    assert R.queued("render") == ["h1"] and R.queued("sim") == ["h2"]


def test_leads(aws):
    R.add_waitlist("contact", email="a@b.c", message="hi")
    rows = boto3.client("dynamodb").scan(TableName=T + "-leads")["Items"]
    assert len(rows) == 1 and rows[0]["kind"]["S"] == "contact" and "city" not in rows[0]


def test_guard_partial_config():
    from backend.app.main import config_error
    assert config_error({}) is None  # dev
    assert config_error({"RENDER": "1"})
    assert config_error({"RENDER": "1", "SUPABASE_URL": "u", "SUPABASE_SERVICE_ROLE_KEY": "k"}) is None
    assert config_error({"AWS_LAMBDA_FUNCTION_NAME": "f", "NESTORA_TABLE": "t", "NESTORA_BODIES": "b"}) is None
    assert config_error({"AWS_LAMBDA_FUNCTION_NAME": "f", "NESTORA_TABLE": "t"})  # partial AWS fails even with Supabase set
    assert config_error({"AWS_LAMBDA_FUNCTION_NAME": "f", "NESTORA_TABLE": "t", "SUPABASE_URL": "u", "SUPABASE_SERVICE_ROLE_KEY": "k"})


def _req(ip, ctx=None):
    from starlette.requests import Request
    h = [(b"x-forwarded-for", ip.encode())] + ([(b"x-amzn-request-context", ctx.encode())] if ctx else [])
    return Request({"type": "http", "headers": h, "client": ("127.0.0.1", 1)})


def test_rate_limit(aws, monkeypatch):
    from fastapi import HTTPException
    from backend.app.services import access
    monkeypatch.delenv("NESTORA_RATE_LIMIT", raising=False)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "nestora-api")
    access._HITS.clear()
    now = [1000.0 * 60]
    monkeypatch.setattr(time, "time", lambda: now[0])
    dep = access.rate_limit("t", 2)
    ctx = '{"http": {"sourceIp": "1.2.3.4"}}'
    dep(_req("9.9.9.1", ctx))
    access._HITS.clear()  # another Lambda copy: the shared count still holds
    dep(_req("9.9.9.2", ctx))  # a forged X-Forwarded-For doesn't make a new client
    with pytest.raises(HTTPException) as e:
        dep(_req("9.9.9.3", ctx))
    assert e.value.status_code == 429
    now[0] += 60
    dep(_req("9.9.9.4", ctx))  # a new minute


def test_rate_limit_falls_back(aws, monkeypatch):
    from backend.app.services import access, aws_store
    monkeypatch.delenv("NESTORA_RATE_LIMIT", raising=False)
    access._HITS.clear()

    def boom(*a, **k):
        raise RuntimeError("throttled")
    monkeypatch.setattr(aws_store, "_db", boom)
    access.rate_limit("t", 2)(_req("5.5.5.5"))  # counted in memory, no 500


def test_upload(aws, monkeypatch):
    from backend.app.services import photo
    boto3.client("s3").create_bucket(Bucket="t-renders", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    monkeypatch.setenv("RENDERS_BUCKET", "t-renders")
    monkeypatch.setenv("RENDERS_URL", "https://d1.cloudfront.net/")
    assert photo.upload("h1/k.jpg", b"jpg", "image/jpeg") == "https://d1.cloudfront.net/h1/k.jpg"
    o = boto3.client("s3").get_object(Bucket="t-renders", Key="h1/k.jpg")
    assert o["Body"].read() == b"jpg" and o["ContentType"] == "image/jpeg"


def test_render_link(aws, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    boto3.client("s3").create_bucket(Bucket="t-renders", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    boto3.client("s3").put_object(Bucket="t-renders", Key="h1/k.jpg", Body=b"jpg")
    monkeypatch.setenv("RENDERS_BUCKET", "t-renders")
    c = TestClient(app)
    r = c.get("/renders/h1/k.jpg", follow_redirects=False)
    assert r.status_code == 302 and "t-renders" in r.headers["location"] and "Signature" in r.headers["location"]
    assert c.get("/renders/../x", follow_redirects=False).status_code == 404
    assert c.get("/renders/h1/a%2Fb.jpg", follow_redirects=False).status_code == 404
