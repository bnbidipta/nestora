"""PR 2 (HANDOFF.md): parking and entry as site geometry, checked on the reference fixture in three separate layers
(represent, validate independently, generate) plus deliberately broken variants and the two benchmark regressions."""
import copy
import json
import os
import random

from backend.app.models.brief import Brief
from backend.app.models.twin import Column, HouseTwin
from backend.app.services import derive, generator, orchestrator, pack, requirements, solver
from backend.app.services.judge import JudgeService

FIX = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "reference_site_provisional.json"), encoding="utf-8"))


def _brief(**over) -> Brief:
    kw = {**FIX["brief"], **over}
    return Brief(**kw, sources={k: "user" for k in kw})


def _reference(brief: Brief = None):
    """The fixture's plan as a candidate the rest of the app reads."""
    b = brief or _brief()
    r = pack.rules(b.plot_width_ft * pack.FT, b.plot_depth_ft * pack.FT, b.road_width_m, b.city)
    env = pack.envelope(b.plot_width_ft * pack.FT, b.plot_depth_ft * pack.FT, r)
    rooms = []
    for x in FIX["plan"]["rooms"]:
        rm = generator._room(x["id"], x["type"], x["floor"], 1, r)
        if x["type"] == "porch":
            rm.update(generator.parking_bays(b.cars, b.independent_cars))
        rm.update(x)
        for k, edge in (("x", env["width_m"]), ("y", env["depth_m"])):  # snap drawn edges onto the setback lines
            dim = "w" if k == "x" else "d"
            if abs(rm[k] + rm[dim] - edge) < 0.01:
                rm[dim] = edge - rm[k]
        e = 1e-3
        rm["exterior"] = rm["x"] < e or rm["y"] < e or abs(rm["x"] + rm["w"] - env["width_m"]) < e or abs(rm["y"] + rm["d"] - env["depth_m"]) < e
        rooms.append(rm)
    return {"id": "reference", "strategy": {"floors": 2, "parking": "car", "stilt": False}, "arrangement": "reference",
            "jitter": 0, "floors": 2, "envelope": env, "rules": r,
            "layout": {"rooms": rooms, "dropped": [], "depths": {}, "stair_left": False, "collapse": False, "stilt": False}}


def _req(chk, rid):
    return next(i for i in chk["requirements"] if i["id"] == rid)


# ---- 1. represent ---------------------------------------------------------------------------------------------
def test_reference_plan_is_represented():
    b, c = _brief(), _reference()
    env = c["envelope"]
    for rm in c["layout"]["rooms"]:  # inside the buildable envelope
        assert rm["x"] >= -1e-6 and rm["y"] >= -1e-6 and rm["x"] + rm["w"] <= env["width_m"] + 1e-3 and rm["y"] + rm["d"] <= env["depth_m"] + 1e-3, rm["id"]
    chk = requirements.check(b, c)
    car = _req(chk, "household.car_count")
    assert car["observed"] == 1 and car["access_checked"] and car["arrangement"] == "side_by_side"
    assert chk["meets_brief"] and not chk["route_blocked"], [i for i in chk["requirements"] if i["status"] == "unmet"]


# ---- 2. validate independently --------------------------------------------------------------------------------
def test_reference_plan_validates_independently():
    b, c = _brief(), _reference()
    twin = HouseTwin(house_id="ref")
    derive.apply(twin, b, c, engines=False)
    judge = JudgeService.validate_house(twin)
    assert judge.passed, judge.failures
    chk = requirements.check(b, c, twin=twin)  # with the structural grid: no column inside the car bay
    assert chk["meets_brief"], [(i["id"], i.get("blocked")) for i in chk["requirements"] if i["status"] == "unmet"]
    assert _req(chk, "elder.street_route")["status"] == "met" and _req(chk, "elder.ground_bedroom_route")["status"] == "met"


