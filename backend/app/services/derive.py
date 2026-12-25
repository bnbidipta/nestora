"""
Everything downstream of the chosen layout, computed (never hardcoded): rooms in the twin, structure,
MEP, finishes and a tiered BOQ with low/expected/high ranges from the rates pack.
Structural sizing is IS 456 thumb-rule *preliminary* sizing and must be checked by a structural engineer.
"""
import json
import math
import zlib
import os
from functools import cache
from typing import Any, Dict, List

from backend.app.models.brief import LIFT_FROM_FLOORS, Brief
from backend.app.models.twin import (
    ACUnit, BOQ, Beam, ColorWall, Column, Floor, Foundation, HouseTwin, MEP, Room, Structure, StyleInfo, WastePipe,
)
from backend.app.services import checks, generator, geometry, pack
from backend.app.services.engines import acoustics, climate, finishes, furniture, land, mep as mep_routes
from backend.app.services.judge import required_pump_head_m
from backend.app.services.names import display


def inr(n: float) -> str:
    """Rupees in Indian digit grouping, as the cost page shows them: 2185495 -> ₹21,85,495."""
    d = str(round(n))
    head, tail = d[:-3], d[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return "₹" + (head + "," + tail if head else tail)

FT = pack.FT
SQFT = FT * FT
MAX_GRID_M = 4.5          # target column spacing
LOAD_KN_M2 = 12.0         # dead + live + walls per floor, preliminary
CONC_N_MM2 = 10.7         # 0.4 fck(20) x 0.99 + 0.67 fy(415) x 1% steel, IS 456 cl. 39.3
TIERS = ("economy", "standard", "premium")


@cache
def styles() -> Dict[str, Dict[str, Any]]:
    with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "styles.json"), encoding="utf-8") as f:
        return {s["id"]: s for s in json.load(f)["styles"]}


def colour(name: str, hexv: str) -> ColorWall:
    """RGB/CMYK and an approximate LRV (relative luminance x 100) from a hex colour."""
    rgb = [int(hexv[i:i + 2], 16) for i in (1, 3, 5)]
    lin = [((c / 255) / 12.92) if c / 255 <= 0.04045 else (((c / 255) + 0.055) / 1.055) ** 2.4 for c in rgb]
    lrv = round(100 * (0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]))
    k = 1 - max(rgb) / 255
    cmy = [0, 0, 0] if k >= 1 else [round(100 * (1 - c / 255 - k) / (1 - k)) for c in rgb]
    return ColorWall(name=name, rgb=",".join(map(str, rgb)), cmyk=",".join(map(str, cmy + [round(100 * k)])), lrv=lrv, hex=hexv)


def _floor_material(t: str, style: Dict[str, Any], brief: Brief) -> str:
    """Material Brain: best-scoring floor for this room and family (engines/finishes.py)."""
    return finishes.choose_floor(t, brief, style["materials"]["floor"])


def style_for(brief: Brief, cand: Dict[str, Any]) -> Dict[str, Any]:
    """With several picked styles, each option gets one of them (stable per candidate), so the options mix the styles."""
    picks = [x for x in brief.styles if x in styles()] or ["indian_contemporary"]
    return styles()[picks[zlib.crc32(str(cand.get("id", "")).encode()) % len(picks)]]


