"""PR 4 (HANDOFF.md): two architecturally different homes for one brief. The outdoor-room concept (an open courtyard on a
wide plot, a skylit double-height void on a narrow one) and the privacy concept are real geometry, checked against the
same required program; their difference is measured on door connections (mirror-blind); ranking reads real doors and
daylight; a section explains the site response; verdicts are recorded per option."""
import copy
import random

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.models.brief import Brief
from backend.app.services import checks, compare, generator, geometry, orchestrator, pack, rank, section, solver
from backend.app.services.repository import HouseTwinRepository
from backend.eval.run import diversity
from backend.tests.test_parking_entry import _brief

WIDE = dict(plot_width_ft=40, plot_depth_ft=60, floors_wanted=2, couples=1, kids=2, elder_singles=1, puja="nook")


def _strat(b):
    return generator.strategies(b, pack.for_brief(b))[0]


def _eligible(b, concept, seeds=4):
    """The first eligible home meeting the brief over a few seeds. The solver's layouts vary with the machine (cores,
    timing), so the property is that the concept can produce one, not that one fixed seed does."""
    seen = []
    for sd in range(1, seeds + 1):
        c = solver.solve_ex(b, _strat(b), random.Random(f"{sd}:{concept}"), concept=concept)["candidate"]
        if c is None:
            seen.append((sd, "no layout"))
            continue
        ev = orchestrator.evaluate(b, c, {})
        if ev["eligible"] and ev["meets_brief"]:
            return b, c
        seen.append((sd, ev["unmet_required"], ev["route_blocked"], [f["message"][:80] for f in ev["judge"]["failures"]]))
    pytest.fail(f"no eligible {concept} home: {seen}")


@pytest.fixture(scope="module")
def court():
    return _eligible(Brief(**WIDE), "outdoor_room")


@pytest.fixture(scope="module")
def void():
    return _eligible(_brief(), "outdoor_room")


@pytest.fixture(scope="module")
def private():
    return _eligible(Brief(**WIDE), "privacy")


def _r(results, rule):
    return [x for x in results if x.rule == rule]


def test_concept_mode_follows_the_plot():
    r = pack.rules(12, 18, 9)
    st2, st1 = {"floors": 2, "stilt": False}, {"floors": 1, "stilt": False}
    assert solver.concept_rooms("outdoor_room", st2, {"width_m": 8.0}, r)[0] == "courtyard"
    assert solver.concept_rooms("outdoor_room", st2, {"width_m": 6.1}, r)[0] == "void"
    assert solver.concept_rooms("outdoor_room", st1, {"width_m": 6.1}, r) == (None, None)  # one storey, too narrow


def test_courtyard_is_open_to_the_sky_through_every_floor(court):
    b, c = court
    assert c and c["layout"]["concept"]["mode"] == "courtyard"
    rooms = {r["id"]: r for r in c["layout"]["rooms"]}
    ct = rooms["courtyard"]
    for v in (r for r in rooms.values() if r["type"] == "void"):
        assert all(abs(v[k] - ct[k]) < 1e-6 for k in ("x", "y", "w", "d"))
    assert generator.built_up_m2(c["layout"]) == pytest.approx(sum(r["w"] * r["d"] for r in rooms.values() if r["type"] not in generator.NON_FSI))
    ev = orchestrator.evaluate(b, c, {})
    assert ev["eligible"] and ev["meets_brief"], (ev["route_blocked"], ev["unmet_required"], ev["judge"]["failures"])
    geo = geometry.build(b, c)
    f = next(x for x in geo.features if x.kind == "courtyard")
    assert f.open_to_sky and f.access and len(f.floors) == 2
    res = checks.evaluate(geo, c["rules"], b)
    assert _r(res, "court.size")[0].status == "pass" and _r(res, "court.access")[0].status == "pass"
    assert _r(res, "court.drainage")[0].status == "unknown"
    court_windows = [x for x in res if x.rule == "vent.exposure" and "Faces courtyard" in x.reason]
    assert all(x.status == "pass" for x in court_windows)


