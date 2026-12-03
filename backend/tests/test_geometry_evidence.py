"""PR 3 (HANDOFF.md): openings, stairs and rule evidence in the House Twin. Routes go through placed doors, windows are
checked against real walls and what lies beyond them, stairs stay unknown until modelled, rule bands are half-open, an
unsupported city is refused, and a review goes stale when the site or geometry changes."""
import copy

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.models.twin import HouseTwin
from backend.app.services import checks, derive, geometry, orchestrator, pack, requirements
from backend.app.services.repository import HouseTwinRepository
from backend.tests.test_parking_entry import _brief, _reference


def _res(results, rule, element=None):
    return [x for x in results if x.rule == rule and (element is None or element in x.element)]


def _eval(b, c, geo=None):
    geo = geo or geometry.build(b, c)
    return geo, checks.evaluate(geo, c["rules"], b)


# ---- rule bands: below, at and above every cutoff ----------------------------------------------------------------
@pytest.mark.parametrize("road,fsi", [(8.999, 1.0), (9.0, 2.0), (9.001, 2.0), (11.999, 2.0), (12.0, 2.2), (12.001, 2.2)])
def test_fsi_bands_are_half_open(road, fsi):
    r = pack.rules(10, 10, road)
    assert r["fsi_max"] == fsi and r["fsi_band"]["matched"]


def test_same_area_different_road_selects_different_setbacks():
    assert pack.rules(10, 10, 8.9)["setback_front_m"] == 2.0  # 100 m2 on a road under 9 m: relaxed row
    assert pack.rules(10, 10, 9.0)["setback_front_m"] == 3.0  # same plot, 9 m road: standard row
    assert pack.rules(10, 10.01, 8.9)["setback_front_m"] == 3.0  # just over 100 m2
    big = pack.rules(15, 20, 10)  # 300 m2 on a 10 m road has its row; on a 15 m road the draft has none
    assert big["setback_front_m"] == 4.5 and big["setback_band"]["matched"]
    assert not pack.rules(15, 20, 15)["setback_band"]["matched"] and pack.rules(15, 20, 15)["band_assumptions"]


# ---- unsupported city: refused everywhere, never Mumbai by substitution -------------------------------------------
def test_unsupported_city_is_refused():
    with pytest.raises(pack.UnsupportedCity):
        pack.rules(9, 12, 9, "pune")
    api = TestClient(app)
    from backend.tests.test_api import BRIEF, _new
    hid, auth = _new()
    assert api.post(f"/api/v1/house/{hid}/brief", json={**BRIEF, "city": "pune"}, headers=auth).json()["waitlist"] == "city"
    r = api.post(f"/api/v1/house/{hid}/options", headers=auth)  # kept for the waitlist, never designed as Mumbai
    assert r.status_code == 422 and r.json()["detail"]["city"] == "pune"
    r = api.get("/api/v1/plot-check", params={"w": 30, "d": 40, "road": 9, "city": "pune"})
    assert r.status_code == 422 and r.json()["detail"]["scope"] == "unsupported_jurisdiction"
    assert api.get("/api/v1/plot-check", params={"w": 30, "d": 40, "road": 9, "city": "mumbai"}).status_code == 200


# ---- doors: a portal, not a shared edge ---------------------------------------------------------------------------
def test_route_goes_through_doors_not_touching_rectangles():
    b, c = _brief(), _reference()
    geo, res = _eval(b, c)
    assert _res(res, "route.every_space")[0].status == "pass"
    assert _res(res, "route.elder")[0].status == "pass"
    door = next(o for o in geo.openings if set(o.connects) == {"bedroom_3", "passage_1"})
    cut = geo.model_copy(deep=True)
    cut.openings = [o for o in cut.openings if o.id != door.id]  # the rectangles still touch
    assert "bedroom_3" in geometry.unreached(cut)
    _, res2 = _eval(b, c, cut)
    assert _res(res2, "route.every_space")[0].status == "fail"


