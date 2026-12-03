"""
Rule results measured on the explicit geometry (HANDOFF PR 3). Each result names the element, what was measured, what
the rule requires, the rule's source, and whether the measurement has evidence behind it (modelled geometry or survey
data, not a default). Status is pass, fail, unknown (a fact the check needs is not modelled or not surveyed) or
not_applicable, always with a reason. Routes go through placed openings, never through touching rectangles.
"""
import heapq
from typing import Any, Dict, List, Optional

from backend.app.models.twin import Geometry, Opening, RuleResult
from backend.app.services import geometry as G

BEDROOM = ("bedroom", "bedroom_master", "bedroom_elder")
TOL = 0.01


def _mid(geo: Geometry, o: Opening):
    w = next(x for x in geo.walls if x.id == o.wall)
    L = max(G._length(w), 1e-9)
    t = (o.offset_m + o.width_m / 2) / L
    return (w.x0 + (w.x1 - w.x0) * t, w.y0 + (w.y1 - w.y0) * t)


def travel(geo: Geometry) -> Dict[str, float]:
    """Walking distance (m) from each space's centre to the nearest exit: the street door, or on an upper floor the stair
    (the exit route down). Through openings, Manhattan within a room; conservative (centre to centre)."""
    sp = {s.id: s for s in geo.spaces}
    centre = {s.id: (s.x + s.w / 2, s.y + s.d / 2) for s in geo.spaces}
    stair_len = {st.space: sum(f.run_m * 1.25 for f in st.flights) + (st.landing_depth_m or 0) for st in geo.stairs}
    g = G.graph(geo)
    low = min((s.floor for s in geo.spaces), default=0)
    exits = ["street"] + [s.id for s in geo.spaces if s.type == "stair" and s.floor > low]
    dist = {e: 0.0 for e in exits}
    pq = [(0.0, e) for e in exits]
    while pq:
        d, a = heapq.heappop(pq)
        if d > dist.get(a, 1e18):
            continue
        for b, o in g[a]:
            if b == "street":
                continue
            if o is None:  # porch from the street, or up/down a stair
                step = 0.0 if a == "street" else stair_len.get(a, stair_len.get(b, 6.0))
            else:
                m = _mid(geo, o)
                step = abs(centre[b][0] - m[0]) + abs(centre[b][1] - m[1])
                if a != "street":
                    step += abs(centre[a][0] - m[0]) + abs(centre[a][1] - m[1])
            if d + step < dist.get(b, 1e18):
                dist[b] = d + step
                heapq.heappush(pq, (d + step, b))
    return {k: round(v, 2) for k, v in dist.items() if k in sp}