def test_void_rises_over_the_living_room(void):
    b, c = void
    assert c and c["layout"]["concept"]["mode"] == "void"
    rooms = c["layout"]["rooms"]
    v = next(r for r in rooms if r["type"] == "void")
    lv = next(r for r in rooms if r["type"] == "living" and r["floor"] == v["floor"] - 1)
    assert lv["x"] <= v["x"] + 1e-6 and v["x"] + v["w"] <= lv["x"] + lv["w"] + 1e-6
    assert lv["y"] <= v["y"] + 1e-6 and v["y"] + v["d"] <= lv["y"] + lv["d"] + 1e-6
    geo = geometry.build(b, c)
    f = next(x for x in geo.features if x.kind == "void")
    assert "living" in f.sees and not f.open_to_sky
    res = checks.evaluate(geo, c["rules"], b)
    assert _r(res, "void.guard")[0].status == "unknown" and _r(res, "void.fire")[0].status == "unknown"
    sec = section.build(geo, "mumbai", b.facing)
    assert sec["through"] == v["id"] and any(ln[4] == "skylight" for ln in sec["lines"])
    assert any("Double-height" in n for n in sec["notes"])


def test_privacy_keeps_generations_and_couples_apart(private):
    b, c = private
    assert c and c["layout"]["concept"]["id"] == "privacy"
    geo = geometry.build(b, c)
    walls = [set(w.sides) for w in geo.walls if None not in w.sides]
    types = {sp.id: sp.type for sp in geo.spaces}
    for a, bs in (("bedroom_elder", ("living", "kitchen", "dining")), ("bedroom_master", ("bedroom", "bedroom_elder"))):
        for s in walls:
            if a in {types.get(x) for x in s}:
                assert not ({types.get(x) for x in s} & set(bs)), s
    ev = orchestrator.evaluate(b, c, {})
    assert ev["eligible"] and ev["meets_brief"]


def test_two_homes_meet_one_program_and_differ_in_use(court, private):
    b, c1 = court
    _, c2 = private
    g1, g2 = geometry.build(b, c1), geometry.build(b, c2)
    d = compare.difference(c1, c2, g1, g2)
    assert d["materially_different"] and not d["mirror_or_same"] and "courtyard" in d["only_first"]  # a terrace may come too
    m = copy.deepcopy(c1)
    solver.mirror(m)
    assert compare.same_plan(c1, m)  # a mirror is the same home
    assert compare.door_graph(geometry.build(b, m)) == compare.door_graph(g1)
    assert not compare.difference(c1, m, g1, geometry.build(b, m))["materially_different"]


def test_ranking_reads_real_doors_and_the_kitchen_asked_for(court):
    b, c = court
    closed = Brief(**{**WIDE, "kitchen": "closed"})
    open_ = Brief(**{**WIDE, "kitchen": "open"})
    gc, go = geometry.build(closed, c), geometry.build(open_, c)
    fc, fo = rank.features(c, gc), rank.features(c, go)
    assert fc["open_plan"] == 0.0 and fo["open_plan"] == 1.0 and fc["outdoor_room"] == 1.0
    sc = rank.score(closed, c, {}, 0, 0, None, gc)["total"]
    sc_wrong = rank.score(closed, c, {}, 0, 0, None, go)["total"]  # an open kitchen for a closed-kitchen brief
    assert sc > sc_wrong


def test_diversity_ignores_mirrors():
    ev = {"summary": {"envelope_ft": [20.0, 30.0]}, "preview": [{"f": 0, "id": "a", "x": 0.0, "y": 0.0, "w": 5.0, "d": 4.0},
                                                               {"f": 0, "id": "b", "x": 5.0, "y": 0.0, "w": 15.0, "d": 4.0}]}
    mir = {**ev, "preview": [{**r, "x": 20.0 - r["x"] - r["w"]} for r in ev["preview"]]}
    assert diversity([ev, mir]) == 0.0
    other = {**ev, "preview": [{**r, "y": 10.0} for r in ev["preview"]]}
    assert diversity([ev, other]) == 1.0