def build_floors(brief: Brief, cand: Dict[str, Any], geo=None) -> List[Floor]:
    """Rooms in the twin. Window areas and door widths are the openings actually placed on walls (services/geometry.py)."""
    r, env = cand["rules"], cand["envelope"]
    geo = geo or geometry.build(brief, cand)
    st = style_for(brief, cand)
    pal = st["palette"]
    floors = []
    for f in sorted({rm["floor"] for rm in cand["layout"]["rooms"]}):
        rooms = []
        for rm in sorted((x for x in cand["layout"]["rooms"] if x["floor"] == f), key=lambda x: (x["y"], x["x"])):
            l, w = round(rm["w"] / FT, 2), round(rm["d"] / FT, 2)
            area = round(l * w, 1)
            window = round(sum(o.width_m * o.height_m for o in geo.openings
                               if o.kind in ("window", "vent") and o.connects[0] == rm["id"]) / SQFT, 1)
            door = next((o for o in geo.openings if o.kind == "door" and o.connects[0] == rm["id"]), None)
            light, dark = sorted((pal["wall"], pal["accent"]), key=lambda h: -colour("", h).lrv)
            # interiors need reflectance: the lighter style tone on walls, the darker as the feature accent
            wall = (light if colour("", light).lrv >= 55 else "#EFE9DD") if rm["type"] not in ("toilet", "kitchen") else "#F4F6F6"
            rooms.append(Room(
                name=rm["id"], type=rm["type"], length_ft=l, width_ft=w, area_sqft=area, window_area_sqft=window,
                door_width_mm=round(door.width_m * 1000) if door else geometry.door_mm(rm, brief, r),
                color_wall_A=colour(f"{st['name']} wall", wall),
                color_accent=colour(f"{st['name']} accent", dark) if rm["hab"] else None,
                material_floor=_floor_material(rm["type"], st, brief),
                x=round(rm["x"] / FT, 2), y=round(rm["y"] / FT, 2), is_ground_floor=f == 0,
                has_attached_bath=rm["type"] in ("bedroom_master", "bedroom_elder"),
                exterior=rm["exterior"], compass=generator.compass(rm, env, brief.facing), opens_to=rm.get("opens_to"),
            ))
        h = pack.floor_h(cand["rules"]) / FT
        floors.append(Floor(floor_no=f, floor_height_ft=round(h, 2), clear_height_ft=round(h - 0.25 / FT, 2),
                            area_sqft=round(sum(x.area_sqft for x in rooms), 1), rooms=rooms))
    return floors


def _grid(edges: List[float], total: float) -> List[float]:
    """Column lines: start at 0, end at total, prefer room edges, never further apart than MAX_GRID_M."""
    lines, pos = [0.0], 0.0
    cands = sorted({round(e, 3) for e in edges if 0.5 < e < total - 0.5})
    while total - pos > MAX_GRID_M + 1e-6:
        ok = [e for e in cands if pos + 1.5 <= e <= pos + MAX_GRID_M]
        pos = max(ok) if ok else pos + min(MAX_GRID_M, (total - pos) / 2)
        lines.append(round(pos, 3))
    lines.append(round(total, 3))
    return lines


def build_structure(brief: Brief, cand: Dict[str, Any]) -> Structure:
    r, env = cand["rules"], cand["envelope"]
    rooms = cand["layout"]["rooms"]
    xs = _grid([e for rm in rooms for e in (rm["x"], rm["x"] + rm["w"])], env["width_m"])
    ys = _grid([e for rm in rooms for e in (rm["y"], rm["y"] + rm["d"])], env["depth_m"])
    n_floors = cand["floors"] + (1 if brief.future_extra_floor else 0)  # sized for a future storey if asked
    cols: List[Column] = []
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            tx = ((x - xs[i - 1]) if i else 0) / 2 + ((xs[i + 1] - x) if i + 1 < len(xs) else 0) / 2
            ty = ((y - ys[j - 1]) if j else 0) / 2 + ((ys[j + 1] - y) if j + 1 < len(ys) else 0) / 2
            p_kn = tx * ty * LOAD_KN_M2 * n_floors
            ac = 1.5 * p_kn * 1000 / CONC_N_MM2
            wid = max(230, r["min_column_mm"])  # IS 13920:2016 cl. 7.1.1: at least 300 mm in seismic zones III-V
            depth = max(wid, int(math.ceil(ac / wid / 25) * 25))
            cols.append(Column(
                x=round(x / FT, 2), y=round(y / FT, 2), size_mm=wid, size_y_mm=depth, load_tons=round(p_kn / 9.81, 1),
                reason=f"Tributary {tx * ty:.1f} m² × {LOAD_KN_M2:.0f} kN/m² × {n_floors} floor(s) = {p_kn:.0f} kN; factored 1.5×, "
                       f"IS 456 cl. 39.3 short column at 1% steel, at least {wid} mm (IS 13920 cl. 7.1.1) → {wid}×{depth} mm (preliminary)."))
    beams: List[Beam] = []
    for line, others in ((xs, ys), (ys, xs)):
        for a, b in zip(others, others[1:]):
            span = round(b - a, 2)
            depth = max(230, int(math.ceil(span * 1000 / r["span_depth_ratio"] / 25) * 25) + 50)
            for _ in line:
                beams.append(Beam(span_m=span, depth_mm=depth, width_mm=230,
                                  reason=f"Span {span} m ÷ {r['span_depth_ratio']:.0f} = {span * 1000 / r['span_depth_ratio']:.0f} mm + 50 mm cover margin → {depth} mm."))
    sbc = {"hard_rock": 300.0, "red_soil": 180.0}.get(twin_soil(brief), r["soil_bearing_kn_m2"])
    max_load = max(c.load_tons for c in cols) * 9.81
    footing_side = math.sqrt(max_load * 1.1 / sbc)
    footing_total = sum(c.load_tons * 9.81 * 1.1 / sbc for c in cols)
    raft = footing_total > 0.5 * env["area_m2"] or footing_side > 2.5
    depth_m = 1.8 if twin_soil(brief) == "black_cotton" else 1.5
    found = Foundation(
        type="raft" if raft else "isolated", depth_ft=round(depth_m / FT, 1), bearing_capacity_kn_m2=sbc,
        reason=(f"Largest column {max_load:.0f} kN on {sbc:.0f} kN/m² soil needs a {footing_side:.1f} m footing; "
                f"footings would cover {footing_total / env['area_m2']:.0%} of the footprint → {'raft' if raft else 'isolated footings'}. "
                f"Depth {depth_m} m for {twin_soil(brief).replace('_', ' ')} soil. Needs a soil test."))
    return Structure(columns=cols, beams=beams, foundation=found, safety_factor=1.5, wall_load_bearing_mm=230, wall_partition_mm=115)