# ---- 3. generate ----------------------------------------------------------------------------------------------
def test_search_finds_the_reference_program():
    """The live search can produce a plan with the reference's whole program (car through the gate, elder suite on the
    ground floor, 4 bedrooms, 3 baths); a seed that can't is reported as a compromise, never as a match."""
    b = _brief()
    st = generator.strategies(b, pack.rules(b.plot_width_ft * pack.FT, b.plot_depth_ft * pack.FT, b.road_width_m, b.city))[0]
    assert st == {"floors": 2, "parking": "car", "stilt": False}
    exact = 0
    for seed in (0, 1, 2):
        res = solver.solve_ex(b, st, random.Random(seed))
        assert res["status"] in ("feasible", "search_limit"), res  # never a false 'infeasible' on a workable site
        if res["status"] == "feasible":
            ev = orchestrator.evaluate(b, res["candidate"], {})
            assert ev["eligible"], ev["route_blocked"]
            assert ev["meets_brief"] or ev["requires_acceptance"]
            exact += ev["meets_brief"]
    assert exact >= 1


# ---- broken variants: each fails for its own reason -----------------------------------------------------------
def test_moving_the_gate_away_from_the_bay_fails_parking():
    b = _brief(gate_ft=FIX["negative_variants"]["gate_moved"]["gate_ft"])
    car = _req(requirements.check(b, _reference(b)), "household.car_count")
    assert car["status"] == "unmet" and car["observed"] == 0 and any("gate" in x for x in car["blocked"])


def test_a_column_inside_the_bay_fails_parking():
    b, c = _brief(), _reference()
    twin = HouseTwin(house_id="ref")
    derive.apply(twin, b, c, engines=False)
    x, y = FIX["negative_variants"]["column_in_bay"]["column_ft"]
    twin.structure.columns.append(Column(x=x, y=y, size_mm=300, size_y_mm=300, load_tons=1.0, reason="test"))
    car = _req(requirements.check(b, c, twin=twin), "household.car_count")
    assert car["status"] == "unmet" and any("column" in x for x in car["blocked"])


def test_a_flood_plinth_breaks_the_step_free_street_route():
    b = _brief(flood_prone=True)
    route = _req(requirements.check(b, _reference(b)), "elder.street_route")
    assert route["status"] == "unmet" and route["ramp_run_m"] > route["available_m"]


def test_tandem_cannot_serve_independent_departures():
    tandem_ok = _brief(cars=2, independent_cars=False)
    c = _reference(tandem_ok)
    porch = next(r for r in c["layout"]["rooms"] if r["type"] == "porch")
    porch.update(FIX["negative_variants"]["tandem_for_independent"]["porch"])
    assert _req(requirements.check(tandem_ok, c), "household.car_count")["status"] == "met"
    independent = _brief(cars=2, independent_cars=True)
    car = _req(requirements.check(independent, c), "household.car_count")
    assert car["status"] == "unmet" and car["arrangement"] == "tandem" and car["observed"] == 1


def test_bay_axes_and_cap_follow_the_arrangement():
    two = generator.parking_bays(2, True)
    assert (two["min_w"], two["min_d"]) == (5.4, 5.0) and two["max_area"] >= two["min_area"] == 27.0  # not deepened, not capped at 18
    tandem = generator.parking_bays(2, False)
    assert (tandem["min_w"], tandem["min_d"]) == (2.7, 10.0)


# ---- benchmark regressions ------------------------------------------------------------------------------------
BENCH = dict(city="mumbai", floors_wanted=2, parking="car", traditions={}, adults=2, kids=1, elders=1, laundry=True, road_width_m=9)


def test_30x50_two_cars_reaches_search_without_the_artificial_cap():
    b = Brief(**BENCH, plot_width_ft=30, plot_depth_ft=50, facing="N", bedrooms=4, cars=2, puja="room", wfh_people=1)
    st = {"floors": 2, "parking": "car", "stilt": False}
    pre = solver.preflight(b, st)
    assert pre is None or pre["scope"].get("room") != "porch", pre  # the 18 m2 cap contradiction is gone
    res = solver.solve_ex(b, st, random.Random(0))
    assert res["status"] in ("feasible", "infeasible", "search_limit")
    if res["status"] != "feasible":
        assert res["scope"] and res["why"]  # a scoped, model-level outcome, never a bare failure


def test_30x40_reports_its_limiting_constraint():
    b = Brief(**BENCH, plot_width_ft=30, plot_depth_ft=40, facing="W", bedrooms=3, cars=1, puja="nook")
    res = solver.solve_ex(b, {"floors": 2, "parking": "car", "stilt": False}, random.Random(0))
    if res["status"] != "feasible":
        assert res["status"] in ("infeasible", "search_limit") and res["why"] and res["scope"]