def test_stepped_upper_floor_makes_an_accessible_terrace():
    b = Brief(**{**WIDE, "elder_singles": 0})
    c = solver.solve_ex(b, _strat(b), random.Random(3), step_m=2.5)["candidate"]
    geo = geometry.build(b, c)
    t = next((f for f in geo.features if f.kind == "terrace"), None)
    assert t and t.access and min(t.w, t.d) >= geometry.TERRACE_MIN
    res = checks.evaluate(geo, c["rules"], b)
    assert _r(res, "terrace.usable")[0].status == "pass" and _r(res, "terrace.access")[0].status == "pass"
    assert {x.status for x in res if x.rule in ("terrace.guard", "terrace.drainage", "terrace.structure")} == {"unknown"}
    assert t.id not in geometry.unreached(geo) and "terrace_1" in geometry.reach(geo)


@pytest.mark.parametrize("facing,winter", [("N", "rear"), ("S", "front"), ("E", "across")])
def test_noon_sun_side(facing, winter):
    sun = {x["season"]: x for x in section.noon_sun(19.07, facing)}
    assert sun["winter"]["from"] == winter and sun["winter"]["altitude_deg"] == pytest.approx(47.5, abs=0.1)
    assert sun["summer"]["altitude_deg"] == pytest.approx(85.6, abs=0.1)


def test_compare_api_records_verdicts_and_anonymous_drawings(monkeypatch, court, private):
    b, c1 = court
    _, c2 = private
    monkeypatch.setattr(solver, "solve_ex", lambda br, st, rng, *a, concept=None, **k: {
        "status": "feasible", "candidate": copy.deepcopy(c1 if concept == "outdoor_room" else c2)})
    api = TestClient(app)
    h = api.post("/api/v1/house", json={}).json()
    hid, auth = h["house_id"], {"X-Edit-Token": h["edit_token"]}
    assert api.post(f"/api/v1/house/{hid}/brief", json=WIDE, headers=auth).status_code == 200
    assert api.post(f"/api/v1/house/{hid}/compare", headers=auth).status_code == 200  # background task runs in the client
    r = api.get(f"/api/v1/house/{hid}/compare", headers=auth).json()
    assert r["status"] == "done" and r["same_program"] and r["difference"]["materially_different"]
    o = r["options"][0]
    assert o["title"] and o["serves"] and o["trade_off"] and o["section"]["lines"]
    v = api.post(f"/api/v1/house/{hid}/compare/{o['id']}/verdict", headers=auth,
                 json={"text": "Puja beside the courtyard", "spaces": ["living", "not_a_room"]}).json()
    assert v["spaces"] == ["living"] and v["concept"] == "outdoor_room"
    d = api.get(f"/api/v1/house/{hid}/compare/{o['id']}/dxf", headers=auth)
    assert d.status_code == 200 and "SEC_SLAB" in d.text and hid not in d.text and "STATUS" not in d.text
    ch = api.post(f"/api/v1/house/{hid}/options/choose", headers=auth, json={"id": o["id"]})
    assert ch.status_code in (200, 409)  # chosen through the normal path (acceptance if it changes the brief)
    api.post(f"/api/v1/house/{hid}/brief", json={**WIDE, "kids": 1}, headers=auth)  # a new brief clears the comparison
    assert api.get(f"/api/v1/house/{hid}/compare", headers=auth).json()["status"] == "none"
    assert HouseTwinRepository.get(hid).metadata.get("verdicts")  # verdicts stay as research records


def test_reference_brief_yields_two_different_homes_with_one_program():
    """HANDOFF PR 4 acceptance on the (provisional) reference site: two options, both meeting the same required program,
    differing in use, each with a section."""
    b = _brief()
    for seed in (1, 2, 3):  # layouts vary with the machine; one of a few seeds must give the pair
        res = compare.build(b, lambda br, c: orchestrator.evaluate(br, c, {}), seed=seed)
        if res["same_program"]:
            break
    assert [o["available"] for o in res["options"]] == [True, True], [o.get("why") for o in res["options"]]
    assert res["same_program"], [(o["concept"], o.get("unmet_required"), o.get("route_blocked")) for o in res["options"]]
    assert res["difference"]["materially_different"]
    assert all(o["section"]["notes"] for o in res["options"])
