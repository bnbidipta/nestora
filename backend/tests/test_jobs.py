"""On Lambda (WORKER_FUNCTION set) the after-response work goes out as async invokes carrying only ids, and the worker
finishes it from the saved house alone."""
import json

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.services import jobs
from backend.tests.test_api import BRIEF, _choose, _new

client = TestClient(app)


def test_jobs_carry_ids_and_the_worker_finishes_them(monkeypatch):
    sent = []
    monkeypatch.setenv("WORKER_FUNCTION", "nestora-worker")
    monkeypatch.setattr(jobs, "send", lambda job, **ids: sent.append(json.loads(json.dumps({"job": job, **ids}))))

    def drain(job):
        ev = [e for e in sent if e["job"] == job]
        assert len(ev) == 1 and set(ev[0]) <= {"job", "house_id", "seed", "run"}, sent
        sent.remove(ev[0])
        jobs.run(ev[0])

    hid, auth = _new()
    assert client.post(f"/api/v1/house/{hid}/brief", json=BRIEF, headers=auth).status_code == 200
    r = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()
    if r.get("pending"):  # quick designs first; the solver's join from the worker
        drain("solve")
    r = client.get(f"/api/v1/house/{hid}/options", headers=auth).json()
    assert r.get("pending", 0) == 0 and len(r["options"]) >= 2

    _choose(hid, auth, r["options"][0]["id"])
    md = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]["metadata"]
    assert md["structure_check"]["status"] == "running"
    drain("structure")
    md = client.get(f"/api/v1/house/{hid}", headers=auth).json()["data"]["metadata"]
    assert md["structure_check"]["status"] != "running"

    assert client.post(f"/api/v1/house/{hid}/compare", headers=auth).json()["status"] == "running"
    drain("compare")
    assert client.get(f"/api/v1/house/{hid}/compare", headers=auth).json()["status"] != "running"
    assert not sent
