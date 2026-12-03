"""PR 1 (HANDOFF.md): the family's brief survives selection and edits, and search results say what was established."""
import copy
import random

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import generator, orchestrator, pack, requirements, solver
from backend.app.services.repository import HouseTwinRepository

client = TestClient(app)
ONE = {"floors": 1, "parking": "two_wheeler", "stilt": False}


def _layout(*rooms, strategy=ONE):
    """A one-floor test plan: living at the front, a passage behind it, the given rooms behind the passage (3 m each)."""
    out = [{"id": "living", "type": "living", "floor": 0, "x": 0.0, "y": 0.0, "w": 4.0, "d": 3.0},
           {"id": "passage_0", "type": "passage", "floor": 0, "x": 0.0, "y": 3.0, "w": 3.0 * max(1, len(rooms)), "d": 1.0}]
    for i, (rid, t) in enumerate(rooms):
        out.append({"id": rid, "type": t, "floor": 0, "x": 3.0 * i, "y": 4.0, "w": 3.0, "d": 3.0})
    return {"id": "t1", "strategy": strategy, "floors": strategy["floors"], "layout": {"rooms": out, "dropped": []}}


def _brief(**kw):
    kw.setdefault("floors_wanted", 1)
    return Brief(**kw, sources={k: "user" for k in kw})


def test_family_bedrooms_exclude_guest_and_rental():
    b = _brief(bedrooms=4, guest_room=True)
    three = _layout(("bedroom_master", "bedroom_master"), ("bedroom_2", "bedroom"), ("bedroom_3", "bedroom"), ("bedroom_guest", "bedroom"))
    chk = requirements.check(b, three)
    beds = next(i for i in chk["requirements"] if i["id"] == "household.bedrooms")
    assert beds["observed"] == 3 and beds["status"] == "unmet" and chk["requires_acceptance"]
    four = _layout(("bedroom_master", "bedroom_master"), ("bedroom_2", "bedroom"), ("bedroom_3", "bedroom"), ("bedroom_4", "bedroom"),
                   ("bedroom_guest", "bedroom"))
    chk = requirements.check(b, four)
    assert chk["meets_brief"] and not chk["requires_acceptance"]


def test_a_bath_counts_only_on_a_usable_route():
    b = _brief(bedrooms=1, bathrooms=2)
    ok = _layout(("bedroom_master", "bedroom_master"), ("toilet_common", "toilet"), ("toilet_2", "toilet"))
    assert requirements.check(b, ok)["meets_brief"]
    cut = copy.deepcopy(ok)
    t = next(r for r in cut["layout"]["rooms"] if r["id"] == "toilet_2")
    t["y"] = 9.0  # no shared wall with anything: nobody can walk to it
    chk = requirements.check(b, cut)
    baths = next(i for i in chk["requirements"] if i["id"] == "household.bathrooms")
    assert baths["observed"] == 1 and baths["status"] == "unmet" and "toilet_2" in chk["route_blocked"]


def test_defaults_the_family_never_set_are_preferred_and_demotions_hold():
    b = Brief(floors_wanted=1, bedrooms=1, wfh_people=1, sources={"bedrooms": "user", "floors_wanted": "user"})
    chk = requirements.check(b, _layout(("bedroom_master", "bedroom_master")))
    study = next(i for i in chk["requirements"] if i["id"] == "room.study")
    assert study["priority"] == "preferred" and study["status"] == "unmet" and chk["meets_brief"]
    b2 = Brief(**{**b.model_dump(), "sources": {**b.sources, "wfh_people": "user"}, "priorities": {"room.study": "preferred"}})
    assert requirements.check(b2, _layout(("bedroom_master", "bedroom_master")))["meets_brief"]


def _house(brief: Brief, pool) -> str:
    hid = f"truth_{random.randrange(16**8):08x}"
    HouseTwinRepository.save(HouseTwin(house_id=hid, status="choosing", metadata={"brief": brief.model_dump(), "brief_revision": 3,
                                                                                    "pool": pool}))
    return hid


def _solved(brief: Brief, strat, seed=1):
    res = solver.solve_ex(brief, strat, random.Random(seed))
    assert res["status"] == "feasible", res
    return res["candidate"]


