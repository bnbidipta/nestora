"""
MEP layout (diagrammatic): fixtures per room, pipe and wiring runs that follow walls, and the site services.
- Drainage: soil/waste stacks where wet rooms cluster; each WC, basin, floor trap and sink drains along the walls to its
  stack (110 mm soil at 1:60, 75 mm waste at 1:80); stacks fall to inspection chambers outside the house, which run
  to the municipal sewer at the road.
- Water: underground sump at the road side, pumped up the stair shaft to the overhead tank on the roof; 25 mm
  down-take, 20 mm branches to every tap, 15 mm hot lines from each bathroom geyser.
- Electrical: meter at the boundary, distribution board by the entrance, a circuit to each room's switchboard
  beside its door, then lights, fans, sockets and AC points per room type (IS 732 / NBC Part 8 practice, unverified).
Plan feet, x along the road, y from the front of the building.
- Heights: every fixture and run carries a height above its floor (z_ft), so the 3D view can show pipes under the floor,
  water lines in the walls and wiring in the ceiling. Heights are common Indian practice, not code values.
- Rules applied are listed in "rules" with their source; those marked verified=false still need checking against the
  standard's text before this drawing is used for construction.
ponytail: routes are wall-following polylines, not a clash-checked services drawing; shows intent, not shop drawings.
"""
import math
from typing import Any, Dict, List, Optional, Tuple

from backend.app.models.twin import HouseTwin, Room
from backend.app.services import pack

FT = 0.3048

P = Tuple[float, float]
WET = ("toilet", "kitchen", "laundry", "utility")
FAN_ROOMS = ("living", "lounge", "dining", "bedroom", "bedroom_master", "bedroom_elder", "study", "help", "gym")
AC_ROOMS = ("bedroom", "bedroom_master", "bedroom_elder", "living", "lounge", "gym")
EXHAUST_ROOMS = ("toilet", "kitchen", "kitchen_work", "laundry", "utility")  # an architect's legend: 1 light + 1 exhaust fan
BIG_ROOM_SQFT = 250  # above this: 2 lights + 2 fans (the legend's "living & lobby")
IN = 0.6  # services run this far inside the walls (ft)

# height above the floor (ft) of each fixture and run, from the pack's services.heights_ft (common Indian practice,
# not code values); sanitary fixtures are standard sizes. None = at the ceiling
_H = pack.services()["heights_ft"]
Z = {"switchboard": _H["switchboard"], "socket": _H["socket"], "ac": _H["ac"], "geyser": _H["geyser"], "wc": 1.3, "basin": 2.7,
     "sink": 3.0, "floor_trap": 0.0, "light": None, "fan": None}
TAP_Z = {"shower": 3.5, "sink": 3.4, "RO": 4.0, "washing machine": 3.0}
Z_WATER, Z_DRAIN, Z_SOCKET_RUN = _H["water_run"], _H["drain_run"], _H["socket"]  # water in the wall; drains in the sunk floor
CEILING_GAP = _H["ceiling_gap"]  # wiring runs this far below the floor above (slab / false-ceiling zone)
# load per point (W) for circuit grouping; kitchen 16 A sockets are separate power circuits
LOAD_W = {"light": 60, "fan": 60, "socket": 100, "exhaust": 40}
LPCD = 150  # NBC 2016 Part 9: 150-200 l/head/day for houses (135 allowed for MIG/LIG/EWS)
TANKS = (500, 750, 1000, 1500, 2000, 3000, 5000, 7500, 10000)

