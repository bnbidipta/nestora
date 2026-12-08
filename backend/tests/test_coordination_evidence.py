"""PR 5 (HANDOFF.md), engineering half: the coordination pass finds conflicts between disciplines, each discipline's
evidence level is stated honestly, and exports claim only what that evidence supports."""
import copy

import pytest

from backend.app.models.twin import Column, HouseTwin
from backend.app.services import coordination, derive, evidence, geometry, orchestrator
from backend.app.services.repository import HouseTwinRepository
from backend.tests.test_parking_entry import _brief, _reference

FT = 0.3048


def _twin(b=None, c=None, engines=True):
    t = HouseTwin(house_id="coord")
    derive.apply(t, b or _brief(), c or _reference(), engines=engines)
    return t


def _c(t, rule):
    return [x for x in t.checks if x.rule == rule]


def test_coordination_results_join_the_checks():
    t = _twin()
    rules = {x.rule for x in t.checks if x.rule.startswith("coord.")}
    assert {"coord.beam_stair", "coord.shaft_column", "coord.door_column", "coord.pipe_beam", "coord.drain_fall",
            "coord.electrical_wet"} <= rules
    assert _c(t, "coord.beam_stair")[0].status == "unknown"  # no frame designed yet
    assert _c(t, "coord.electrical_wet")[0].status == "pass"  # bathroom switchboards sit outside the door


def test_column_inside_the_stair_shaft_is_a_clash():
    b, c = _brief(), _reference()
    t = _twin(b, c)
    s = next(sp for sp in t.geometry.spaces if sp.type == "stair" and sp.floor == 0)
    t.structure.columns.append(Column(x=(s.x + s.w / 2) / FT, y=(s.y + s.d / 2) / FT, size_mm=300, size_y_mm=300))
    res = [x for x in coordination.evaluate(t, b) if x.rule == "coord.shaft_column" and x.element == s.id][0]
    assert res.status == "fail" and res.measured


def test_openings_slide_clear_of_columns_when_the_wall_allows():
    b, c = _brief(), _reference()
    geo = geometry.build(b, c)
    o = next(x for x in geo.openings if x.kind == "window" and "bedroom_elder" in x.connects)
    w = next(x for x in geo.walls if x.id == o.wall)
    mid = o.offset_m + o.width_m / 2
    L = ((w.x1 - w.x0) ** 2 + (w.y1 - w.y0) ** 2) ** 0.5
    cx, cy = w.x0 + (w.x1 - w.x0) * mid / L, w.y0 + (w.y1 - w.y0) * mid / L
    before = o.offset_m
    assert geometry.avoid_columns(geo, [(cx, cy, 0.15)]) >= 1  # columns rise through every floor: the stacked opening moves too
    assert o.offset_m != before and not (o.offset_m - 0.15 < mid < o.offset_m + o.width_m + 0.15)


def test_drain_fall_needs_the_sewer_level():
    t = _twin()
    assert _c(t, "coord.drain_fall")[0].status == "unknown"
    deep = _twin(_brief(sewer_invert_m=1.5, surveyed=True))
    assert _c(deep, "coord.drain_fall")[0].status == "pass" and _c(deep, "coord.drain_fall")[0].evidence
    shallow = _twin(_brief(sewer_invert_m=0.5))
    assert _c(shallow, "coord.drain_fall")[0].status == "fail"
    none = _twin(_brief(sewer_available=False))
    assert _c(none, "coord.drain_fall")[0].status == "not_applicable"


def test_board_in_a_bathroom_is_a_clash():
    b = _brief()
    t = _twin(b)
    toilet = next(r for f in t.floors for r in f.rooms if (r.type or "") == "toilet" and f.floor_no == 0)
    t.mep_routes = copy.deepcopy(t.mep_routes)
    t.mep_routes["boards"][0]["at"] = [toilet.x + toilet.length_ft / 2, toilet.y + toilet.width_ft / 2]
    res = [x for x in coordination.evaluate(t, b) if x.rule == "coord.electrical_wet"][0]
    assert res.status == "fail" and toilet.name in res.measured[0]


def test_evidence_levels_and_claims_follow_current_reviews(monkeypatch):
    monkeypatch.setattr(orchestrator, "_STRUCT_POOL", type("P", (), {"submit": lambda self, *a: None})())
    b, c = _brief(), _reference()
    hid = "ev_claims"
    HouseTwinRepository.save(HouseTwin(house_id=hid, metadata={"brief": b.model_dump(), "brief_revision": 1}))
    orchestrator.commit_edit(hid, b, c, "reference plan")
    t = HouseTwinRepository.get(hid)
    ev = evidence.build(t, b, orchestrator.reviews(t))
    assert ev["architecture"]["level"] == "calculated" and ev["structure"]["level"] == "concept" and ev["cost"]["level"] == "concept"
    cl = evidence.claims(t, ev)
    assert not cl["may_claim_compliance"] and "NOT FOR APPROVAL OR CONSTRUCTION" in cl["lines"][0] and "revision 1" in cl["lines"][0]
    orchestrator.add_review(hid, "professional_review", "arch_1", "openings and routes", "", disciplines=["architecture"])
    t = HouseTwinRepository.get(hid)
    assert evidence.build(t, b, orchestrator.reviews(t))["architecture"]["level"] == "reviewed"
    for d in evidence.DISCIPLINES:
        orchestrator.add_review(hid, "authority_approval", "bmc", "building permission", "", "BP/123", disciplines=[d])
    t = HouseTwinRepository.get(hid)
    ev = evidence.build(t, b, orchestrator.reviews(t))
    assert evidence.claims(t, ev)["approved"] and evidence.claims(t, ev)["lines"][0].startswith("APPROVED DESIGN")
    c2 = copy.deepcopy(c)  # any geometry change: every approval goes stale, the claim falls back to concept
    for rm in c2["layout"]["rooms"]:
        if rm["id"] == "kitchen":
            rm["d"] -= 0.3
        if rm["id"] == "bedroom_elder":
            rm["y"] -= 0.3
            rm["d"] += 0.3
    orchestrator.commit_edit(hid, b, c2, "kitchen shortened")
    t = HouseTwinRepository.get(hid)
    ev = evidence.build(t, b, orchestrator.reviews(t))
    assert not evidence.claims(t, ev)["approved"] and all(ev[d]["level"] not in ("reviewed", "approved") for d in evidence.DISCIPLINES)


def test_dxf_states_the_claims(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    monkeypatch.setattr(orchestrator, "_STRUCT_POOL", type("P", (), {"submit": lambda self, *a: None})())
    b, c = _brief(), _reference()
    hid = "ev_dxf"
    HouseTwinRepository.save(HouseTwin(house_id=hid, metadata={"brief": b.model_dump(), "brief_revision": 1}))
    orchestrator.commit_edit(hid, b, c, "reference plan")
    api = TestClient(app)
    d = api.get(f"/api/v1/house/{hid}/export/dxf").text
    assert "CONCEPT DESIGN - NOT FOR APPROVAL OR CONSTRUCTION" in d and "STRUCTURE: concept" in d and "Site: from the family" in d
    r = api.get(f"/api/v1/house/{hid}/checks").json()
    assert r["claims"]["may_claim_compliance"] is False and set(r["evidence"]) == set(evidence.DISCIPLINES)
    assert any(x["rule"].startswith("coord.") for x in r["results"])