def test_scooter_fallback_needs_an_exact_acceptance():
    roomy = dict(plot_width_ft=40, plot_depth_ft=60, floors_wanted=2, couples=1, kids=1, puja="none")
    cand = _solved(Brief(**roomy, parking="two_wheeler"), {"floors": 2, "parking": "two_wheeler", "stilt": False})
    want = _brief(**roomy, parking="car", cars=1)
    ev = orchestrator.evaluate(want, cand, {})
    assert "household.car_count" in ev["unmet_required"] and ev["requires_acceptance"]
    assert any("cars asked, 0 here" in c for c in ev["compromises"])  # the board says the same thing the check does
    hid = _house(want, [cand])
    with pytest.raises(orchestrator.AcceptanceRequired) as e:
        orchestrator.choose(hid, cand["id"])
    d = e.value.detail
    assert d["items"] == sorted(ev["unmet_required"]) and d["brief_revision"] == 3
    for stale in ({**d, "brief_revision": 2}, {**d, "candidate_id": "other"}, {**d, "items": []}):
        with pytest.raises(orchestrator.AcceptanceRequired):
            orchestrator.choose(hid, cand["id"], stale)
    r = orchestrator.choose(hid, cand["id"], {k: d[k] for k in ("brief_revision", "candidate_id", "items")})
    twin = HouseTwinRepository.get(hid)
    assert twin.metadata["accepted_changes"]["items"] == d["items"] and r["requirements"]["accepted"]
    assert r["status"] == ("ready" if r["judge_summary"]["pass"] else "needs_review")


def test_route_blocked_design_is_never_ready():
    b = _brief(plot_width_ft=30, plot_depth_ft=40, floors_wanted=2, elders=1)
    st = generator.strategies(b, pack.rules(30 * pack.FT, 40 * pack.FT, b.road_width_m, b.city))[0]
    good = _solved(b, st)
    assert not solver.reachable(good["layout"])  # the known good layout clears the screen
    bad = copy.deepcopy(good)
    bad["id"] = "blocked1"
    elder = next(r for r in bad["layout"]["rooms"] if r["id"] == "bedroom_elder")
    elder["y"] += 40.0  # cut off from every circulation room
    assert "bedroom_elder" in solver.reachable(bad["layout"])
    ev = orchestrator.evaluate(b, bad, {})
    assert not ev["eligible"] and "bedroom_elder" in ev["route_blocked"]
    hid = _house(b, [bad])
    try:
        r = orchestrator.choose(hid, "blocked1")
    except orchestrator.AcceptanceRequired as e:
        r = orchestrator.choose(hid, "blocked1", e.value.detail if hasattr(e, "value") else e.detail)
    assert r["status"] != "ready" and any("Not reachable" in x for x in r["status_reasons"])


def test_fixed_seed_30x40_elder_options_all_clear_the_route_screen():
    """HANDOFF line 54: a fast option with an unreachable elder bedroom was saved as ready. Both lanes are screened now."""
    b = Brief(plot_width_ft=30, plot_depth_ft=40, elders=1)
    hid = _house(b, [])
    later = []
    orchestrator.start_options(hid, seed=0, background=lambda fn, *a: later.append((fn, a)))
    fast = HouseTwinRepository.get(hid).metadata["options"]
    for fn, a in later:
        fn(*a)
    md = HouseTwinRepository.get(hid).metadata
    for o in fast + md["options"]:
        assert o["eligible"] and not o["route_blocked"], (o["id"], o["route_blocked"])
    assert md["search"]["status"] in ("match", "compromise_only", "search_limit", "infeasible", "no_match")


def test_absent_optional_study_adds_no_constraint():
    """HANDOFF: a requested 15 m2 study against a 12 m2 cap made the whole model infeasible even when left out."""
    b = _brief(plot_width_ft=30, plot_depth_ft=40, floors_wanted=2, wfh_people=1, room_sizes={"study": 15})
    st = generator.strategies(b, pack.rules(30 * pack.FT, 40 * pack.FT, b.road_width_m, b.city))[0]
    res = solver.solve_ex(b, st, random.Random(0))
    assert res["status"] == "feasible", res
    c = res["candidate"]
    study = next((r for r in c["layout"]["rooms"] if r["id"] == "study"), None)
    chk = requirements.check(b, c)
    item = next(i for i in chk["requirements"] if i["id"] == "room.study")
    if study:  # placed at the size asked
        assert study["w"] * study["d"] >= 15 - 0.05 and item["status"] == "met"
    else:  # left out: reported as a change the family must accept, never silently
        assert item["status"] == "unmet" and chk["requires_acceptance"]


def test_solver_outcomes_keep_their_meaning(monkeypatch):
    b = _brief(plot_width_ft=40, plot_depth_ft=60, floors_wanted=2, couples=1, kids=1)
    st = {"floors": 2, "parking": "two_wheeler", "stilt": False}
    monkeypatch.setattr(solver, "TIME_LIMIT_S", 1e-6)
    assert solver.solve_ex(b, st, random.Random(0))["status"] == "search_limit"
    monkeypatch.undo()
    tiny = _brief(plot_width_ft=20, plot_depth_ft=30, floors_wanted=2, parking="car", cars=1, elders=1)
    res = solver.solve_ex(tiny, {"floors": 2, "parking": "car", "stilt": False}, random.Random(0))
    assert res["status"] == "infeasible" and res["scope"] and res["why"]  # proved under the model, with what it is about
    assert solver._LOCK.acquire(timeout=5)
    try:
        assert solver.solve_ex(b, st, random.Random(0))["status"] == "busy"
    finally:
        solver._LOCK.release()


