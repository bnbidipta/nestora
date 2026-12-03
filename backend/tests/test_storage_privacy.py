"""PR 5a (HANDOFF.md): saves are checked against the revision they were read at (two writers, a retried save, an
interrupted update, an old background result), full house reads are owner-only, and the Supabase path uses one
transactional function with a fallback until the migration is applied."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.models.twin import HouseTwin
from backend.app.services import orchestrator, repository
from backend.app.services.repository import HouseTwinRepository as R, RevisionConflict

client = TestClient(app)


def _house(hid):
    R.delete(hid)
    return R.save(HouseTwin(house_id=hid, metadata={"n": 0}))


def test_two_writers_the_second_is_refused():
    _house("rev_two")
    a, b = R.get("rev_two"), R.get("rev_two")
    a.metadata["n"] = 1
    R.save(a)
    b.metadata["n"] = 2
    with pytest.raises(RevisionConflict):
        R.save(b)
    assert R.get("rev_two").metadata["n"] == 1  # the first write stands, nothing was half-saved


def test_a_retried_save_is_idempotent():
    _house("rev_retry")
    a = R.get("rev_retry")
    a.metadata["n"] = 5
    R.save(a)
    again = HouseTwin.model_validate_json(a.model_dump_json())
    again._rev = a._rev - 1  # the client never saw the answer and sends the same save again
    assert R.save(again).metadata["n"] == 5 and R.get("rev_retry")._rev == a._rev


def test_an_interrupted_update_changes_nothing():
    _house("rev_crash")
    before = R.get("rev_crash")

    def boom(t):
        t.metadata["n"] = 99
        raise RuntimeError("worker died")
    with pytest.raises(RuntimeError):
        R.update("rev_crash", boom)
    after = R.get("rev_crash")
    assert after.metadata["n"] == 0 and after._rev == before._rev


def test_update_retries_on_a_conflict_and_old_results_give_up():
    _house("rev_bg")
    calls = []

    def fn(t):
        calls.append(1)
        if len(calls) == 1:  # someone else saves in between this job's read and its write
            other = R.get("rev_bg")
            other.metadata["other"] = True
            R.save(other)
        t.metadata["job"] = True
    out = R.update("rev_bg", fn)
    assert len(calls) == 2 and out.metadata["job"] and out.metadata["other"]  # re-read, nothing lost
    assert R.update("rev_bg", lambda t: False) is None  # a result for an older design never writes


def test_an_old_structure_run_never_overwrites_a_newer_design(monkeypatch):
    from backend.app.services.engines import structure
    _house("rev_struct")
    t = R.get("rev_struct")
    t.metadata.update(structure_check={"status": "running", "run": "new"}, brief={"plot_width_ft": 30})
    R.save(t)
    monkeypatch.setattr(structure, "design", lambda *a, **k: {"status": "done", "old": True})
    from backend.tests.test_parking_entry import _brief
    orchestrator._design_structure("rev_struct", _brief(), "old")
    assert R.get("rev_struct").structural_design == {} and R.get("rev_struct").metadata["structure_check"]["run"] == "new"


def test_full_reads_are_owner_only():
    res = client.post("/api/v1/house", json={}).json()
    hid, tok = res["house_id"], res["edit_token"]
    for path in ("", "/checks", "/compare", "/versions", "/export/dxf"):
        assert client.get(f"/api/v1/house/{hid}{path}").status_code == 403, path
    assert client.get(f"/api/v1/house/{hid}", headers={"X-Edit-Token": tok}).status_code == 200
    assert client.get(f"/api/v1/house/{hid}", headers={"X-Edit-Token": "wrong"}).status_code == 403


def test_a_conflict_is_a_409(monkeypatch):
    res = client.post("/api/v1/house", json={}).json()
    hid, auth = res["house_id"], {"X-Edit-Token": res["edit_token"]}

    def refuse(*a, **k):
        raise RevisionConflict(hid, 7)
    monkeypatch.setattr(R, "save", refuse)
    r = client.post(f"/api/v1/house/{hid}/brief", json={"plot_width_ft": 30, "plot_depth_ft": 40}, headers=auth)
    assert r.status_code == 409 and r.json()["detail"]["scope"] == "revision_conflict" and r.json()["detail"]["revision"] == 7


def _fake_supabase(monkeypatch, handler):
    monkeypatch.setattr(repository, "USE_SUPABASE", True)
    monkeypatch.setattr(repository, "_rest", lambda: httpx.Client(base_url="http://sb/rest/v1", transport=httpx.MockTransport(handler)))


def test_supabase_save_is_one_transactional_call(monkeypatch):
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path))
        body = json.loads(req.content)
        if len(seen) == 1 and body["p_expected"] == 3:  # the house is at 3: saved, now 4
            return httpx.Response(200, json=4)
        return httpx.Response(400, json={"message": "revision_conflict", "hint": "4"})  # later: a stale writer
    _fake_supabase(monkeypatch, handler)
    t = HouseTwin(house_id="sb_one")
    t._rev = 3
    assert R.save(t)._rev == 4 and seen == [("POST", "/rest/v1/rpc/save_house")]  # one call, no read-then-patch
    t._rev = 3  # a second writer that read the house at 3
    with pytest.raises(RevisionConflict) as e:
        R.save(t)
    assert e.value.current == 4


def test_supabase_falls_back_until_the_migration_is_applied(monkeypatch):
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path))
        if req.url.path.endswith("/rpc/save_house"):
            return httpx.Response(404, json={"message": "function not found"})
        if req.method == "GET" and req.url.path.endswith("/houses"):
            return httpx.Response(200, json=[{"twin": {"house_id": "sb_old"}}])
        if req.method == "GET":
            return httpx.Response(200, json=[{"version": 2}])
        return httpx.Response(201 if req.method == "POST" else 204, json=[] if req.method == "POST" else None)
    _fake_supabase(monkeypatch, handler)
    R.save(HouseTwin(house_id="sb_old"))
    assert ("PATCH", "/rest/v1/houses") in seen and ("POST", "/rest/v1/house_versions") in seen