EXTRA_RULES = [
    ("plumbing", "No sewer at the road: septic tank sized by users and cleaning interval, with a soak pit", "IS 2470 (Part 1):1985 Appendix A Tables 5-6, cl. 3.4.10", True),
    ("structure", "Drains crossing a beam: sleeve at most a third of the beam depth, near mid-depth, or reroute", "IS 456 practice; structural engineer to approve", False),
    ("electrical", "A distribution board on every floor, fed from the main board", "Common practice (NBC Part 8)", False),
    ("electrical", "Lightning protection when the weighted risk index exceeds 1e-5", "IS 2309:1989 (NBC Part 8 Sec 2)", False),
]
RULES = [
    ("electrical", "Lighting circuits: at most 10 points of lights, fans and 6 A sockets, at most 800 W, 1.5 mm² copper", "NBC Part 8 Sec 2 (2005 text; check 2016)", False),
    ("electrical", "Kitchen 16 A sockets on separate power circuits, at most 2 per circuit, 2.5 mm² copper, 16 A MCB", "Common practice", False),
    ("electrical", "AC, geyser and pump each on a dedicated circuit", "Common practice", False),
    ("electrical", "30 mA RCCB on the incomer; two earth electrodes", "IS 3043 / CEA safety regulations (unverified)", False),
    ("electrical", "Electrical lines kept at least 350 mm from water lines", "Common practice", False),
    ("plumbing", f"Water demand {LPCD} l/person/day; one day's storage in the overhead tank and one in the sump", "NBC 2016 Part 9 Sec 1 (150-200 lphd)", False),
    ("plumbing", "Two-pipe system: WCs to a soil stack (110 mm, 1:60); baths and kitchen to waste via gully traps (75 mm, 1:80)", "IS 1742 / IS 5329", False),
    ("plumbing", "Inspection chamber at every change of direction of the drain, and at each end outside the house", "IS 1742:1983", True),
    ("plumbing", "Gully trap within 6 m of an inspection chamber", "IS 1742:1983", True),
    ("plumbing", "Every stack carried up above the roof as a vent", "IS 5329 (height unverified)", False),
    ("plumbing", "Rainwater harvesting on plots of 500 m² and more; otherwise roof water to the storm drain", "DCPR 2034 (Mumbai)", False),
]


# IS 2470 (Part 1):1985 Appendix A, Table 5 (up to 20 users) and Table 6 (50 users), tanks cleaned every 2 years:
# users -> length, breadth, liquid depth (m). Sized for WC discharge only (Table 5 note 1), as in the two-pipe system.
SEPTIC = ((5, 1.5, 0.75, 1.05), (10, 2.0, 0.9, 1.40), (15, 2.0, 0.9, 2.00), (20, 2.3, 1.1, 1.80), (50, 5.0, 2.0, 1.24))
FLASH_DENSITY = 3.0  # lightning flashes per km2 per year for coastal Maharashtra (approximate; unverified)


def _septic(users: int) -> Dict[str, Any]:
    n, l, b, d = next((row for row in SEPTIC if users <= row[0]), SEPTIC[-1])
    return {"users": users, "length_m": l, "breadth_m": b, "liquid_depth_m": d, "freeboard_m": 0.3,
            "soak_pit_dia_m": 1.2 if users <= 10 else 1.5, "soak_pit_depth_m": 1.5 if users <= 10 else 2.0,
            "vent": "50 mm vent pipe with mosquito mesh, 2 m above the roof (tank within 20 m of the house), or joined to the soil vent",
            "why": f"{users} users: {l} × {b} m, {d} m liquid depth plus 0.3 m free board, cleaned every 2 years; WC waste only "
                   "(IS 2470 Part 1:1985 Appendix A, cl. 3.4.10 for the vent). Kitchen and bath water go to the soak pit; "
                   "soak pit sized by common practice, confirm with a percolation test."}


def _lightning(w_ft: float, d_ft: float, h_ft: float) -> Dict[str, Any]:
    """IS 2309:1989 risk index (the method NBC Part 8 refers to): yearly strike probability P = Ng x Ac x 1e-6, weighted
    by use, construction, contents, surroundings and terrain; protection when the result exceeds 1e-5.
    Weights for an RCC-framed house among similar buildings on flat ground; recalled from the standard, unverified."""
    L, Wm, H = d_ft * FT, w_ft * FT, h_ft * FT
    ac = L * Wm + 2 * L * H + 2 * Wm * H + math.pi * H * H  # collection area, m2
    p = FLASH_DENSITY * ac * 1e-6
    weights = {"use (dwelling)": 0.3, "construction (RCC, non-metal roof)": 0.4, "contents (domestic)": 0.3,
               "surroundings (among similar buildings)": 0.4, "terrain (flat)": 0.3}
    risk = p * math.prod(weights.values())
    need = risk > 1e-5
    return {"collection_area_m2": round(ac), "strike_probability": p, "risk": risk, "required": need, "weights": weights,
            "why": (f"Strike probability {p:.1e} a year; weighted risk {risk:.1e} against the 1e-5 limit, so a lightning protection "
                    + ("system is advised." if need else "system is not required; surge protection at the main board is still advised.")
                    + " IS 2309 risk index; flash density and weights approximate.")}