def test_compromised_library_plan_does_not_hide_an_exact_solver_result(monkeypatch):
    from backend.app.services import library
    b = _brief(plot_width_ft=40, plot_depth_ft=60, floors_wanted=2, couples=1, kids=1, puja="none")
    lone = _solved(b, {"floors": 1, "parking": "two_wheeler", "stilt": False})  # one storey: a compromise on storeys
    monkeypatch.setattr(library, "plans", lambda *a, **k: [lone])
    report = {}
    out = orchestrator._solved(b, {}, [], seed=0, report=report)
    assert any(a["source"] == "solver" and a.get("asked") for a in report["attempts"])
    assert any(e["meets_brief"] and e["eligible"] for _, e in out), (
        report["attempts"], [(e["meets_brief"], e["eligible"], e["route_blocked"], e["unmet_required"],
                              [f["message"] for f in e["judge"]["failures"]]) for _, e in out])


def _new_house(brief_json):
    res = client.post("/api/v1/house", json={}).json()
    hid, auth = res["house_id"], {"X-Edit-Token": res["edit_token"]}
    assert client.post(f"/api/v1/house/{hid}/brief", json=brief_json, headers=auth).status_code == 200
    opts = client.post(f"/api/v1/house/{hid}/options", headers=auth).json()["options"]
    r = client.post(f"/api/v1/house/{hid}/options/choose", json={"id": opts[0]["id"]}, headers=auth)
    if r.status_code == 409:
        d = r.json()["detail"]
        r = client.post(f"/api/v1/house/{hid}/options/choose", headers=auth, json={"id": opts[0]["id"], "accept": {
            "brief_revision": d["brief_revision"], "candidate_id": d["candidate_id"], "items": d["items"]}})
    assert r.status_code == 200, r.text
    return hid, auth


ROOMY = {"plot_width_ft": 40, "plot_depth_ft": 60, "floors_wanted": 2, "couples": 1, "kids": 1, "puja": "none"}


def test_what_if_apply_is_bound_to_its_base_and_idempotent():
    hid, auth = _new_house(ROOMY)
    w = client.post(f"/api/v1/house/{hid}/whatif", json={"change": "study"}, headers=auth).json()
    assert w["possible"] and any(p["t"] == "study" for p in w["preview"])
    # an intervening change makes the preview stale
    assert client.post(f"/api/v1/house/{hid}/edit", json={"action": "mirror"}, headers=auth).status_code == 200
    r = client.post(f"/api/v1/house/{hid}/whatif", json={"change": "study", "apply": True, "preview_id": w["preview_id"]}, headers=auth)
    assert r.status_code == 409
    w = client.post(f"/api/v1/house/{hid}/whatif", json={"change": "study"}, headers=auth).json()
    assert "preview_id" in w, w
    body = {"change": "study", "apply": True, "preview_id": w["preview_id"]}
    r1 = client.post(f"/api/v1/house/{hid}/whatif", json=body, headers=auth)
    r2 = client.post(f"/api/v1/house/{hid}/whatif", json=body, headers=auth)  # a retry of the same apply
    assert r1.status_code == 200 and r2.status_code == 200 and r2.json().get("repeated")
    assert HouseTwinRepository.get(hid).metadata["versions"][0]["note"]  # applied once: one new version, not two
    assert len([v for v in HouseTwinRepository.get(hid).metadata["versions"] if "What if" in v["note"]]) == 0


def test_rejected_what_if_keeps_the_design(monkeypatch):
    hid, auth = _new_house(ROOMY)
    before = HouseTwinRepository.get(hid).metadata["chosen"]
    monkeypatch.setattr(solver, "solve_ex", lambda *a, **k: {"status": "infeasible", "candidate": None, "scope": {"floor": 1}, "why": "test"})
    w = client.post(f"/api/v1/house/{hid}/whatif", json={"change": "study"}, headers=auth).json()
    assert w["applied"] is False and w["possible"] is False and w["outcome"] == "infeasible"
    md = HouseTwinRepository.get(hid).metadata
    assert md["chosen"] == before and "whatif" not in md and md["brief"]["wfh_people"] == 0


def test_exterior_choices_accumulate_in_the_brief():
    hid, auth = _new_house(ROOMY)
    vocab = client.get("/api/v1/exterior/vocab").json()["elements"]
    picks = [(k, list(v["options"])[-1]) for k, v in vocab.items() if isinstance(v, dict) and v.get("options")][:2]
    assert len(picks) == 2
    for k, v in picks:
        assert client.post(f"/api/v1/house/{hid}/exterior", json={"choices": {k: v}}, headers=auth).status_code == 200
    ext = HouseTwinRepository.get(hid).metadata["brief"]["exterior"]
    assert all(ext.get(k) == v or v in (ext.get(k) or []) for k, v in picks), ext  # multi-select elements store lists
