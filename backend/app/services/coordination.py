"""
Coordination pass (HANDOFF PR 5): conflicts between disciplines that each discipline's own check misses. Every result is
a RuleResult with a "coord." rule id, measured on the twin's geometry, structure and service routes, with a suggested fix
where one is standard. Status: fail (a conflict), unknown (a fact needed is not modelled or surveyed), pass, or
not_applicable. These do not gate the Judge; they are what an architect and engineers resolve together.
"""
import math
from typing import Any, Dict, List

from backend.app.models.twin import HouseTwin, RuleResult

FT = 0.3048
MARGIN = 0.15        # m: a column this far inside a shaft or opening edge is in it, not on its wall
SOIL_SLOPE = 1 / 60  # practice for 100-110 mm soil drains (IS 1742; draft value)
COVER = 0.45         # m: shallowest invert at the first inspection chamber
WET = ("toilet", "utility", "laundry")


def _r(rule, element, status, measured=None, required=None, unit="", source="", evidence=True, reason=""):
    return RuleResult(rule=rule, element=element, status=status, measured=measured, required=required, unit=unit,
                      source=source, evidence=evidence, reason=reason)


def _columns(twin: HouseTwin) -> List[Dict[str, Any]]:
    """Column centres and sizes in metres: the designed frame when it exists, else the preliminary grid."""
    sd = twin.structural_design or {}
    if sd.get("status") == "done" and sd.get("columns"):
        seen = {}
        for c in sd["columns"]:
            k = (round(c["at_ft"][0], 2), round(c["at_ft"][1], 2))
            seen.setdefault(k, {"id": c["id"], "x": k[0] * FT, "y": k[1] * FT, "b": c["b_mm"] / 1000, "d": c["D_mm"] / 1000})
        return list(seen.values())
    return [{"id": f"C{i + 1}", "x": c.x * FT, "y": c.y * FT, "b": c.size_mm / 1000, "d": (c.size_y_mm or c.size_mm) / 1000}
            for i, c in enumerate(twin.structure.columns)]


def _inside(c, sp, margin=MARGIN) -> bool:
    return sp.x + margin < c["x"] < sp.x + sp.w - margin and sp.y + margin < c["y"] < sp.y + sp.d - margin