def _beam_crossings(path: List[List[float]], xs: List[float], ys: List[float]) -> List[List[float]]:
    """Points where a run crosses a beam line of the column grid (beams join the columns along each grid line)."""
    out = []
    for (x0, y0), (x1, y1) in zip(path, path[1:]):
        for x in xs:
            if min(x0, x1) < x - 0.3 and max(x0, x1) > x + 0.3 and abs(y1 - y0) < 1e-6:
                out.append([round(x, 2), round(y0, 2)])
        for y in ys:
            if min(y0, y1) < y - 0.3 and max(y0, y1) > y + 0.3 and abs(x1 - x0) < 1e-6:
                out.append([round(x0, 2), round(y, 2)])
    return out


def _tank(litres: float) -> int:
    return next((t for t in TANKS if t >= litres), int(math.ceil(litres / 1000) * 1000))


def _circuits(floors: Dict[int, Any], svc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Points grouped into circuits by the NBC limits; dedicated circuits for heavy loads."""
    out: List[Dict[str, Any]] = []

    def add(kind, pts, w, mm2, mcb):
        out.append({"id": f"C{len(out) + 1}", "kind": kind, "points": pts, "load_w": w, "wire_mm2": mm2, "mcb_a": mcb})
    for fno, fl in sorted(floors.items()):
        cur, load = [], 0
        for x in fl["fixtures"]:
            k = x["kind"]
            if k in ("light", "fan", "exhaust") or (k == "socket" and not x.get("power")):
                w = LOAD_W[k]
                if len(cur) >= svc["lighting_circuit_points"] or load + w > svc["lighting_circuit_w"]:
                    add("lighting", cur, load, 1.5, 10)
                    cur, load = [], 0
                cur.append({"floor": fno, "room": x["room"], "kind": k})
                load += w
                x["circuit"] = f"C{len(out) + 1}"
        if cur:
            add("lighting", cur, load, 1.5, 10)
        power = [x for x in fl["fixtures"] if x["kind"] == "socket" and x.get("power")]
        per = int(svc["power_sockets_per_circuit"])
        for i in range(0, len(power), per):
            for x in power[i:i + per]:
                x["circuit"] = f"C{len(out) + 1}"
            add("power", [{"floor": fno, "room": x["room"], "kind": "16 A socket"} for x in power[i:i + per]], 1500 * len(power[i:i + per]), 2.5, 16)
        for x in fl["fixtures"]:
            if x["kind"] in ("ac", "geyser"):
                x["circuit"] = f"C{len(out) + 1}"
                add(x["kind"], [{"floor": fno, "room": x["room"], "kind": "AC" if x["kind"] == "ac" else "geyser"}],
                    1800 if x["kind"] == "ac" else 2000, 4.0 if x["kind"] == "ac" else 2.5, 20 if x["kind"] == "ac" else 16)
    add("pump", [{"floor": 0, "room": "sump", "kind": "pump"}], 750, 2.5, 16)
    return out


def _r(p: P) -> List[float]:
    return [round(p[0], 2), round(p[1], 2)]


def _wall_point(r: Room, side: str, t: float) -> P:
    """Point just inside wall `side` of room r, t in 0..1 along it."""
    x0, y0, x1, y1 = r.x + IN, r.y + IN, r.x + r.length_ft - IN, r.y + r.width_ft - IN
    return {"front": (x0 + (x1 - x0) * t, y0), "rear": (x0 + (x1 - x0) * t, y1),
            "left": (x0, y0 + (y1 - y0) * t), "right": (x1, y0 + (y1 - y0) * t)}[side]


def _nearest_side(r: Room, p: P) -> str:
    d = {"front": abs(p[1] - r.y), "rear": abs(r.y + r.width_ft - p[1]), "left": abs(p[0] - r.x), "right": abs(r.x + r.length_ft - p[0])}
    return min(d, key=d.get)


def _route(a: P, b: P, horizontal_first: bool) -> List[List[float]]:
    mid = (b[0], a[1]) if horizontal_first else (a[0], b[1])
    return [_r(a), _r(mid), _r(b)]


def _along_wall(r: Room, a: P, b: P) -> List[List[float]]:
    """From a fixture to b: first to the nearest wall, then along that wall's line, then across to b."""
    side = _nearest_side(r, a)
    w = (a[0], r.y + IN) if side == "front" else (a[0], r.y + r.width_ft - IN) if side == "rear" else \
        (r.x + IN, a[1]) if side == "left" else (r.x + r.length_ft - IN, a[1])
    along_x = side in ("front", "rear")
    rest = _route(w, b, horizontal_first=along_x)
    return [_r(a)] + rest


def _door_side(twin: HouseTwin, r: Room) -> str:
    f = (twin.furniture or {}).get("rooms", {}).get(r.name, {}) if isinstance(twin.furniture, dict) else {}
    return f.get("door_wall") or "front"


def _fixtures(twin: HouseTwin, r: Room) -> List[Dict[str, Any]]:
    t = r.type or ""
    out: List[Dict[str, Any]] = []
    def add(kind, p, label=None):
        z = TAP_Z.get(label, 3.0) if kind == "tap" else Z.get(kind)
        out.append({"kind": kind, "x": round(p[0], 2), "y": round(p[1], 2), "room": r.name, "label": label, "z_ft": z})
    cx, cy = r.x + r.length_ft / 2, r.y + r.width_ft / 2
    if t == "toilet":
        add("wc", _wall_point(r, "rear", 0.25))
        add("basin", _wall_point(r, "left", 0.7))
        add("floor_trap", (cx + 0.4, cy - 0.4))
        add("tap", _wall_point(r, "right", 0.6), "shower")
        add("geyser", _wall_point(r, "right", 0.85))
    elif t == "kitchen":
        add("sink", _wall_point(r, "rear", 0.6))
        add("tap", _wall_point(r, "rear", 0.75), "sink")
        add("tap", _wall_point(r, "rear", 0.9), "RO")
        add("floor_trap", (cx, r.y + IN + 1.0))
    elif t in ("laundry", "utility"):
        add("tap", _wall_point(r, "rear", 0.3), "washing machine")
        add("floor_trap", (cx, cy))
    # electrical, every room except open/parking areas
    if t not in ("passage", "porch", "balcony", "deck", "courtyard", "void"):
        ds = _door_side(twin, r)
        sw = _wall_point(r, ds, 0.15)
        if t == "toilet":  # outside the bathroom door (IS 732 bathroom zones): just past the door wall
            k = IN + 0.6
            dx, dy = {"front": (0, -k), "rear": (0, k), "left": (-k, 0), "right": (k, 0)}[ds]
            sw = (sw[0] + dx, sw[1] + dy)
        add("switchboard", sw)
        big = r.length_ft * r.width_ft > BIG_ROOM_SQFT and t in FAN_ROOMS
        pts = [(cx - r.length_ft / 4, cy), (cx + r.length_ft / 4, cy)] if big else [(cx, cy)]
        if r.length_ft * r.width_ft > 25:
            for p in pts:
                add("light", p)
        if t in FAN_ROOMS:
            for p in pts:
                add("fan", (p[0] + min(1.5, r.length_ft / 8), p[1]))
        if t in EXHAUST_ROOMS:
            add("exhaust", _wall_point(r, "rear", 0.8))
        sockets = (0 if t == "toilet" else 1 if t in ("stair", "lift", "store", "puja", "entrance", "dress", "pantry", "mud") else
                   4 if t in ("kitchen", "kitchen_work") else 2 if r.length_ft * r.width_ft < 100 else 3)
        for i in range(sockets if t not in ("stair", "lift") else 0):
            side = ["left", "right", "rear", "front"][i % 4]
            add("socket", _wall_point(r, side, 0.5))
            if t in ("kitchen", "kitchen_work"):  # above the counter, 16 A
                out[-1].update(z_ft=_H["kitchen_socket"], power=True)
        if t in AC_ROOMS:
            add("ac", _wall_point(r, "rear", 0.5))
    elif t in ("passage", "balcony", "porch", "deck"):
        add("light", (cx, cy))
    return out


POINT_NAME = {"light": "Light point", "fan": "Fan point", "exhaust": "Exhaust fan", "socket": "Socket (6 A)", "socket_16": "Power socket (16 A)",
              "ac": "AC point (15 A)", "switchboard": "Switchboard", "geyser": "Geyser point (16 A)", "tap": "Water point",
              "wc": "WC", "basin": "Wash basin", "sink": "Sink", "floor_trap": "Floor drain"}


def points_schedule(floors: Dict[Any, Any]) -> Dict[str, Any]:
    """Electrical and plumbing points per room and in total, as on an architect's legend sheet."""
    from collections import Counter
    rooms: Dict[str, Counter] = {}
    for fl in floors.values():
        for x in fl["fixtures"]:
            k = "socket_16" if x["kind"] == "socket" and x.get("power") else x["kind"]
            rooms.setdefault(x["room"], Counter())[k] += 1
    total = sum(rooms.values(), Counter())
    return {"names": POINT_NAME, "rooms": {r: dict(c) for r, c in rooms.items()}, "total": dict(total)}


def analyse(twin: HouseTwin) -> Dict[str, Any]:
    svc = pack.services((twin.metadata or {}).get("city", "mumbai"))
    brief = (twin.metadata or {}).get("brief") or {}
    md = twin.metadata or {}
    W = float(md.get("envelope_width_ft") or 20)
    sb_front = float(md.get("setback_front_m") or 0) * 3.28084
    wet = [(f.floor_no, r) for f in twin.floors for r in f.rooms if (r.type or "") in WET]
    stacks: List[P] = []
    for _, r in sorted(wet, key=lambda x: x[0]):  # one stack per cluster within 8 ft, against the room's outer wall
        c = _wall_point(r, "rear", 0.1)
        if not any(math.dist(c, s) < 8 for s in stacks):
            stacks.append(c)
    stair = next((r for f in twin.floors for r in f.rooms if (r.type or "") == "stair"), None)
    oht: P = (stair.x + stair.length_ft / 2, stair.y + stair.width_ft / 2) if stair else (W / 2, float(md.get("envelope_depth_ft") or 30) / 2)
    ground = twin.floors[0].rooms if twin.floors else []
    entry = next((r for r in ground if (r.type or "") in ("entrance", "living", "porch")), None)
    db: P = _wall_point(entry, "front", 0.85) if entry else (1.0, 1.0)
    sump: P = (W - 3.0, -max(2.0, sb_front * 0.5))  # under the front open space, at the road side
    meter: P = (W - 0.5, -max(1.0, sb_front - 0.5))
    # inspection chamber just outside the nearest outer wall of each stack; the sewer runs round the outside to the road
    D = float(md.get("envelope_depth_ft") or 30)
    road_y = -max(2.5, sb_front)
    ics: List[P] = []
    sewer_runs: List[List[List[float]]] = []
    underground: List[List[List[float]]] = []
    for sx, sy in stacks:
        edge = min((sy, "front"), (D - sy, "rear"), (sx, "left"), (W - sx, "right"))[1]
        ic = {"front": (sx, -1.2), "rear": (sx, D + 1.2), "left": (-1.2, sy), "right": (W + 1.2, sy)}[edge]
        ics.append(ic)
        underground.append([_r((sx, sy)), _r(ic)])
        side_x = -1.2 if ic[0] < W / 2 else W + 1.2
        run = [ic] if edge in ("left", "right") else [ic, (side_x, ic[1])]
        sewer_runs.append([_r(p) for p in run + [(side_x if edge != "front" else ic[0], road_y)]])
    for run in sewer_runs:  # IS 1742: a chamber at every change of direction
        for q in run[1:-1]:
            if not any(math.dist(q, c) < 1.0 for c in ics):
                ics.append((q[0], q[1]))
    sewer = sewer_runs[0] if sewer_runs else []
    # gully traps: waste from kitchens, laundries and bath floor traps leaves through a gully trap at the outer wall
    # (two-pipe system); IS 1742 wants it within 6 m (19.7 ft) of an inspection chamber
    gullies: List[P] = []
    for fno, r in wet:
        if fno != min(f.floor_no for f in twin.floors) or (r.type or "") not in ("kitchen", "laundry", "utility", "toilet"):
            continue
        c = _wall_point(r, "rear", 0.5)
        edge = min((c[1], "front"), (D - c[1], "rear"), (c[0], "left"), (W - c[0], "right"))[1]
        g = {"front": (c[0], -0.8), "rear": (c[0], D + 0.8), "left": (-0.8, c[1]), "right": (W + 0.8, c[1])}[edge]
        if not any(math.dist(g, x) < 2 for x in gullies):
            gullies.append(g)
            if not any(math.dist(g, x) <= 19.7 for x in ics):
                ics.append((g[0], g[1] + (1.5 if edge in ("left", "right") else 0)))
    # rainwater: a downpipe at each corner of the roof
    roof_area_m2 = W * D / 10.764
    plot_m2 = float(twin.plot.plot_area_sqft or 0) / 10.764
    # a downpipe at each corner of each roof level (a floor's corners not covered by the floor above), down to the ground
    downpipes = []
    tops, base = [], 0.0
    for f in twin.floors:
        if f.rooms:
            tops.append((min(r.x for r in f.rooms), min(r.y for r in f.rooms), max(r.x + r.length_ft for r in f.rooms),
                         max(r.y + r.width_ft for r in f.rooms), base + f.floor_height_ft))
        base += f.floor_height_ft
    for i, (x0, y0, x1, y1, z) in enumerate(tops):
        for q in ((x0 + 0.3, y0 + 0.3), (x1 - 0.3, y0 + 0.3), (x0 + 0.3, y1 - 0.3), (x1 - 0.3, y1 - 0.3)):
            if not any(a0 <= q[0] <= a1 and b0 <= q[1] <= b1 for a0, b0, a1, b1, _ in tops[i + 1:]):
                # it drains onto the terrace below if there is one under it, else to the ground
                below = [zz for a0, b0, a1, b1, zz in tops[:i] if a0 <= q[0] <= a1 and b0 <= q[1] <= b1]
                downpipes.append({"at": _r(q), "top_ft": round(z, 1), "bottom_ft": round(max(below), 1) if below else 0.0})
    rwh = plot_m2 >= svc["rainwater_harvesting_plot_m2"]
    # storage
    people = max(1, int(twin.family.adults or 0) + int(twin.family.elders or 0) + int(getattr(twin.family, "toddlers", 0) or 0))
    lpcd, days = svc["water_lpcd"], svc["storage_days"]
    demand_l = people * lpcd
    floors: Dict[int, Any] = {}
    for f in twin.floors:
        fixtures, drains, water, conduits = [], [], [], []
        for r in f.rooms:
            fx = _fixtures(twin, r)
            fixtures += fx
            for x in fx:
                p = (x["x"], x["y"])
                if x["kind"] in ("wc", "basin", "floor_trap", "sink") and stacks:
                    s = min(stacks, key=lambda s: math.dist(p, s))
                    soil = x["kind"] == "wc"
                    drains.append({"room": r.name, "fixture": x["kind"], "kind": "soil" if soil else "waste", "dia_mm": 110 if soil else 75 if x["kind"] == "floor_trap" else 50,
                                   "slope": "1:60" if soil else "1:80", "path": _along_wall(r, p, s), "z_ft": Z_DRAIN, "z_from": x["z_ft"] or 0.0})
                if x["kind"] in ("tap", "wc", "basin", "geyser"):
                    water.append({"room": r.name, "fixture": x["kind"], "dia_mm": 15 if x["kind"] in ("basin", "geyser") else 20, "hot": False,
                                  "path": _along_wall(r, p, oht)[::-1], "z_ft": Z_WATER, "z_to": x["z_ft"] or Z_WATER})
                if x["kind"] == "geyser":
                    for y in fx:
                        if y["kind"] in ("tap", "basin"):
                            water.append({"room": r.name, "fixture": "hot", "dia_mm": 15, "hot": True, "path": _route(p, (y["x"], y["y"]), True),
                                          "z_ft": Z_WATER + 0.4, "z_from": x["z_ft"], "z_to": y["z_ft"]})
                ceil = f.floor_height_ft - CEILING_GAP
                if x["kind"] == "switchboard":
                    conduits.append({"room": r.name, "kind": "circuit", "path": _along_wall(r, p, db)[::-1], "z_ft": ceil, "z_from": Z["switchboard"], "z_to": Z["switchboard"]})
                elif x["kind"] in ("light", "fan", "socket", "ac"):
                    sbd = next((y for y in fx if y["kind"] == "switchboard"), None)
                    if sbd:
                        low = x["kind"] == "socket"
                        conduits.append({"room": r.name, "kind": "point", "path": _along_wall(r, p, (sbd["x"], sbd["y"])),
                                         "z_ft": Z_SOCKET_RUN if low else ceil, "z_from": x["z_ft"] if x["z_ft"] is not None else ceil, "z_to": Z["switchboard"]})
        floors[f.floor_no] = {"fixtures": fixtures, "drains": drains, "water": water, "conduits": conduits}
    circuits = _circuits(floors, svc)
    # drains under the floors cross the beams of the floor below wherever they cross a column grid line: each crossing
    # needs a sleeve cast into the beam (engineer to approve) or a reroute
    xs = sorted({c.x for c in twin.structure.columns}); ys = sorted({c.y for c in twin.structure.columns})
    clashes = []
    for fno, fl in floors.items():
        for d in fl["drains"]:
            for q in _beam_crossings(d["path"], xs, ys):
                clashes.append({"floor": fno, "at": q, "pipe": f'{d["dia_mm"]} mm {d["kind"]} from the {d["fixture"]} ({d["room"]})',
                                "fix": "sleeve through the beam, at most a third of its depth, near mid-depth; structural engineer to approve"})
    # a board on every floor, fed from the main board (with the load each one carries)
    boards = []
    for fno in sorted(floors):
        w = sum(c["load_w"] for c in circuits if c["points"] and c["points"][0]["floor"] == fno)
        if fno == min(floors):
            at = db
        else:
            st = next((r for f in twin.floors if f.floor_no == fno for r in f.rooms if (r.type or "") in ("stair", "passage", "lounge")), None)
            at = _wall_point(st, "front", 0.9) if st else db
        boards.append({"floor": fno, "main": fno == min(floors), "at": _r(at), "load_kw": round(w / 1000, 1),
                       "feed": None if fno == min(floors) else "sub-main from the main board, 6 mm² copper (practice)"})
    septic = None
    if not brief.get("sewer_available", True):  # no municipal sewer: septic tank and soak pit in the front open space
        septic = {**_septic(people), "at": _r((min(W - 4.0, sump[0] - 9.0), sump[1])), "soak_pit_at": _r((min(W - 4.0, sump[0] - 9.0) - 7.0, sump[1]))}
    lightning = _lightning(W, D, sum(f.floor_height_ft for f in twin.floors) + 3.5)
    for fl in floors.values():  # each point's circuit, for the drawing
        for x in fl["fixtures"]:
            x.setdefault("circuit", None)
    roof_ft = sum(f.floor_height_ft for f in twin.floors)
    ac_kw = sum(u.tonnage * 1.2 for u in twin.mep.ac_units)
    load_kw = round(twin.mep.electrical_points * 0.06 + ac_kw + 2.0, 1)  # points + AC + pump/geyser allowance
    return {"stacks": [_r(s) for s in stacks], "overhead_tank": _r(oht), "distribution_board": _r(db), "sump": _r(sump), "meter": _r(meter),
            "inspection_chambers": [_r(c) for c in ics], "sewer": sewer, "sewer_runs": sewer_runs, "underground": underground, "pump_line": [_r(sump), _r((oht[0], sump[1])), _r(oht)],
            "floors": floors, "connected_load_kw": load_kw, "points": points_schedule(floors),
            "circuits": circuits, "main_mcb_a": 32 if load_kw <= 7 else 40 if load_kw <= 9 else 63, "rccb_ma": svc["rccb_ma"], "earth_pits": svc["earth_pits"],
            "vents": [{"at": _r(s), "top_ft": round(roof_ft + 5.0, 1)} for s in stacks],
            "gully_traps": [_r(g) for g in gullies], "downpipes": downpipes,
            "rainwater": {"harvesting": rwh, "roof_m2": round(roof_area_m2, 1), "to": "harvesting pit" if rwh else "storm drain",
                          "why": f"Plot {plot_m2:.0f} m²: harvesting is {'required' if rwh else 'not required'} (DCPR 2034, 500 m² and more)"},
            "storage": {"people": people, "lpcd": lpcd, "demand_l_day": demand_l, "overhead_tank_l": _tank(demand_l * days), "sump_l": _tank(demand_l * days),
                        "why": f"{people} people × {lpcd} l/day = {demand_l} l; {days} day(s) each in the overhead tank and the sump"},
            "heights_ft": {"switchboard": Z["switchboard"], "socket": Z["socket"], "kitchen_socket": 3.6, "ac": Z["ac"], "geyser": Z["geyser"],
                           "water_run": Z_WATER, "drain_run": Z_DRAIN, "ceiling_gap": CEILING_GAP},
            "clashes": clashes, "boards": boards, "septic": septic, "lightning": lightning,
            "rules": [{"area": a, "rule": t, "source": src, "verified": v} for a, t, src, v in RULES + EXTRA_RULES], "main_water_mm": 25, "branch_water_mm": 20, "soil_mm": 110, "waste_mm": 75,
            "method": "Fixtures per room; drains, water and wiring run along walls to stacks, the overhead tank and the board. Diagrammatic, not shop drawings."}
