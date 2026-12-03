"""
Discipline evidence and the claims an export may make (HANDOFF PR 5). Each discipline has a level:

  concept     - rules of thumb or drawn intent only
  calculated  - computed by our engines on this revision's geometry, not reviewed by a professional
  reviewed    - a current professional review of this exact revision covers the discipline
  approved    - a current authority approval covers it

with what it rests on, what is assumed, and what is still pending. An export states the revision, date, site inputs, the
checked scope and this evidence; it never says compliant, approved or for construction unless a current approval covers
every discipline (orchestrator.reviews makes a review current only while the reviewed site, geometry and rules hold).
"""
import time
from typing import Any, Dict, List

from backend.app.models.twin import HouseTwin

DISCIPLINES = ("architecture", "structure", "electrical", "plumbing", "cost")


def build(twin: HouseTwin, brief, reviews: List[Dict[str, Any]]) -> Dict[str, Any]:
    checks = twin.checks or []
    count = lambda pre, st: sum(1 for c in checks if c.rule.startswith(pre) and c.status == st)
    sd = twin.structural_design or {}
    mep = twin.mep_routes or {}
    boq = (twin.metadata or {}).get("boq") or {}
    site = twin.geometry.site if twin.geometry else None
    out: Dict[str, Any] = {}

    arch_fail = sum(1 for c in checks if c.status == "fail" and not c.rule.startswith(("coord.", "law.")))
    out["architecture"] = {
        "level": "calculated" if twin.geometry else "concept",
        "basis": ["placed doors, windows and stairs measured against the rule pack", f"{count('', 'pass')} checks pass"],
        "assumed": (site.assumptions if site else []) + ["rule pack is an unverified draft"],
        "pending": ([f"{arch_fail} failing check(s)"] if arch_fail else []) + [f"{count('', 'unknown')} check(s) need facts not yet modelled or surveyed",
                                                                           "local architect's review of rule applicability"]}
    if sd.get("status") == "done":
        assumed = ["loads and materials from the rule pack"] + (["soil bearing capacity assumed (no soil test)"] if sd.get("soil", {}).get("assumed", brief.soil_sbc_kn_m2 is None) else [])
        if brief.future_extra_floor:
            assumed.append("future floor: sized for, but its own evidence (FSI, approval) is pending")
        out["structure"] = {"level": "calculated", "basis": ["3D frame analysis (PyNite), IS 456 / IS 13920 member design", "bar bending schedule"],
                            "assumed": assumed, "pending": ["independent check and signature by a structural engineer"]}
    else:
        out["structure"] = {"level": "concept", "basis": ["preliminary grid and thumb-rule member sizes"],
                            "assumed": ["load, soil and safety factor"], "pending": ["frame analysis", "structural engineer's design"]}
    out["electrical"] = {"level": "concept" if not mep else "calculated",
                         "basis": ["point counts, circuits by room and estimated demand"] + (["routes drawn on this plan"] if mep else []),
                         "assumed": ["connected load from point allowances", "earth pits by rule of thumb"],
                         "pending": ["circuit and load schedule by a licensed electrical contractor", "earthing and protection test",
                                     "commissioning record"]}
    out["plumbing"] = {"level": "concept" if not mep else "calculated",
                       "basis": ["schematic drain, water and vent routes"] + (["stacks, chambers and gully traps placed"] if mep else []),
                       "assumed": (["sewer at the road (location and level not surveyed)"] if getattr(brief, "sewer_invert_m", None) is None
                                   else []) + ["nominal slopes"],
                       "pending": ["utility connection records", "route levels and falls on site"]}
    out["cost"] = {"level": "concept", "basis": ["thumb-rule quantities", f"draft regional rates as of {boq.get('rates_as_of', 'unknown')}"],
                   "assumed": ["GST and approvals excluded", "rates unverified"], "pending": ["measured quantities", "independent estimate"]}

    for d in DISCIPLINES:  # a current review or approval of this revision raises the level
        cur = [r for r in reviews if r.get("current") and d in (r.get("disciplines") or [])]
        if any(r["kind"] == "authority_approval" for r in cur):
            out[d]["level"] = "approved"
        elif cur:
            out[d]["level"] = "reviewed"
        out[d]["reviews"] = [{"kind": r["kind"], "by": r["by"], "at": r["at"], "reference": r.get("reference", "")} for r in cur]
    return out


def claims(twin: HouseTwin, ev: Dict[str, Any]) -> Dict[str, Any]:
    """What an export may say: always the revision, date, site inputs, checked scope and evidence; 'approved for
    construction' only when every discipline has a current approval."""
    md = twin.metadata or {}
    g = twin.geometry
    summ = (md.get("evaluation") or {}).get("summary") or {}
    approved = all(ev.get(d, {}).get("level") == "approved" for d in DISCIPLINES)
    lines = [
        ("APPROVED DESIGN" if approved else "CONCEPT DESIGN - NOT FOR APPROVAL OR CONSTRUCTION")
        + f" - revision {g.revision if g else 0} - {time.strftime('%Y-%m-%d')}",
        f"Rules: {g.rules_version if g else 'n/a'} (draft, unverified)",
        "Site: " + ("surveyed" if g and g.site.surveyed else "from the family's brief, not surveyed"),
        f"Checked: {summ.get('pass', 0)} pass, {summ.get('fail', 0)} fail, {summ.get('unknown', 0)} unknown",
    ] + [f"{d.upper()}: {ev[d]['level']}" + (f" - pending: {ev[d]['pending'][0]}" if ev[d]["pending"] and ev[d]["level"] != "approved" else "")
         for d in DISCIPLINES if d in ev]
    return {"approved": approved, "may_claim_compliance": approved, "lines": lines}
