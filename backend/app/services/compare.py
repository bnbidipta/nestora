"""
Two architecturally different homes for the same brief (HANDOFF PR 4): one organised around a shaded outdoor room
(an open courtyard when the plot is wide enough, else a skylit double-height void over the living room), one organised
for privacy between generations and couples. Both are solved for the family's own brief and must meet the same required
program; the comparison reports how they differ in use (door connections and spaces, never mirrored or roof-only
variants), what each serves and what it trades off, with a plan and a section each. Families and architects can record
what they would do differently, tied to the design they saw.
"""
import random
import time
from collections import Counter
from typing import Any, Dict, List, Optional

from backend.app.models.brief import Brief
from backend.app.services import generator, geometry, pack, section, solver

TRIES = 3  # solves per concept

TEXT = {
    ("outdoor_room", "courtyard"): (
        "Around a shaded courtyard",
        "Daily life opens onto an outdoor room open to the sky: mornings with the tulsi and drying clothes, children playing "
        "in shade, festival gatherings. The living and dining rooms open onto it and the rooms beside it look into it.",
        "Gives up {area:.0f} m² of floor on every storey to the courtyard; rooms facing across it see into each other; "
        "its floor needs drainage and waterproofed edges."),
    ("outdoor_room", "void"): (
        "Around a skylit double-height living room",
        "The living room rises through two floors under a skylight; from the upstairs passage the family sees and hears the "
        "living room, so the household stays in touch across floors.",
        "Gives up {area:.0f} m² of upstairs floor to the void; sound and cooking smells travel upstairs; the open edge needs "
        "a guard and fire separation needs review."),
    ("privacy", "privacy"): (
        "For privacy between generations",
        "Elders sleep on the ground floor away from the living room and kitchen, the couple's bedroom shares no wall with "
        "the children's, and bedrooms open only off a passage or lounge.",
        "More floor goes to passages ({passage:.0f} m²); rooms feel more separate and the living room is less connected to "
        "the bedrooms."),
}


def door_graph(geo) -> Counter:
    """Which kinds of space connect to which, through doors and archways: position-free, so mirrors compare equal."""
    types = {sp.id: sp.type.replace("bedroom_master", "bedroom") for sp in geo.spaces}
    return Counter(tuple(sorted(types.get(x, "outside") if x else "outside" for x in o.connects))
                   for o in geo.openings if o.kind in ("door", "archway"))


def same_plan(a: Dict[str, Any], b: Dict[str, Any], tol: float = 0.3) -> bool:
    """True when b is a's layout, or its left-right mirror, room for room (roof and finishes are not compared)."""
    W = a["envelope"]["width_m"]
    ra = {(r["id"], r["floor"]): r for r in a["layout"]["rooms"]}
    rb = {(r["id"], r["floor"]): r for r in b["layout"]["rooms"]}
    if set(ra) != set(rb):
        return False
    for flip in (False, True):
        if all(abs((W - x["x"] - x["w"] if flip else x["x"]) - rb[k]["x"]) <= tol and abs(x["y"] - rb[k]["y"]) <= tol
               and abs(x["w"] - rb[k]["w"]) <= tol and abs(x["d"] - rb[k]["d"]) <= tol for k, x in ra.items()):
            return True
    return False


def difference(a: Dict[str, Any], b: Dict[str, Any], ga, gb) -> Dict[str, Any]:
    """How differently the two homes are used: shared door connections (Jaccard), features only one has, and whether
    one is only a mirror of the other."""
    da, db = door_graph(ga), door_graph(gb)
    inter, union = sum((da & db).values()), sum((da | db).values())
    jac = inter / union if union else 1.0
    fa, fb = {f.kind for f in ga.features}, {f.kind for f in gb.features}
    return {"door_connections_shared": round(jac, 2), "only_first": sorted(fa - fb), "only_second": sorted(fb - fa),
            "mirror_or_same": same_plan(a, b), "materially_different": not same_plan(a, b) and (jac < 0.85 or fa != fb)}


def build(brief: Brief, evaluate, seed: Optional[int] = None) -> Dict[str, Any]:
    """Both concepts for the family's brief. evaluate(brief, cand) -> option dict (orchestrator.evaluate)."""
    r = pack.for_brief(brief)
    strat = generator.strategies(brief, r)[0]
    seed = seed if seed is not None else random.randrange(1 << 30)
    out, cands, geos = [], [], []
    for concept in solver.CONCEPTS:
        c = ev = None
        for attempt in range(TRIES):  # layouts vary: keep the first that is eligible and meets the brief
            for _ in range(30):  # another family's search holds the solver: wait for it rather than report "busy"
                res = solver.solve_ex(brief, strat, random.Random(f"{seed}:{concept}:{attempt}" if attempt else f"{seed}:{concept}"),
                                      concept=concept)
                if res["status"] != "busy":
                    break
                time.sleep(2)
            if res["candidate"] is None:
                continue
            c, ev = res["candidate"], evaluate(brief, res["candidate"])
            if ev["eligible"] and ev["meets_brief"]:
                break
        if c is None:
            out.append({"concept": concept, "available": False, "outcome": res["status"], "why": res.get("why", "")})
            continue
        geo = geometry.build(brief, c)
        mode = c["layout"]["concept"]["mode"] or concept
        feat = next((f for f in geo.features if f.kind in ("courtyard", "void")), None)
        passage = sum(sp.w * sp.d for sp in geo.spaces if sp.type == "passage")
        title, serves, trade = TEXT[(concept, mode)]
        out.append({**ev, "concept": concept, "mode": mode, "available": True, "title": title, "serves": serves,
                    "trade_off": trade.format(area=feat.area_m2 if feat else 0, passage=passage),
                    "features": [f.model_dump() for f in geo.features],
                    "section": section.build(geo, brief.city, brief.facing)})
        cands.append(c)
        geos.append(geo)
    ok = [o for o in out if o.get("available")]
    same_program = len(ok) == 2 and all(o["meets_brief"] and o["eligible"] for o in ok)
    diff = difference(cands[0], cands[1], geos[0], geos[1]) if len(cands) == 2 else None
    return {"seed": seed, "strategy": strat, "options": out, "candidates": cands, "same_program": same_program,
            "difference": diff, "at": time.time()}
