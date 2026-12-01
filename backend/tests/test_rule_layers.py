import random

from fastapi.testclient import TestClient

from backend.app.api import design
from backend.app.main import app
from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import derive, generator, pack, solver


def test_layers_and_overrides():
    r = pack.rules(9, 12, 9, "mumbai")
    assert r["min_column_mm"] == 300 and pack.services()["water_lpcd"] == 150  # national base + city layer
    o = pack.rules(9, 12, 9, "mumbai", {"setback_side_m": {"value": 0.0, "reason": "row house", "by": "u1"},
                                        "stair_min_width_m": {"value": 0.6, "reason": "x", "by": "u1"}})
    assert o["setback_side_m"] == 0.0 and o["overridden"]["setback_side_m"]["by"] == "u1"
    assert o["stair_min_width_m"] == r["stair_min_width_m"]  # safety-locked: ignored
    for bad in (float("nan"), float("inf"), -1, 1e9, True):
        assert pack.rules(9, 12, 9, "mumbai", {"setback_side_m": {"value": bad}})["setback_side_m"] == r["setback_side_m"]
    assert pack.rules(9, 12, 9, "mumbai", {"soil_bearing_kn_m2": {"value": 900}})["soil_bearing_kn_m2"] == r["soil_bearing_kn_m2"]


def test_only_verified_pros_override(monkeypatch):
    c = TestClient(app)
    h = c.post("/api/v1/house", json={}).json()
    hid, hdr = h["house_id"], {"X-Edit-Token": h.get("edit_token", "")}
    body = {"rule": "setback_side_m", "value": 0, "reason": "Row house plot with shared side walls"}
    assert c.post(f"/api/v1/house/{hid}/overrides", json=body, headers=hdr).status_code == 403
    # a brief saved from the browser can't smuggle overrides in
    c.post(f"/api/v1/house/{hid}/brief", json={"overrides": {"setback_side_m": {"value": 0}}}, headers=hdr)
    assert c.get(f"/api/v1/house/{hid}", headers=hdr).json()["data"]["metadata"]["brief"]["overrides"] == {}


def test_septic_boards_and_lightning():
    b = Brief(plot_width_ft=40, plot_depth_ft=60, road_width_m=9, floors_wanted=2, sewer_available=False)
    st = generator.strategies(b, pack.rules(40 * pack.FT, 60 * pack.FT, 9, "mumbai"))[0]
    t = HouseTwin(house_id="t")
    derive.apply(t, b, solver.solve(b, st, random.Random(0)))
    m = t.mep_routes
    assert m["septic"] and m["septic"]["length_m"] >= 1.5
    assert {x["floor"] for x in m["boards"]} == {f.floor_no for f in t.floors}
    assert m["lightning"]["required"] is False  # a two-storey house among others on flat ground