def evaluate(geo: Geometry, r: Dict[str, Any], brief, built_m2: Optional[float] = None,
             parking: Optional[Dict[str, Any]] = None) -> List[RuleResult]:
    out: List[RuleResult] = []
    src = r.get("sources", {})
    site = geo.site
    sp = {s.id: s for s in geo.spaces}

    def add(rule, element, status, measured=None, required=None, unit="", source="", evidence=True, reason=""):
        out.append(RuleResult(rule=rule, element=element, status=status, measured=measured, required=required, unit=unit,
                              source=source, evidence=evidence, reason=reason))

    # ---- jurisdiction and site --------------------------------------------------------------------------------
    add("law.rule_pack", r["city"], "unknown" if not r.get("verified") else "pass", r.get("rules_version"), "a verified pack",
        source=r.get("rules_version", ""), evidence=bool(r.get("verified")),
        reason="" if r.get("verified") else f"The {r['city']} rules are an unverified draft: every value needs a local architect's sign-off.")
    add("site.survey", "plot", "pass" if site.surveyed else "unknown", "surveyed" if site.surveyed else "from the brief", "a site survey",
        evidence=site.surveyed, reason="; ".join(site.assumptions))
    band = r.get("setback_band", {})
    add("law.setbacks", "plot", "pass" if band.get("matched", True) else "unknown", site.setbacks_m, site.setbacks_m, "m",
        r.get("setback_source", ""), site.surveyed,
        "The buildable area is drawn inside these setbacks." if band.get("matched", True) else "; ".join(r.get("band_assumptions", [])))
    if built_m2 is not None:
        area = site.plot_m[0] * site.plot_m[1]
        fsi = round(built_m2 / area, 3)
        st, why = "pass", f"Within the base FSI {r['fsi_base']}."
        if fsi > r["fsi_max"] + TOL:
            st, why = "fail", f"Over the cap {r['fsi_max']} for a {site.road_width_m:g} m road."
        elif fsi > r["fsi_base"] + TOL:
            st = "unknown"
            why = (f"Above the base FSI {r['fsi_base']}: the rest needs " +
                   " and ".join(a["requires"] for a in r.get("fsi_allowances", [])) + ", to be confirmed for this plot.")
        if not r.get("fsi_band", {}).get("matched", True):
            st, why = "unknown", "; ".join(r.get("band_assumptions", []))
        add("law.fsi", "plot", st, fsi, {"base": r["fsi_base"], "max": r["fsi_max"]}, "ratio", r.get("fsi_source", ""), site.surveyed, why)

    # ---- doors -----------------------------------------------------------------------------------------------
    for o in geo.openings:
        if o.kind != "door":
            continue
        a, b = o.connects
        types = {sp[x].type for x in (a, b) if x}
        # the front door is the main door; a side door from the car porch is an ordinary door
        need = r["door_main_mm"] if b is None or a is None else r["door_toilet_mm"] if "toilet" in types else r["door_habitable_mm"]
        add("door.width", f"{o.id} {a}–{b or 'outside'}", "pass" if o.width_m * 1000 >= need - 1 else "fail", round(o.width_m * 1000),
            need, "mm", src.get("doors", ""), True, "" if o.width_m * 1000 >= need - 1 else "The shared wall is too short for the door.")

    # ---- routes through openings ------------------------------------------------------------------------------
    lost = G.unreached(geo)
    add("route.every_space", "plan", "fail" if lost else "pass", lost, [], evidence=True,
        reason=("No door path from the street to: " + ", ".join(lost)) if lost else "Every space has a door path from the street.")
    elder_rooms = [s.id for s in geo.spaces if "elder" in s.id and s.type in ("bedroom_elder", "toilet")]
    if not brief.elders:
        add("route.elder", "plan", "not_applicable", reason="No elder in the household.")
    elif not elder_rooms:
        add("route.elder", "plan", "fail", [], ["bedroom_elder", "toilet_elder"], reason="No elder's bedroom or bath in this plan.")
    else:
        # a wheelchair or walker needs the accessible-route clear width; otherwise an ordinary room door's clear opening
        access = bool(brief.elder_mobility_issue)
        clear = round(r["access_door_clear_mm"] / 1000 if access else r["door_habitable_mm"] / 1000 - G.FRAME, 3)
        ok = lambda o: o is not None and o.clear_width_m >= clear - 0.005 and o.threshold_mm <= r["access_threshold_mm"]
        got = G.reach(geo, edge_ok=ok)
        miss = [x for x in elder_rooms if x not in got]
        if not miss:
            path = got[max(elder_rooms, key=lambda x: len(got[x]))]
            step = round(min(sp[x].level_m for x in elder_rooms) - site.levels_m["ground"], 3)
            add("route.elder", ", ".join(elder_rooms), "pass", {"path": path, "entry_step_m": step}, f"door clear ≥ {clear} m, no stair",
                "m", src.get("access", "") if access else src.get("doors", ""), True,
                f"Step-free inside; the {step} m entry step is the elder.street_route ramp check."
                + (" Accessible-route widths (mobility issue)." if access else " Ordinary door widths (no mobility issue given)."))
        else:
            loose = G.reach(geo, edge_ok=lambda o: o is not None)
            narrow = set()
            for m in (m for m in miss if m in loose):
                path = loose[m]
                for u, v in zip(path, path[1:]):
                    pair = {None if x == "street" else x for x in (u, v)}
                    narrow |= {o.id for o in geo.openings if set(o.connects) == pair and o.kind in ("door", "archway") and not ok(o)}
            narrow = sorted(narrow)
            why = (f"Openings on the way are under {clear} m clear or have a threshold: {', '.join(narrow)}." if all(m in loose for m in miss)
                   else "No route without a stair.")
            add("route.elder", ", ".join(miss), "fail", miss, f"door clear ≥ {clear} m, no stair", "",
                src.get("access", "") if access else src.get("doors", ""), True, why)
    toilets = [s.id for s in geo.spaces if s.type == "toilet" and not s.id.startswith("rental")]
    if not toilets:
        add("route.guest_wc", "plan", "not_applicable", reason="No toilet in this plan.")
    else:
        got = G.reach(geo, blocked=lambda s: s.type in BEDROOM)
        common = [t for t in toilets if t in got]
        add("route.guest_wc", ", ".join(common) or "toilets", "pass" if common else "fail", common, "a WC reachable without a bedroom",
            evidence=True, reason="" if common else "Every toilet is reached only through a bedroom.")
    dist = travel(geo)
    far = max((s for s in geo.spaces if G.hab({"type": s.type, "id": s.id}) and s.id in dist), key=lambda s: dist[s.id], default=None)
    if far:
        ok = dist[far.id] <= r["egress_travel_m"] + TOL
        add("route.egress", far.id, "pass" if ok else "fail", dist[far.id], r["egress_travel_m"], "m", src.get("egress", ""), True,
            "Longest walk from a habitable room to the street door, or on an upper floor to the stair. "
            "How NBC Part 4 applies to a private house is to be confirmed.")
    if brief.parking == "car" and parking is not None:
        add("route.vehicle", "car bays", "pass" if parking["cars"] >= brief.cars else "fail", parking["cars"], brief.cars, "cars",
            evidence="gate_surveyed" in parking.get("access", []),
            reason="; ".join(parking.get("blocked") or []) or "Gate, approach and bay checked (household.car_count).")

    # ---- light and air through real openings --------------------------------------------------------------------
    walls = {w.id: w for w in geo.walls}
    for s in geo.spaces:
        if s.type in G.NO_WINDOW:
            continue
        mine = [o for o in geo.openings if s.id in o.connects and None in o.connects and o.kind in ("window", "vent")]
        if G.hab({"type": s.type, "id": s.id}):
            need = round(s.w * s.d * r["window_ratio"], 2)
            have = round(sum(o.width_m * o.height_m for o in mine), 2)
            outer = sum(G._length(w) for w in geo.walls if s.id in w.sides and None in w.sides and w.kind == "wall")
            add("vent.area", s.id, "pass" if have >= need - TOL else "fail", have, need, "m²", src.get("window_ratio", ""), True,
                "" if have >= need - TOL else (f"Outside walls total {outer:.2f} m; only {have} m² of window fits." if outer else "No outside wall."))
        elif s.type in G.WET:
            add("vent.wet", s.id, "pass" if mine else "unknown", len(mine), 1, "openings", evidence=bool(mine),
                reason="" if mine else "No outside wall: needs a duct or mechanical exhaust (not modelled).")
        for o in mine:
            w = walls[o.wall]
            if w.faces in site.frontage:
                st, why = "pass", "Opens to the road."
            elif w.open_to != "boundary":
                st = "pass" if w.open_m >= r["court_min_m"] - TOL else "fail"
                why = f"Faces {w.open_to} {w.open_m} m away (court at least {r['court_min_m']} m)."
            elif w.open_m >= site.setbacks_m[w.faces] - TOL:
                st, why = "pass", f"Opens onto the {w.faces} setback ({w.open_m} m to the boundary)."
            else:
                cond = site.neighbours.get(w.faces, "unknown")
                st = {"open": "pass", "building": "fail"}.get(cond, "unknown")
                why = f"{w.open_m} m to the {w.faces} boundary; beyond it: {cond}."
            add("vent.exposure", f"{o.id} {s.id}", st, w.open_m, r["court_min_m"] if w.open_to != "boundary" else site.setbacks_m.get(w.faces),
                "m", src.get("court", ""), st != "unknown" and (w.open_to != "boundary" or site.surveyed or w.faces in site.frontage), why)

    # ---- concept spaces: courtyard, void, terrace (PR 4) -------------------------------------------------------
    for ft in geo.features:
        if ft.kind == "courtyard":
            side = min(ft.w, ft.d)
            add("court.size", ft.id, "pass" if side >= r["court_min_m"] - TOL else "fail", round(side, 2), r["court_min_m"], "m",
                src.get("court", ""), True, f"{ft.area_m2} m², open to the sky through {len(ft.floors)} floor(s).")
            add("court.access", ft.id, "pass" if ft.access else "fail", ft.access, "a door from a living space", evidence=True,
                reason="" if ft.access else "No door onto the courtyard: it is only a light well.")
            add("court.drainage", ft.id, "unknown", None, "floor fall to a drain and the storm line", evidence=False,
                reason="Courtyard drainage is not modelled.")
        elif ft.kind == "void":
            add("void.guard", ft.id, "unknown", None, "a guard at least 1.0 m high on every open edge", evidence=False,
                reason="The open edges are drawn as guarded; the guard's height and strength are not modelled.")
            add("void.fire", ft.id, "unknown", None, "smoke and fire separation between the floors it joins", evidence=False,
                reason=f"The void joins floors {ft.floors}; fire separation is not modelled.")
        elif ft.kind == "terrace":
            side = min(ft.w, ft.d)
            ok = side >= G.TERRACE_MIN - TOL and ft.area_m2 >= 3.0
            add("terrace.usable", ft.id, "pass" if ok else "fail", {"depth_m": round(side, 2), "area_m2": ft.area_m2},
                {"depth_m": G.TERRACE_MIN, "area_m2": 3.0}, evidence=True)
            add("terrace.access", ft.id, "pass" if ft.access else "fail", ft.access, "a door from the floor beside it", evidence=True,
                reason="" if ft.access else "No room on that floor faces it with space for a door: a roof, not a terrace.")
            for rule, need in (("terrace.guard", "a parapet or railing at least 1.0 m high"), ("terrace.drainage", "fall to outlets"),
                               ("terrace.structure", "the slab designed for an accessible roof")):
                add(rule, ft.id, "unknown", None, need, evidence=False, reason="Not part of the checked geometry yet.")

    # ---- stairs ---------------------------------------------------------------------------------------------
    for st in geo.stairs:
        fl = st.flights
        add("stair.riser", st.id, "pass" if max(f.rise_mm for f in fl) <= r["stair_max_riser_mm"] + 0.5 else "fail",
            max(f.rise_mm for f in fl), r["stair_max_riser_mm"], "mm", src.get("stair", ""), True)
        add("stair.tread", st.id, "pass" if min(f.tread_mm for f in fl) >= r["stair_min_tread_mm"] - 0.5 else "fail",
            min(f.tread_mm for f in fl), r["stair_min_tread_mm"], "mm", src.get("stair", ""), True)
        add("stair.width", st.id, "pass" if min(f.width_m for f in fl) >= r["stair_min_width_m"] - TOL else "fail",
            min(f.width_m for f in fl), r["stair_min_width_m"], "m", src.get("stair", ""), True)
        need = round(r["stair_landing_ratio"] * max(f.width_m for f in fl), 3)
        if st.landing_depth_m is None:
            add("stair.landing", st.id, "unknown", None, need, "m", src.get("stair", ""), False, st.headroom_note if "box" in st.headroom_note
                else "No landing is modelled in this stair.")
        else:
            add("stair.landing", st.id, "pass" if st.landing_depth_m >= need - TOL else "fail", st.landing_depth_m, need, "m", src.get("stair", ""), True)
        if st.headroom_m is None:
            add("stair.headroom", st.id, "unknown", None, r["stair_min_headroom_m"], "m", src.get("headroom", ""), False, st.headroom_note)
        else:
            add("stair.headroom", st.id, "pass" if st.headroom_m >= r["stair_min_headroom_m"] - TOL else "fail", st.headroom_m,
                r["stair_min_headroom_m"], "m", src.get("headroom", ""), True, st.headroom_note)
    return out


def summary(results: List[RuleResult]) -> Dict[str, int]:
    out = {"pass": 0, "fail": 0, "unknown": 0, "not_applicable": 0}
    for x in results:
        out[x.status] += 1
    return out
