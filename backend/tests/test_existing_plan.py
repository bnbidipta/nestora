from fastapi.testclient import TestClient

from backend.app.main import app


def test_existing_plan_saved():
    c = TestClient(app)
    r = c.post("/api/v1/house", json={})
    hid = r.json().get("house_id") or r.json()["data"]["house_id"]
    hdr = {"X-Edit-Token": r.json().get("edit_token", "")}
    plan = {"source": "plan.pdf", "rooms": [{"name": "Bed 1", "type": "bedroom", "poly_ft": [[0, 0], [10, 0], [10, 12], [0, 12]]}],
            "doors": [{"hinge_ft": [0, 0], "closed_ft": [3, 0], "width_ft": 3}]}
    out = c.post(f"/api/v1/house/{hid}/existing-plan", json=plan, headers=hdr)
    assert out.status_code == 200, out.text
    assert out.json()["carpet_sqft"] == 120
    assert c.post(f"/api/v1/house/{hid}/existing-plan", json={**plan, "rooms": [{**plan["rooms"][0], "type": "x"}]}, headers=hdr).status_code == 422