def twin_soil(brief: Brief) -> str:
    return brief.soil


def build_mep(twin: HouseTwin, brief: Brief) -> MEP:
    pts = {"lift": 2, "bedroom": 8, "bedroom_master": 10, "bedroom_elder": 9, "living": 12, "lounge": 8, "kitchen": 10, "toilet": 4,
           "study": 8, "dining": 5, "help": 4, "laundry": 4, "store": 1, "puja": 2, "passage": 2, "stair": 3, "balcony": 2, "porch": 3, "entrance": 2,
           "dress": 3, "mud": 3, "pantry": 2, "kitchen_work": 8, "gym": 6, "deck": 3, "courtyard": 2}
    rooms = [x for f in twin.floors for x in f.rooms]
    acs = []
    if brief.tier != "economy":
        for x in rooms:
            if x.type in ("bedroom", "bedroom_master", "bedroom_elder", "living"):
                m2 = x.area_sqft * SQFT
                acs.append(ACUnit(type="split", tonnage=1.0 if m2 <= 12 else 1.5 if m2 <= 20 else 2.0, room=x.name))
    return MEP(
        electrical_points=sum(pts.get(x.type or "", 3) for x in rooms),
        waste_pipes=[WastePipe(type="soil", dia_mm=110, slope="1:60"), WastePipe(type="waste", dia_mm=75, slope="1:80")],
        pump_head_m=required_pump_head_m(twin), electrical_water_separation_mm=350, ac_units=acs)


def _rate(node: Dict[str, Any], k: str) -> float:
    return float(node[k])


def cand_height_factor(cand: Dict[str, Any]) -> float:
    """Floor height over the 3.0 m the thumb rules assume."""
    return pack.floor_h(cand.get("rules") or {}) / pack.FLOOR_HEIGHT_M


def openings_factor(cand: Dict[str, Any]) -> float:
    """Door and window cost over the standard 2.1 m head: a taller opening needs more frame, shutter and glass."""
    return (cand.get("rules") or {}).get("door_h_m", 2.1) / 2.1