def test_blocked_clear_opening_fails_the_elder_route():
    b, c = _brief(), _reference()
    geo = geometry.build(b, c)
    narrow = geo.model_copy(deep=True)
    for o in narrow.openings:
        if set(o.connects) == {"bedroom_elder", "passage_0"}:
            o.clear_width_m = 0.7  # furniture or a smaller leaf: rectangles unchanged
    _, res = _eval(b, c, narrow)
    el = _res(res, "route.elder")[0]
    assert el.status == "fail" and "under 0.85 m clear" in el.reason
    b2 = _brief(elder_mobility_issue=True)  # a walker or wheelchair: the accessible-route width applies
    geo2 = geometry.build(b2, c)
    assert _res(_eval(b2, c, geo2)[1], "route.elder")[0].status == "pass"
    for o in geo2.openings:
        if set(o.connects) == {"bedroom_elder", "passage_0"}:
            o.clear_width_m = 0.86
    assert "under 0.9 m clear" in _res(_eval(b2, c, geo2)[1], "route.elder")[0].reason


def test_requirements_route_screen_uses_doors():
    b, c = _brief(), _reference()
    c2 = copy.deepcopy(c)
    for rm in c2["layout"]["rooms"]:  # passage_1 no longer meets bedroom_3: no wall long enough for a door
        if rm["id"] == "bedroom_3":
            rm["x"], rm["w"] = 0.0, 1.6
    chk = requirements.check(b, c2)
    assert "bedroom_3" in chk["route_blocked"] and not chk["meets_brief"]


def test_door_on_short_wall_fails_its_width():
    b, c = _brief(), _reference()
    c2 = copy.deepcopy(c)
    rooms = {rm["id"]: rm for rm in c2["layout"]["rooms"]}
    rooms["bedroom_master"]["w"] = 3.5  # bedroom_2 now meets the passage along 0.74 m only
    rooms["bedroom_2"]["x"], rooms["bedroom_2"]["w"] = 3.5, 2.644
    geo, res = _eval(b, c2)
    w = _res(res, "door.width", "bedroom_2")[0]
    assert w.status == "fail" and w.measured < 750 and w.required == c["rules"]["door_habitable_mm"]
    twin = HouseTwin(house_id="short_door")
    derive.apply(twin, b, c2, engines=False)
    from backend.app.services.judge import JudgeService
    assert "G_DOOR_WIDTH" in {f["rule_id"] for f in JudgeService.validate_house(twin).failures}


# ---- windows against real walls and what lies beyond --------------------------------------------------------------
def test_window_target_without_wall_length_fails():
    b, c = _brief(), _reference()
    c2 = copy.deepcopy(c)
    for rm in c2["layout"]["rooms"]:
        if rm["id"] == "bedroom_elder":  # 2.59 m deep room, 4.24 m wall on the rear; shrink the outside wall to 0.5 m
            rm["d"] = 2.59
    geo = geometry.build(b, c2)
    for w in geo.walls:
        if "bedroom_elder" in w.sides and None in w.sides:
            w.x1 = w.x0 + 0.5 if w.y0 == w.y1 else w.x1
            w.y1 = w.y0 + 0.5 if w.x0 == w.x1 else w.y1
    geo.openings = [o for o in geo.openings if "bedroom_elder" not in o.connects or o.kind != "window"]
    for w in (w for w in geo.walls if "bedroom_elder" in w.sides and None in w.sides):
        pl = geometry._place(w, 5.0, geo.openings, centre=True)
        if pl:
            geo.openings.append(geo.openings[0].model_copy(update={"id": "oX", "kind": "window", "wall": w.id, "offset_m": pl[0],
                                                                   "width_m": pl[1], "height_m": 1.2, "sill_m": 0.9,
                                                                   "connects": ["bedroom_elder", None]}))
    _, res = _eval(b, c2, geo)
    v = _res(res, "vent.area", "bedroom_elder")[0]
    assert v.status == "fail" and v.measured < v.required and "Outside walls total" in v.reason