def evaluate(twin: HouseTwin, brief) -> List[RuleResult]:
    out: List[RuleResult] = []
    geo = twin.geometry
    if geo is None:
        return out
    cols = _columns(twin)
    framed = (twin.structural_design or {}).get("status") == "done"

    # beam over the stair: the stair's own headroom check, restated as the coordination item it is
    for st in geo.stairs:
        if st.headroom_m is None:
            out.append(_r("coord.beam_stair", st.id, "unknown", reason=st.headroom_note or "Frame above the stair not designed yet.",
                          evidence=False))
        else:
            ok = st.headroom_m >= 2.2 - 0.01
            out.append(_r("coord.beam_stair", st.id, "pass" if ok else "fail", st.headroom_m, 2.2, "m", evidence=True,
                          reason=st.headroom_note + ("" if ok else " Fix: move or upturn the beam, or move the stair.")))

    # columns standing inside a shaft (stair, lift) or across a door opening
    for sp in (s for s in geo.spaces if s.type in ("stair", "lift")):
        hit = [c["id"] for c in cols if _inside(c, sp)]
        out.append(_r("coord.shaft_column", sp.id, "fail" if hit else "pass", hit, "no column inside", evidence=True,
                      reason=f"Column(s) {', '.join(hit)} stand inside the {sp.type} shaft. Fix: shift the grid line to the shaft wall."
                      if hit else ("Checked against the designed frame." if framed else "Checked against the preliminary column grid.")))
    walls = {w.id: w for w in geo.walls}
    blocked = []
    for o in (o for o in geo.openings if o.kind in ("door", "archway")):
        w = walls[o.wall]
        L = math.hypot(w.x1 - w.x0, w.y1 - w.y0) or 1e-9
        ux, uy = (w.x1 - w.x0) / L, (w.y1 - w.y0) / L
        for c in cols:
            t = (c["x"] - w.x0) * ux + (c["y"] - w.y0) * uy
            off = abs((c["x"] - w.x0) * uy - (c["y"] - w.y0) * ux)
            half = max(c["b"], c["d"]) / 2
            if off <= half + 0.05 and o.offset_m - half < t < o.offset_m + o.width_m + half:
                blocked.append(f"{c['id']} in {o.id} ({' / '.join(x or 'outside' for x in o.connects)})")
    out.append(_r("coord.door_column", "openings", "fail" if blocked else "pass", blocked, "no column in a door or archway",
                  evidence=True, reason=(f"A column stands in a door: {'; '.join(blocked)}. Fix: move the column to the wall's end "
                                         "or the door along its wall.") if blocked else ""))

    mep = twin.mep_routes or {}
    if not mep:
        out.append(_r("coord.services", "plan", "not_applicable", reason="Services are routed for the chosen design only."))
        return out

    # drains through beams: each crossing needs a sleeve the structural engineer approves
    xs = mep.get("clashes") or []
    out.append(_r("coord.pipe_beam", "drains", "fail" if xs else "pass", len(xs), 0, "crossings", evidence=True,
                  reason=(f"{len(xs)} drain crossing(s) of a beam, e.g. {xs[0]['pipe']} on floor {xs[0]['floor']}. Fix: {xs[0]['fix']}."
                          if xs else "No drain crosses a beam.")))

    # drain fall from the first chamber to the site connection
    runs = mep.get("sewer_runs") or []
    if not getattr(brief, "sewer_available", True):
        out.append(_r("coord.drain_fall", "sewer", "not_applicable", reason="No municipal sewer: septic tank and soak pit on site."))
    elif runs:
        length = max(sum(math.dist(a, b) for a, b in zip(run, run[1:])) for run in runs) * FT
        need = round(length * SOIL_SLOPE, 3)
        invert = getattr(brief, "sewer_invert_m", None)
        ground = brief.ground_level_m or 0.0
        if invert is None:
            out.append(_r("coord.drain_fall", "sewer", "unknown", need, f"{length:.1f} m of drain at 1:60", "m", evidence=False,
                          reason="The road sewer's level is not surveyed, so the fall to it can't be checked."))
        else:
            avail = round(ground - COVER + invert, 3)  # first chamber invert above the sewer invert at the connection
            out.append(_r("coord.drain_fall", "sewer", "pass" if avail >= need else "fail", avail, need, "m", evidence=brief.surveyed,
                          reason=f"{length:.1f} m of drain needs {need} m of fall; the site gives {avail} m."
                          + ("" if avail >= need else " Fix: a deeper first chamber, a shorter run, or a pumped connection.")))

    # electrical equipment in wet rooms
    rooms = {(f.floor_no, r.name): r for f in twin.floors for r in f.rooms}

    def room_at(fno, p):
        for (fl, _), r in rooms.items():
            if fl == fno and r.x <= p[0] <= r.x + r.length_ft and r.y <= p[1] <= r.y + r.width_ft:
                return r
        return None
    bad = []
    for b in mep.get("boards", []):
        r = room_at(b["floor"], b["at"])
        if r is not None and (r.type or "") in WET:
            bad.append(f"board on floor {b['floor']} in {r.name}")
    for fno, fl in (mep.get("floors") or {}).items():
        for x in fl.get("fixtures", []):
            r = room_at(int(fno), (x["x"], x["y"]))  # where it actually is, not which room's list it is in
            if x.get("kind") in ("socket", "switchboard") and r is not None and (r.type or "") == "toilet":
                bad.append(f"{x['kind']} in {r.name}")
    out.append(_r("coord.electrical_wet", "electrical", "fail" if bad else "pass", bad, "no board, switchboard or socket in a bathroom",
                  source="IS 732 / NBC Part 8 (bathroom zones; draft reading)", evidence=True,
                  reason="Fix: move it outside the bathroom (a shaver or geyser point needs an IP-rated outlet)." if bad else ""))
    return out