def build_boq(twin: HouseTwin, brief: Brief, cand: Dict[str, Any]) -> Dict[str, Any]:
    """Quantities from thumb rules; costs as low/expected/high for each finish tier. Rates exclude GST."""
    rp = pack.rates(brief.city)
    sqft = sum(f.area_sqft for f in twin.floors)
    c = {k: v["value"] for k, v in rp["consumption_thumb_rules_per_sqft"].items()}
    qty = {"cement_bags": sqft * c["cement_bags"], "steel_kg": sqft * c["steel_kg"],
           "sand_tons": sqft * c["sand_cft"] * 0.0283 * 1.6, "aggregate_tons": sqft * c["aggregate_cft"] * 0.0283 * 1.5,
           "bricks": sqft * c["bricks"]}
    # thumb rules are for 3.0 m floors: walls scale with the floor height, the frame about a third (columns), openings
    # with their height (a tall-openings design is 3.66 m floor to floor with 2.74 m doors)
    hk = cand_height_factor(cand)
    qty["bricks"] *= hk
    for q in ("cement_bags", "steel_kg", "sand_tons", "aggregate_tons"):
        qty[q] *= 0.7 + 0.3 * hk
    m, lab, mep = rp["materials"], rp["labour"], rp["mep_per_sqft"]
    wall_sqft = 2.5 * sqft * hk  # both faces of walls, rough
    found = twin.structure.foundation
    fp_m2 = cand["envelope"]["area_m2"]
    plinth_m = 0.9 if brief.flood_prone else 0.45
    found_m3 = fp_m2 * 0.3 if found.type == "raft" else sum(col.load_tons * 9.81 * 1.1 / found.bearing_capacity_kn_m2 for col in twin.structure.columns) * 0.45
    out: Dict[str, Any] = {"tiers": {}, "rates_as_of": rp["rates_as_of"], "rates_verified": rp.get("verified", False),
                           "gst_note": rp.get("gst_note"), "built_up_sqft": round(sqft)}
    for tier in TIERS:
        fin = rp["finishes_per_sqft"][tier]
        rng = {}
        for k in ("low", "expected", "high"):
            structure = (qty["cement_bags"] * _rate(m["cement_opc53_bag_50kg"], k) + qty["steel_kg"] * _rate(m["steel_fe500d_kg"], k)
                         + qty["sand_tons"] * _rate(m["m_sand_ton"], k) + qty["aggregate_tons"] * _rate(m["aggregate_20mm_ton"], k)
                         + sqft * _rate(lab["rcc_frame_per_sqft_builtup"], k))
            masonry = qty["bricks"] * _rate(m["red_brick_each"], k) + 1.2 * sqft * hk * _rate(lab["masonry_per_sqft"], k) + wall_sqft * _rate(lab["plaster_per_sqft"], k)
            foundation = found_m3 * (_rate(m["rmc_m25_m3"], k) + 80 * _rate(m["steel_fe500d_kg"], k))
            foundation += fp_m2 * plinth_m * 0.5 * _rate(m["rmc_m25_m3"], k)  # plinth fill + PCC, rough
            finishing = 0.8 * sqft * _rate(fin["flooring"], k) + wall_sqft * _rate(fin["paint"], k) + sqft * _rate(fin["doors_windows_lumpsum_per_sqft"], k) * openings_factor(cand)
            services = sqft * (_rate(mep["electrical"], k) + _rate(mep["plumbing"], k))
            sub = foundation + structure + masonry + finishing + services
            rng[k] = {"foundation": foundation, "structure": structure, "masonry_plaster": masonry, "finishing": finishing,
                      "mep": services, "contingency": 0.10 * sub, "total": 1.10 * sub}
        out["tiers"][tier] = {k: {a: round(b) for a, b in v.items()} for k, v in rng.items()}
    out["quantities"] = {k: round(v, 1) for k, v in qty.items()}
    return out


def emi(principal: float, annual_rate_pct: float = 8.5, years: int = 20) -> float:
    i = annual_rate_pct / 1200
    n = years * 12
    return principal / n if i == 0 else principal * i * (1 + i) ** n / ((1 + i) ** n - 1)