def test_window_facing_unknown_boundary_stays_unknown():
    b, c = _brief(), _reference()
    geo = geometry.build(b, c)
    o = next(o for o in geo.openings if o.kind == "window" and "bedroom_elder" in o.connects)
    w = next(w for w in geo.walls if w.id == o.wall)
    w.open_m = 0.6  # a legal-size window looking at the boundary closer than the setback (e.g. a survey shows it)
    _, res = _eval(b, c, geo)
    assert _res(res, "vent.exposure", o.id)[0].status == "unknown"
    geo.site.neighbours[w.faces] = "open"
    assert _res(_eval(b, c, geo)[1], "vent.exposure", o.id)[0].status == "pass"
    geo.site.neighbours[w.faces] = "building"
    assert _res(_eval(b, c, geo)[1], "vent.exposure", o.id)[0].status == "fail"
    w.open_m, w.open_to = 2.0, "kitchen"  # own building 2 m away: an inner court narrower than 3 m
    assert _res(_eval(b, c, geo)[1], "vent.exposure", o.id)[0].status == "fail"


def test_placed_window_area_reaches_the_twin_and_the_judge():
    b, c = _brief(), _reference()
    twin = HouseTwin(house_id="geo_judge")
    derive.apply(twin, b, c, engines=False)
    room = next(r for f in twin.floors for r in f.rooms if r.name == "living")
    placed = sum(o.width_m * o.height_m for o in twin.geometry.openings if o.connects[0] == "living" and o.kind == "window")
    assert room.window_area_sqft == pytest.approx(placed / pack.FT ** 2, abs=0.1)
    assert twin.checks and twin.metadata["evaluation"]["rules_version"] == pack.version("mumbai")


# ---- stairs: unknown until modelled; a beam through the opening fails ---------------------------------------------
def test_stair_without_landing_or_structure_is_unknown():
    b, c = _brief(), _reference()
    _, res = _eval(b, c)
    assert _res(res, "stair.landing")[0].status == "pass"
    assert _res(res, "stair.headroom")[0].status == "unknown"
    c2 = copy.deepcopy(c)
    for rm in c2["layout"]["rooms"]:
        if rm["type"] == "stair":
            rm["d"] = 2.0  # shorter than one flight: no landing can be modelled
    _, res2 = _eval(b, c2)
    assert _res(res2, "stair.landing")[0].status == "unknown"


def test_beam_through_stair_opening_fails_headroom():
    b, c = _brief(), _reference()
    s = next(rm for rm in c["layout"]["rooms"] if rm["id"] == "stair_0")
    ft = lambda m: m / pack.FT
    clear = {"status": "done", "slabs": [{"level": 1, "thickness_mm": 150}],
             "beams": [{"id": "B1", "level": 1, "from_ft": [0, 0], "to_ft": [ft(2.9), 0], "D_mm": 450}]}
    st = geometry.stairs(c["layout"]["rooms"], c["rules"], clear)[0]
    assert st.headroom_m == pytest.approx(2.85)
    across = {**clear, "beams": [{"id": "B9", "level": 1, "D_mm": 450,
                                  "from_ft": [ft(s["x"]), ft(s["y"] + 2.5)], "to_ft": [ft(s["x"] + s["w"]), ft(s["y"] + 2.5)]}]}
    st2 = geometry.stairs(c["layout"]["rooms"], c["rules"], across)[0]
    geo = geometry.build(b, c)
    geo.stairs = [st2]
    h = _res(_eval(b, c, geo)[1], "stair.headroom")[0]
    assert h.status == "fail" and "B9" in h.reason


