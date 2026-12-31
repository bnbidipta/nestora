"""The Supabase → AWS copy: render URLs rewritten, owners by email, and a re-run never overwrites a house edited on AWS."""
import json

import pytest

pytest.importorskip("moto")
from backend.tests.test_dynamo_repo import aws  # noqa: F401,E402 - the fake AWS fixture
from backend.app.models.twin import HouseTwin  # noqa: E402
from backend.app.services import aws_store  # noqa: E402
from backend.app.services.repository import HouseTwinRepository as R  # noqa: E402
from scripts.migrate_supabase_to_aws import owner_email, rewrite  # noqa: E402

OLD = "https://abc.supabase.co/storage/v1/object/public/renders/"


def test_rewrite_urls():
    t = json.dumps({"metadata": {"render": {"photo": OLD + "h1/k.jpg", "guide": OLD + "h1/k_guide.png"}}})
    out = json.loads(rewrite(t, OLD, "https://api.example/renders/"))
    assert out["metadata"]["render"] == {"photo": "https://api.example/renders/h1/k.jpg", "guide": "https://api.example/renders/h1/k_guide.png"}


def test_owner_email():
    users = {"u1": "A@b.C"}
    assert owner_email({"owner_id": "u1"}, users) == "a@b.c"
    assert owner_email({"owner_id": None}, users) is None
    assert owner_email({"owner_id": "gone"}, users) is None


def test_rerun_skips_edited(aws):  # noqa: F811
    body = HouseTwin(house_id="h1", metadata={"v": 1}).model_dump_json().encode()
    assert aws_store.import_house("h1", body, 3, "ready", {}, "a@b.c", None, 1, None, history=[(1, body)])
    t = R.get("h1")
    assert t._rev == 3 and R.get_access("h1")["owner_id"] == "a@b.c"
    assert aws_store.import_house("h1", body, 3, "ready", {}, "a@b.c", None, 1, None)  # unchanged here: re-import is fine
    t.metadata["v"] = 2
    R.save(t)
    assert not aws_store.import_house("h1", body, 4, "ready", {}, "a@b.c", None, 1, None)
    assert R.get("h1").metadata["v"] == 2