def _max_floors(r) -> int:
    return max(1, int(r["max_height_m"] // pack.floor_h(r)))


def apply(twin: HouseTwin, brief: Brief, cand: Dict[str, Any], engines: bool = True) -> List[Dict[str, Any]]:
    """Writes the candidate into the twin. Returns explainability records."""
    r, env = cand["rules"], cand["envelope"]
    twin.plot.plot_width_ft, twin.plot.plot_depth_ft = brief.plot_width_ft, brief.plot_depth_ft
    twin.plot.plot_area_sqft = brief.plot_width_ft * brief.plot_depth_ft
    twin.plot.road_width_ft = round(brief.road_width_m / FT, 1)
    twin.plot.orientation = {"N": "North", "E": "East", "S": "South", "W": "West"}[brief.facing]
    twin.family.adults, twin.family.elders, twin.family.toddlers = brief.adults, brief.elders, brief.kids
    twin.family.pets = [] if not brief.pets else twin.family.pets
    twin.family.wfh_members, twin.family.joint_family = brief.wfh_people, brief.joint_family
    twin.family.disabilities = ["mobility"] if brief.elder_mobility_issue else []
    twin.family.faith = ",".join(f"{k}:{v}" for k, v in brief.traditions.items())
    twin.budget.total_budget_inr = brief.budget_inr
    geo = geometry.build(brief, cand, revision=twin.metadata.get("design_revision", 0))
    from backend.app.services import look  # look reads the style catalogue from this module
    st = style_for(brief, cand)
    if look.exterior(st, brief.exterior)["facade_layout"] == "symmetric":
        geometry.symmetric_front(geo)
    geometry.align_windows(geo)  # upper windows over the ones below
    twin.floors = build_floors(brief, cand, geo)
    twin.structure = build_structure(brief, cand)
    geometry.avoid_columns(geo, [(c.x * FT, c.y * FT, max(c.size_mm, c.size_y_mm or c.size_mm) / 2000) for c in twin.structure.columns])
    if (twin.metadata.get("chosen_candidate") or {}).get("id") != cand.get("id"):
        twin.structural_design = {}  # the frame designed for another layout says nothing about this one
    twin.geometry = geo
    from backend.app.services import schedules  # door/window schedule and area statement, as on an architect's set
    twin.metadata["schedules"] = {"openings": schedules.schedule(geo),
                                  "areas": schedules.area_statement(geo, brief.plot_width_ft * FT, brief.plot_depth_ft * FT)}
    twin.mep = build_mep(twin, brief)
    boq = build_boq(twin, brief, cand)
    exp = boq["tiers"][brief.tier]["expected"]
    q = boq["quantities"]
    twin.boq = BOQ(cement_bags=round(q["cement_bags"]), steel_kg=round(q["steel_kg"]), sand_tons=q["sand_tons"],
                   aggregate_tons=q["aggregate_tons"], bricks_count=round(q["bricks"]),
                   cost_breakdown={k: float(v) for k, v in exp.items() if k != "total"},
                   total_cost_inr=float(exp["total"]), monthly_emi_inr=round(emi(0.8 * exp["total"])))
    twin.metadata["look"] = look.build(brief, cand, st)
    twin.style = StyleInfo(primary_style=st["id"], secondary_style=next((x for x in brief.styles if x != st["id"]), st["compatible"][0]),
                           mix_pct="70/30", taste_vector=twin.style.taste_vector)
    built = generator.built_up_m2(cand["layout"]) / SQFT
    twin.metadata.update({
        "city": brief.city, "road_width_m": brief.road_width_m,
        "setback_front_m": r["setback_front_m"], "setback_side_m": r["setback_side_m"], "setback_rear_m": r["setback_rear_m"],
        "envelope_width_ft": round(env["width_m"] / FT, 2), "envelope_depth_ft": round(env["depth_m"] / FT, 2),
        "fsi_built_up_sqft": round(built, 1), "fsi_used": round(built / twin.plot.plot_area_sqft, 2),
        "fsi_base": r["fsi_base"], "fsi_max": r["fsi_max"], "stair_width_mm": int(r["stair_min_width_m"] * 1000),
        "pack_verified": r["verified"], "boq": boq, "candidate_id": cand["id"], "strategy": cand["strategy"],
        "dropped_rooms": cand["layout"]["dropped"], "brief": brief.model_dump(), "corner": r.get("corner"),
    })
    decisions = [
        {"field": "setbacks", "value": f"{r['setback_front_m']}/{r['setback_side_m']}/{r['setback_rear_m']} m", "source": "pack", "rule": r["setback_source"],
         "reason": f"Plot {twin.plot.plot_area_sqft * SQFT:.0f} m² → buildable {env['width_m']:.2f} × {env['depth_m']:.2f} m."},
        {"field": "fsi", "value": f"{built:.0f} sqft ({built / twin.plot.plot_area_sqft:.2f})", "source": "pack", "rule": r["fsi_source"],
         "reason": f"Cap {r['fsi_max']} for a {brief.road_width_m:.0f} m road; base {r['fsi_base']}."},
        {"field": "floors", "value": cand["floors"], "source": "user" if cand["floors"] == brief.floors_wanted else "generator",
         "reason": "As requested." if cand["floors"] == brief.floors_wanted else (
             f"You asked for {brief.floors_wanted}; the rules for your plot and road allow up to {_max_floors(r)} (about {r['max_height_m']:.0f} m), so this design uses {cand['floors']}."
             if brief.floors_wanted > _max_floors(r) else f"You asked for {brief.floors_wanted}; this option uses {cand['floors']} so the rooms fit.")},
        {"field": "parking", "value": cand["strategy"]["parking"] + (" (stilt)" if cand["strategy"]["stilt"] else ""),
         "source": "user" if cand["strategy"]["parking"] == brief.parking else "generator",
         "reason": "As requested." if cand["strategy"]["parking"] == brief.parking else "A car stall (2.5 × 5 m) doesn't fit beside the essential rooms on this plot."},
        {"field": "style", "value": st["name"], "source": "taste" if brief.styles else "default", "reason": st["mumbai"]},
        {"field": "foundation", "value": twin.structure.foundation.type, "source": "derived", "reason": twin.structure.foundation.reason},
        {"field": "budget", "value": f"{inr(exp['total'])} ({brief.tier})", "source": "rates",
         "reason": f"Rates as of {boq['rates_as_of']}, unverified, excl. GST. Your budget {inr(brief.budget_inr)}."},
    ]
    people = brief.adults + brief.elders + brief.kids + (1 if brief.help_room else 0)
    daily = people * 135  # litres per person per day, IS 1172 / NBC Part 9 (unverified)
    twin.metadata["water"] = {"daily_litres": daily, "overhead_tank_litres": int(math.ceil(daily / 500) * 500),
                              "sump_litres": int(math.ceil(daily * 1.5 / 500) * 500),
                              "rainwater_harvesting": twin.plot.plot_area_sqft * SQFT >= 300}
    w = twin.metadata["water"]
    decisions.append({"field": "water", "value": f"{w['overhead_tank_litres']:,} L overhead, {w['sump_litres']:,} L sump", "source": "derived",
                      "reason": f"{people} people × 135 L/day. Rainwater harvesting " + ("is required for plots of 300 m² or more (DCPR 2034, unverified)." if w["rainwater_harvesting"] else "is recommended.")})
    decisions.append({"field": "plinth", "value": f"{0.9 if brief.flood_prone else 0.45} m above road", "source": "user" if brief.flood_prone else "default",
                      "reason": "Raised for monsoon waterlogging; the entrance needs steps plus a ramp." if brief.flood_prone else "Standard plinth; tell us if your street floods."})
    if brief.future_extra_floor:
        decisions.append({"field": "future_floor", "value": "columns and footings sized for one more floor", "source": "user",
                          "reason": "Costs more now, avoids rebuilding the frame later. The extra floor still needs FSI and approval."})
    if brief.lift != "none" or cand["floors"] >= LIFT_FROM_FLOORS:
        must = cand["floors"] >= LIFT_FROM_FLOORS
        decisions.append({"field": "lift", "value": "lift" if must or brief.lift == "lift" else "lift shaft reserved", "source": "rule" if must else "user",
                          "reason": ("Required from 3 storeys. " if must else "") + "1.6 m core beside the stair on every floor; machine-room-less lift, approvals separate."})
    if brief.two_wheelers:
        decisions.append({"field": "two_wheelers", "value": f"{brief.two_wheelers} in the front open space", "source": "user",
                          "reason": "Scooters and bikes park in the open front setback (about 1 × 2 m each), so they don't use built-up area."})
    if cand["layout"]["dropped"]:
        decisions.append({"field": "dropped_rooms", "value": ", ".join(display(d) for d in cand["layout"]["dropped"]), "source": "generator",
                          "reason": "These optional rooms didn't fit at code-minimum sizes."})
    if engines:  # skipped while scoring candidates; run for the chosen design
        run_engines(twin, brief, st, boq)
    else:
        twin.mep_routes = {}
    refresh_checks(twin, brief, cand)  # after the services are routed: the coordination pass reads them
    twin.metadata["decisions"] = decisions
    return decisions


def refresh_checks(twin: HouseTwin, brief: Brief, cand: Dict[str, Any]) -> None:
    """Rule results against the twin's geometry. Run again when the frame is designed (stair headroom needs it)."""
    from backend.app.services import requirements
    if twin.geometry is None:
        return
    twin.geometry.stairs = geometry.stairs(cand["layout"]["rooms"], cand["rules"], twin.structural_design or None)
    pk = requirements.parking(brief, cand, twin) if brief.parking == "car" else None
    from backend.app.services import coordination
    twin.checks = checks.evaluate(twin.geometry, cand["rules"], brief, generator.built_up_m2(cand["layout"]), pk)
    twin.checks += coordination.evaluate(twin, brief)
    twin.metadata["evaluation"] = {"revision": twin.geometry.revision, "rules_version": twin.geometry.rules_version,
                                   "basis": basis(twin), "summary": checks.summary(twin.checks)}


def basis(twin: HouseTwin) -> str:
    """Fingerprint of everything a review signs off: site facts, geometry, the rule version, any professional overrides
    and the rule results themselves. Any change to one of them makes the review stale."""
    import hashlib
    g = twin.geometry
    if g is None:
        return ""
    payload = {"geometry": g.model_dump(exclude={"revision"}), "checks": [c.model_dump() for c in twin.checks],
               "overrides": (twin.metadata.get("brief") or {}).get("overrides") or {}}
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def run_engines(twin: HouseTwin, brief: Brief, st: Dict[str, Any], boq: Dict[str, Any]) -> None:
    """Brief models 4-11 on the finished layout, plus proactive suggestions (the orchestrator's 'tasks the user didn't ask for')."""
    twin.climate = climate.analyse(twin)
    twin.sound = acoustics.analyse(twin)
    twin.paint = finishes.paint(twin, st["palette"])
    twin.materials = finishes.materials_report(twin, brief, st["materials"]["floor"])
    twin.furniture = furniture.analyse(twin, brief)
    twin.mep_routes = mep_routes.analyse(twin)
    height = sum(f.floor_height_ft for f in twin.floors) * FT
    twin.land = land.analyse(brief, twin.plot.plot_area_sqft * SQFT, height)
    if twin.furniture.get("kitchen_triangle_ft") is not None:
        twin.metadata["kitchen_triangle_perimeter_ft"] = twin.furniture["kitchen_triangle_ft"]
    sug = climate.suggestions(twin.climate) + acoustics.suggestions(twin.sound)
    tiers = boq["tiers"]
    exp = tiers[brief.tier]["expected"]["total"]
    if exp > brief.budget_inr:
        cheaper = [t for t in ("economy", "standard") if t != brief.tier and tiers[t]["expected"]["total"] <= brief.budget_inr]
        if cheaper:
            t = cheaper[-1]
            sug.append({"kind": "budget", "title": f"Switch to {t} finishes to fit the budget",
                        "detail": f"Expected cost {inr(exp)} is over your {inr(brief.budget_inr)}. {t.title()} finishes bring it to {inr(tiers[t]['expected']['total'])}.",
                        "auto_applied": False})
        else:
            sug.append({"kind": "budget", "title": "Over budget at every finish level",
                        "detail": f"Even economy finishes cost about {inr(tiers['economy']['expected']['total'])}. Consider one floor less, or phase the top floor.",
                        "auto_applied": False})
    for w in twin.materials.get("warnings", []):
        sug.append({"kind": "material", "title": "Material warning", "detail": w, "auto_applied": False})
    misfit = [n for n, r in twin.furniture["rooms"].items() if "bed" in r.get("did_not_fit", [])]
    if misfit:
        sug.append({"kind": "furniture", "title": "Tight bedroom", "detail": f"A bed with walking space doesn't fit in {', '.join(misfit)}: make it bigger in the viewer.",
                    "auto_applied": False})
    twin.suggestions = sug