# ---- site: corner plots, surveys and guest WC ----------------------------------------------------------------------
def test_corner_plot_takes_front_setback_on_the_second_road():
    b = _brief(corner_plot=True, corner_side="left")
    r = pack.for_brief(b)
    assert r["setback_left_m"] == r["setback_front_m"] and r["setback_right_m"] == r["setback_side_m"]
    s = geometry.site(b, r)
    assert s.frontage == ["front", "left"] and s.neighbours["left"] == "road"
    assert any("Corner plot" in a for a in s.assumptions)


def test_unsurveyed_site_is_declared():
    b, c = _brief(), _reference()
    _, res = _eval(b, c)
    assert _res(res, "site.survey")[0].status == "unknown"
    assert not _res(res, "law.setbacks")[0].evidence
    b2 = _brief(surveyed=True, ground_level_m=0.15, neighbours={"left": "building", "right": "open", "rear": "open"})
    _, res2 = _eval(b2, c)
    assert _res(res2, "site.survey")[0].status == "pass" and _res(res2, "law.setbacks")[0].evidence


def test_guest_wc_needs_a_route_that_avoids_bedrooms():
    b, c = _brief(), _reference()
    geo, res = _eval(b, c)
    assert _res(res, "route.guest_wc")[0].status == "fail"  # the fixture's toilets all open off bedrooms
    geo.openings.append(geo.openings[0].model_copy(update={"id": "oG", "kind": "door", "connects": ["toilet_elder", "passage_0"],
                                                           "wall": geo.openings[0].wall}))
    assert _res(checks.evaluate(geo, c["rules"], b), "route.guest_wc")[0].status == "pass"


# ---- reviews bind to one revision -----------------------------------------------------------------------------------
def test_review_goes_stale_after_a_geometry_or_site_change(monkeypatch):
    monkeypatch.setattr(orchestrator, "_STRUCT_POOL", type("P", (), {"submit": lambda self, *a: None})())
    b, c = _brief(), _reference()
    hid = "geo_review"
    HouseTwinRepository.save(HouseTwin(house_id=hid, metadata={"brief": b.model_dump(), "brief_revision": 1}))
    orchestrator.commit_edit(hid, b, c, "reference plan")
    rec = orchestrator.add_review(hid, "professional_review", "architect_1", "openings, stairs, routes", "checked on site plan")
    assert rec["current"] and rec["revision"] == 1
    twin = HouseTwinRepository.get(hid)
    assert orchestrator.reviews(twin)[0]["current"]
    c2 = copy.deepcopy(c)
    for rm in c2["layout"]["rooms"]:
        if rm["id"] == "kitchen":
            rm["d"] -= 0.3
            break
    for rm in c2["layout"]["rooms"]:
        if rm["id"] == "bedroom_elder":
            rm["y"] -= 0.3
            rm["d"] += 0.3
    orchestrator.commit_edit(hid, b, c2, "kitchen shortened")
    twin = HouseTwinRepository.get(hid)
    revs = orchestrator.reviews(twin)
    assert twin.geometry.revision == 2 and not revs[0]["current"] and revs[0]["revision"] == 1
    # a site change alone (a survey of the neighbours) also invalidates a fresh review
    orchestrator.add_review(hid, "professional_review", "architect_1", "openings", "rev 2")
    b2 = _brief(neighbours={"rear": "building"})
    orchestrator.commit_edit(hid, b2, c2, "survey added")
    assert [r["current"] for r in orchestrator.reviews(HouseTwinRepository.get(hid))] == [False, False]


def test_new_safety_values_cannot_be_overridden():
    for k in ("stair_min_headroom_m", "court_min_m", "access_door_clear_mm", "egress_travel_m", "stair_landing_ratio"):
        assert k in pack.SAFETY_LOCKED
        r = pack.rules(9, 15, 9, overrides={k: {"value": 0.1, "reason": "test", "by": "x"}})
        assert r[k] == pack.rules(9, 15, 9)[k]
