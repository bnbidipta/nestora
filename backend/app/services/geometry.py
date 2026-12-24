"""
Explicit geometry for a plan (HANDOFF PR 3): the site and its levels, spaces, walls with what lies on each side, doors
and windows placed on real walls, and stair flights. Metres, envelope frame (x from the left setback line, y from the
front setback line). Rooms stay rectangles. The plan solver's opens_to is only a hint: a door exists only where a wall
long enough to hold it separates the two spaces, and a window only where an outside wall has room for it.
"""
import math
from typing import Any, Dict, List, Optional, Tuple

from backend.app.models.twin import Feature, Geometry, Opening, SiteFacts, Space, Stair, StairFlight, Wall
from backend.app.services import generator, pack

FT = pack.FT
EPS = 1e-3
CIRC = ("passage", "lounge", "living", "dining", "entrance")
OPEN = ("porch", "balcony", "deck")
NO_WINDOW = ("stair", "lift", "store", "porch", "balcony", "passage", "puja", "courtyard", "void", "terrace", "dress", "pantry", "deck")
TERRACE_MIN = 1.2  # m: narrower than this a roof strip is a ledge, not a terrace
WET = ("toilet", "utility", "laundry")
DOOR_H, WIN_H, WIN_SILL = 2.1, 1.2, 0.9
VENT_W, VENT_H, VENT_SILL = 0.6, 0.6, 1.8
FRAME = 0.05     # door frame and stop: clear opening = leaf - FRAME
CORNER = 0.05    # openings keep this far from a wall's ends (a 50 mm reveal)
MARGIN = 1.2     # windows aim at 20% over the required area


def hab(rm: Dict[str, Any]) -> bool:
    return rm.get("hab", generator.TYPES.get(rm["type"], {}).get("hab", False)) or rm["type"] in ("kitchen", "kitchen_work")


def door_mm(rm: Dict[str, Any], brief, r: Dict[str, Any], entry_floor: int = 0) -> int:
    """Leaf width. Rooms on an elder's route get 1000 mm leaves (900 mm clear, the accessible-route minimum)."""
    t, i = rm["type"], rm["id"]
    elder = bool(brief.elders)
    if t in ("entrance", "living") and rm["floor"] == entry_floor:
        return max(r["door_main_mm"], 1050 if brief.elder_mobility_issue else 1000 if elder else 0)
    if elder and "elder" in i and t in ("toilet", "bedroom_elder"):
        return 1000
    if t == "toilet":
        return r["door_toilet_mm"]
    return r["door_habitable_mm"]


SUNKEN_M = 0.45  # three 150 mm risers


def sunken(brief) -> bool:
    """A sunken living room only where nobody needs a step-free home."""
    return bool(getattr(brief, "sunken_living", False)) and not getattr(brief, "elder_mobility_issue", False)


def site(brief, r: Dict[str, Any]) -> SiteFacts:
    W, D = brief.plot_width_ft * FT, brief.plot_depth_ft * FT
    L, R = r.get("setback_left_m", r["setback_side_m"]), r.get("setback_right_m", r["setback_side_m"])
    F, B = r["setback_front_m"], r["setback_rear_m"]
    frontage = ["front"] + ([r["corner"]] if r.get("corner") else [])
    plinth = 0.9 if brief.flood_prone else 0.45
    ground = brief.ground_level_m or 0.0
    nb = {e: "road" if e in frontage else brief.neighbours.get(e, "unknown") for e in ("front", "left", "right", "rear")}
    src = brief.sources or {}
    assumptions = list(r.get("band_assumptions", []))
    if not brief.surveyed:
        assumptions.append("Plot dimensions are from the family's brief, not a survey.")
    if brief.ground_level_m is None:
        assumptions.append("Plot ground is taken as level with the road.")
    assumptions.append(f"Plinth {plinth} m above ground (plinth policy, not a survey).")
    unknown = [e for e, v in nb.items() if v == "unknown"]
    if unknown:
        assumptions.append("Not known what lies beyond the " + ", ".join(unknown) + " boundary.")
    if brief.corner_plot and not brief.corner_side:
        assumptions.append("Corner plot: the second road is assumed on the right.")
    return SiteFacts(
        plot_m=[round(W, 3), round(D, 3)], boundary=[[-L, -F], [W - L, -F], [W - L, D - F], [-L, D - F]],
        setbacks_m={"front": F, "rear": B, "left": L, "right": R}, frontage=frontage, road_width_m=brief.road_width_m,
        corner=r.get("corner"), orientation=brief.facing, levels_m={"road": 0.0, "ground": ground, "floor0": ground + plinth},
        neighbours=nb, surveyed=brief.surveyed,
        sources={"plot": "site" if brief.surveyed else src.get("plot_width_ft", "default"), "road_width": src.get("road_width_m", "default"),
                 "gate": "site" if brief.gate_ft else "default", "levels": "site" if brief.ground_level_m is not None else "default",
                 "neighbours": "site" if brief.neighbours else "default"},
        assumptions=assumptions)


def _walls(f: int, rooms: List[Dict[str, Any]], env: Dict[str, float], s: SiteFacts, r: Dict[str, Any],
           outdoor=frozenset(), voids=frozenset()) -> List[Wall]:
    """Each room edge split where neighbours change; one wall per run with the same space on each side.
    outdoor: open-to-sky spaces (a courtyard and the voids above it) that a wall faces like the outside;
    voids: indoor double-height voids, whose edges are guarded openings, not walls."""
    lines: Dict[Tuple[bool, float], List[Tuple[float, float, str, int]]] = {}
    for rm in rooms:
        x0, y0, x1, y1 = rm["x"], rm["y"], rm["x"] + rm["w"], rm["y"] + rm["d"]
        for horiz, c, a, b, sign in ((True, y0, x0, x1, 1), (True, y1, x0, x1, -1), (False, x0, y0, y1, 1), (False, x1, y0, y1, -1)):
            lines.setdefault((horiz, round(c, 3)), []).append((a, b, rm["id"], sign))  # sign +1: room on the high side
    by_id = {rm["id"]: rm for rm in rooms}
    sb = s.setbacks_m
    out: List[Wall] = []
    for (horiz, c), segs in sorted(lines.items()):
        pts = sorted({round(v, 4) for a, b, _, _ in segs for v in (a, b)})
        runs: List[List[Any]] = []
        for p, q in zip(pts, pts[1:]):
            if q - p < EPS:
                continue
            m = (p + q) / 2
            lo = next((i for a, b, i, sg in segs if sg == -1 and a - EPS <= m <= b + EPS), None)
            hi = next((i for a, b, i, sg in segs if sg == 1 and a - EPS <= m <= b + EPS), None)
            if lo is None and hi is None:  # a gap between two rooms' edges on the same line
                continue
            if runs and runs[-1][2] == (lo, hi) and abs(runs[-1][1] - p) < EPS:
                runs[-1][1] = q
            else:
                runs.append([p, q, (lo, hi)])
        for p, q, (lo, hi) in runs:
            inner = [by_id[i] for i in (lo, hi) if i]
            outside = lo is None or hi is None
            faces = open_m = open_to = None
            if outside:
                rm = inner[0]
                faces = ("front" if lo is None else "rear") if horiz else ("left" if lo is None else "right")
                bound = {"front": c + sb["front"], "rear": env["depth_m"] + sb["rear"] - c,
                         "left": c + sb["left"], "right": env["width_m"] + sb["right"] - c}[faces]
                open_m, open_to = bound, "boundary"
                for o in rooms:  # own building on this floor in front of the wall
                    if o["id"] == rm["id"]:
                        continue
                    oa, ob = (o["x"], o["x"] + o["w"]) if horiz else (o["y"], o["y"] + o["d"])
                    if min(ob, q) - max(oa, p) < EPS:
                        continue
                    near, far = (o["y"], o["y"] + o["d"]) if horiz else (o["x"], o["x"] + o["w"])
                    dist = (c - far) if faces in ("front", "left") else (near - c)
                    if -EPS < dist < open_m:
                        open_m, open_to = max(dist, 0.0), o["id"]
                open_m = round(open_m, 3)
            kinds = {x["type"] for x in inner}
            kind = "wall"
            if outside and kinds & set(OPEN):
                kind = "open" if "porch" in kinds else "parapet"
            elif not outside and kinds <= set(OPEN):
                kind = "open"
            court = next((x for x in (lo, hi) if x in outdoor), None)
            if court and not outside:
                other = hi if lo == court else lo
                if other in outdoor:
                    kind = "open"
                else:  # an outside wall onto the courtyard: light and air across it
                    cr = by_id[court]
                    kind, faces, open_m, open_to, outside = "wall", "court", round(min(cr["w"], cr["d"]), 3), court, True
            elif outside and (lo in outdoor or hi in outdoor):
                kind = "open"  # the courtyard's own edge on the building line
            if not outside and any(x in voids for x in (lo, hi)) and {x["type"] for x in inner} & set(CIRC + ("stair",)):
                kind = "parapet"  # a guarded edge where a passage or lounge stops at the void (rooms keep a wall)
            th = 0.0 if kind in ("open", "parapet") else r["wall_ext_m"] if outside else r["wall_int_m"]
            a, b = (p, q)
            out.append(Wall(id=f"w{f}_{len(out)}", floor=f, x0=a if horiz else c, y0=c if horiz else a, x1=b if horiz else c,
                            y1=c if horiz else b, thickness_m=th, sides=[lo, hi], kind=kind, faces=faces, open_m=open_m, open_to=open_to))
    return out


def _snap(rm: Dict[str, Any]) -> Dict[str, Any]:
    """Room edges to the centimetre: layouts carry millimetre gaps that are not real open space."""
    x0, y0, x1, y1 = (round(v, 2) for v in (rm["x"], rm["y"], rm["x"] + rm["w"], rm["y"] + rm["d"]))
    return {**rm, "x": x0, "y": y0, "w": round(x1 - x0, 3), "d": round(y1 - y0, 3)}


def _length(w: Wall) -> float:
    return math.hypot(w.x1 - w.x0, w.y1 - w.y0)


def _free(w: Wall, ops: List[Opening], keep: float = CORNER) -> List[Tuple[float, float]]:
    """Stretches of the wall not taken by openings (with a 0.2 m pier between openings)."""
    L = _length(w)
    taken = sorted((o.offset_m - 0.2, o.offset_m + o.width_m + 0.2) for o in ops if o.wall == w.id)
    out, pos = [], keep
    for a, b in taken:
        if a > pos:
            out.append((pos, a))
        pos = max(pos, b)
    if L - keep > pos:
        out.append((pos, L - keep))
    return out


def _place(w: Wall, width: float, ops: List[Opening], centre: bool = False) -> Optional[Tuple[float, float]]:
    """(offset, width) in the largest free stretch; the width shrinks to fit. None when under 0.6 m is left."""
    free = sorted(_free(w, ops), key=lambda ab: ab[1] - ab[0], reverse=True)
    if not free:
        return None
    a, b = free[0]
    wd = min(width, b - a)
    if wd < 0.6 - EPS:
        return None
    return (round(a + (b - a - wd) / 2 if centre else a, 3), round(wd, 3))


def _door_target(rm: Dict[str, Any], nbrs: Dict[str, List[Wall]], by_id: Dict[str, Dict[str, Any]],
                 connected=frozenset(), leaf: float = 0.0) -> Optional[str]:
    t, i = rm["type"], rm["id"]
    owner = i.replace("toilet_", "bedroom_") if t == "toilet" else None
    prefs = []
    if t == "toilet":
        prefs = [lambda o: o["id"] == owner, lambda o: o["type"] in CIRC, lambda o: o["type"].startswith("bedroom")]
    elif t in ("utility", "laundry"):
        prefs = [lambda o: o["type"] == "kitchen", lambda o: o["type"] in CIRC]
    elif t == "balcony":
        prefs = [lambda o: o["type"].startswith("bedroom"), lambda o: o["type"] in CIRC]
    elif t == "store":
        prefs = [lambda o: o["type"] in CIRC, lambda o: o["type"] == "kitchen"]
    else:
        prefs = [lambda o: o["type"] in CIRC]
    for pred in prefs:
        ok = [o for o in nbrs if pred(by_id[o])]
        if ok:
            return max(ok, key=lambda o: (o in connected or by_id[o]["type"] not in CIRC,
                                          max(_length(w) for w in nbrs[o]) >= leaf + 2 * CORNER, max(_length(w) for w in nbrs[o])))
    return None


def build(brief, cand: Dict[str, Any], structural: Optional[Dict[str, Any]] = None, revision: int = 0) -> Geometry:
    r = cand.get("rules") or pack.for_brief(brief)
    env = cand.get("envelope") or pack.envelope(brief.plot_width_ft * FT, brief.plot_depth_ft * FT, r)
    s = site(brief, r)
    dh, win_sill = r.get("door_h_m", DOOR_H), r.get("win_sill_m", WIN_SILL)  # tall openings: 9 ft heads (pack.for_brief)
    win_h = r.get("win_head_m", WIN_SILL + WIN_H) - win_sill
    rooms = [_snap(rm) for rm in cand["layout"]["rooms"]]
    stilt = bool(cand["layout"].get("stilt"))
    floors = sorted({rm["floor"] for rm in rooms})
    lowest = floors[0] if floors else 0
    entry_floor = lowest + (1 if stilt and len(floors) > 1 else 0)
    spaces = [Space(id=rm["id"], type=rm["type"], floor=rm["floor"], x=rm["x"], y=rm["y"], w=rm["w"], d=rm["d"],
                    level_m=round(s.levels_m["ground"] if rm["type"] == "porch" or (stilt and rm["floor"] == lowest)
                                  else s.levels_m["floor0"] + (rm["floor"] - lowest) * pack.floor_h(r), 3)) for rm in rooms]
    if sunken(brief):  # the entry-floor living room three risers down; its doors get steps (drawn by the section)
        for sp in spaces:
            if sp.type == "living" and sp.floor == entry_floor:
                sp.level_m = round(sp.level_m - SUNKEN_M, 3)
    walls: List[Wall] = []
    ops: List[Opening] = []
    by_id = {rm["id"]: rm for rm in rooms}
    mode = (cand["layout"].get("concept") or {}).get("mode")
    outdoor = frozenset(rm["id"] for rm in rooms if rm["type"] == "courtyard" or (rm["type"] == "void" and mode == "courtyard"))
    voids = frozenset(rm["id"] for rm in rooms if rm["type"] == "void" and rm["id"] not in outdoor)
    for f in floors:
        fr = [rm for rm in rooms if rm["floor"] == f]
        fw = _walls(f, fr, env, s, r, outdoor, voids)
        walls += fw
        pair: Dict[str, Dict[str, List[Wall]]] = {rm["id"]: {} for rm in fr}  # room -> neighbour -> shared walls
        for w in fw:
            a, b = w.sides
            if a and b:
                pair[a].setdefault(b, []).append(w)
                pair[b].setdefault(a, []).append(w)
        linked = set()

        def add(kind, w, width, a, b, swing=None, hint=False, threshold=0, centre=False):
            pl = _place(w, width, ops, centre)
            if not pl:
                return False
            off, wd = pl
            clear = wd - FRAME if kind == "door" else wd
            ops.append(Opening(id=f"o{len(ops)}", kind=kind, floor=f, wall=w.id, offset_m=off, width_m=wd, height_m=dh,
                               clear_width_m=round(clear, 3), connects=[a, b], swing_into=swing, threshold_mm=threshold, from_hint=hint))
            linked.add(frozenset((a, b)))
            return True

        def longest(a, b):
            return max(pair[a][b], key=_length)

        # circulation spaces, the stair and the lift open into each other
        for a in sorted(pair):
            for b in sorted(pair[a]):
                ta, tb = by_id[a]["type"], by_id[b]["type"]
                if a < b and frozenset((a, b)) not in linked and ta in CIRC + ("stair",) and tb in CIRC + ("stair",):
                    add("archway", longest(a, b), 1.2, a, b, centre=True)
        for lift in (rm for rm in fr if rm["type"] == "lift"):
            nb = [o for o in pair[lift["id"]] if by_id[o]["type"] in CIRC]
            if nb:
                o = max(nb, key=lambda o: _length(longest(lift["id"], o)))
                add("door", longest(lift["id"], o), 0.9, lift["id"], o)
        # entry from the street: a front door on the lowest floor, and doors from the open porch (also how stilt parking enters)
        entry_leaf = max(r["door_main_mm"], 1050 if brief.elder_mobility_issue else 1000 if brief.elders else 0) / 1000
        if f == lowest:
            main = sorted((rm for rm in fr if rm["type"] in ("entrance", "living")), key=lambda x: x["type"] != "entrance")
            for rm in main:
                fronts = [w for w in fw if w.faces == "front" and rm["id"] in w.sides and w.kind == "wall"]
                if fronts and add("door", max(fronts, key=_length), entry_leaf, rm["id"], None, swing=rm["id"], threshold=12):
                    break
            for rm in (x for x in fr if x["type"] == "mud"):  # the mud room is the back door: garden, farm, service
                leaf = r["door_main_mm"] / 1000  # an outside door: main-door width (checks.door.width)
                outer = [w for w in fw if w.kind == "wall" and rm["id"] in w.sides and None in w.sides and _length(w) >= leaf + 2 * CORNER]
                outer.sort(key=lambda w: (w.faces != "front", _length(w)), reverse=True)
                for w in outer:
                    if add("door", w, leaf, rm["id"], None, swing=rm["id"], threshold=12):
                        break
        for porch in (rm for rm in fr if rm["type"] == "porch"):
            for o in sorted(pair.get(porch["id"], {})):
                fits = _length(longest(porch["id"], o)) >= entry_leaf + 2 * CORNER
                if by_id[o]["type"] in CIRC + ("stair",) and frozenset((o, porch["id"])) not in linked and (fits or o not in _linked_to_street(ops, f)):
                    leaf = entry_leaf if fits else max(r["door_habitable_mm"] / 1000, door_mm(by_id[o], brief, r, by_id[o]["floor"]) / 1000
                                                       if by_id[o]["type"] not in ("entrance", "living") else 0)
                    add("door", longest(porch["id"], o), leaf, o, porch["id"], swing=o, threshold=12)  # a side door
        # circulation already linked to the street (or, upstairs, to the stair): doors should open onto it
        connected, todo = set(), [x["id"] for x in fr if x["type"] == "stair"] + [o.connects[0] for o in ops
                                                                                 if o.floor == f and None in o.connects]
        todo += [o.connects[0] for o in ops if o.floor == f and any(by_id.get(x, {}).get("type") == "porch" for x in o.connects)]
        while todo:
            x = todo.pop()
            if x in connected:
                continue
            connected.add(x)
            todo += [y for o in ops if o.floor == f and o.kind == "archway" and x in o.connects for y in o.connects if y]
        # every other room: one door, to the room the solver said it opens onto when a wall allows, else by type
        for rm in sorted(fr, key=lambda x: x["id"]):
            if rm["type"] in CIRC + ("stair", "lift", "porch", "void"):
                continue
            if rm["type"] == "courtyard":  # a glazed door from the living or dining room
                nb = [o for o in pair[rm["id"]] if by_id[o]["type"] in ("living", "dining", "lounge", "passage")]
                if nb:
                    o = max(nb, key=lambda o: _length(longest(rm["id"], o)))
                    add("door", longest(rm["id"], o), 1.2, o, rm["id"], swing=o, threshold=12)
                continue
            nb = {o: ws for o, ws in pair[rm["id"]].items() if by_id[o]["type"] not in ("porch", "stair", "lift")}
            hint = rm.get("opens_to")
            leaf = door_mm(rm, brief, r, entry_floor) / 1000
            tgt = hint if hint in nb and max(_length(w) for w in nb[hint]) >= leaf + 2 * CORNER else _door_target(rm, nb, by_id, connected, leaf)
            if tgt is None:
                continue
            if rm["type"] == "kitchen" and getattr(brief, "kitchen", "closed") == "open" and by_id[tgt]["type"] in ("living", "dining"):
                add("archway", longest(rm["id"], tgt), 1.5, rm["id"], tgt, hint=tgt == hint, centre=True)  # an open kitchen
                continue
            swing = rm["id"] if rm["type"] not in ("toilet", "balcony") else (tgt if rm["type"] == "toilet" and "elder" in rm["id"] else rm["id"])
            add("door", longest(rm["id"], tgt), leaf, rm["id"], tgt, swing=swing, hint=tgt == hint,
                threshold=12 if rm["type"] in WET + ("balcony",) else 0)
        # windows: habitable rooms and kitchens sized to the required area, wet rooms a ventilator
        for rm in fr:
            if rm["type"] in NO_WINDOW:
                continue
            outer = sorted((w for w in fw if w.kind == "wall" and rm["id"] in w.sides and (None in w.sides or w.faces == "court")),
                           key=lambda w: (w.faces in s.frontage or w.open_to == "boundary" or w.open_m >= r["court_min_m"], _length(w)),
                           reverse=True)
            if hab(rm):
                need = rm["w"] * rm["d"] * r["window_ratio"] * MARGIN
                for w in outer:
                    if need <= EPS:
                        break
                    pl = _place(w, max(need / win_h, 0.6), ops, centre=True)  # never under the smallest window
                    if pl:
                        ops.append(Opening(id=f"o{len(ops)}", kind="window", floor=f, wall=w.id, offset_m=pl[0], width_m=pl[1],
                                           height_m=win_h, sill_m=win_sill, clear_width_m=pl[1], connects=[rm["id"], None]))
                        need -= pl[1] * win_h
                for w in (w for w in outer if w.faces == "court" and not any(o.wall == w.id for o in ops)):
                    pl = _place(w, 0.9, ops, centre=True)  # every room beside the courtyard looks into it
                    if pl:
                        ops.append(Opening(id=f"o{len(ops)}", kind="window", floor=f, wall=w.id, offset_m=pl[0], width_m=pl[1],
                                           height_m=win_h, sill_m=win_sill, clear_width_m=pl[1], connects=[rm["id"], None]))
            elif rm["type"] in WET and outer and (outer[0].faces in s.frontage or outer[0].open_to == "boundary"
                                                  or outer[0].open_m >= r["court_min_m"]):  # never into a slot between walls
                pl = _place(outer[0], VENT_W, ops, centre=True)
                if pl:
                    ops.append(Opening(id=f"o{len(ops)}", kind="vent", floor=f, wall=outer[0].id, offset_m=pl[0], width_m=pl[1],
                                       height_m=VENT_H, sill_m=VENT_SILL, clear_width_m=pl[1], connects=[rm["id"], None]))
    terraces(rooms, floors, spaces, walls, ops, s, dh)
    geo = Geometry(revision=revision, rules_version=r.get("rules_version", ""), site=s, spaces=spaces, walls=walls, openings=ops,
                   stairs=stairs(rooms, r, structural), concept=(cand["layout"].get("concept") or {}).get("id"))
    geo.features = features(geo, rooms, outdoor, voids)
    return geo


def avoid_columns(geo: Geometry, columns) -> int:
    """Slide each door and window along its wall so no column (x, y, half-size in m) stands in it; an opening with no
    clear stretch long enough stays put (the coordination pass reports it). Returns how many moved."""
    walls = {w.id: w for w in geo.walls}
    moved = 0
    for o in geo.openings:
        w = walls[o.wall]
        L = _length(w)
        if L < 1e-6:
            continue
        ux, uy = (w.x1 - w.x0) / L, (w.y1 - w.y0) / L
        blocks = []
        for cx, cy, half in columns:
            off = abs((cx - w.x0) * uy - (cy - w.y0) * ux)
            t = (cx - w.x0) * ux + (cy - w.y0) * uy
            if off <= half + 0.05 and -half < t < L + half:
                blocks.append((t - half - 0.02, t + half + 0.02))
        if not any(a < o.offset_m + o.width_m and b > o.offset_m for a, b in blocks):
            continue
        taken = sorted(blocks + [(x.offset_m - 0.2, x.offset_m + x.width_m + 0.2) for x in geo.openings if x.wall == o.wall and x is not o])
        free, pos = [], 0.0
        for a, b in taken:
            if a > pos:
                free.append((pos, a))
            pos = max(pos, b)
        if L > pos:
            free.append((pos, L))
        fits = [(a, b) for a, b in free if b - a >= o.width_m - 1e-6]
        if fits:
            a, b = min(fits, key=lambda ab: min(abs(ab[0] - o.offset_m), abs(ab[1] - o.width_m - o.offset_m)))
            o.offset_m = round(min(max(o.offset_m, a), b - o.width_m), 3)
            moved += 1
    return moved


def _along(w) -> Tuple[bool, float, float]:
    """(horizontal, start, direction) of a wall line: openings sit at start + direction * offset along it."""
    horiz = abs(w.y1 - w.y0) < 1e-6
    return horiz, (w.x0 if horiz else w.y0), math.copysign(1, (w.x1 - w.x0) if horiz else (w.y1 - w.y0))


def _centre(walls, o) -> float:
    _, s0, sg = _along(walls[o.wall])
    return s0 + sg * (o.offset_m + o.width_m / 2)


def _slide(geo: Geometry, walls, o, target: float) -> int:
    """Move one opening along its own wall toward a centre position, within free space; it keeps its size."""
    w = walls[o.wall]
    _, s0, sg = _along(w)
    want = (target - s0) * sg - o.width_m / 2
    fits = [(a, b) for a, b in _free(w, [x for x in geo.openings if x is not o]) if b - a >= o.width_m - EPS]
    if not fits:
        return 0
    a, b = min(fits, key=lambda ab: max(ab[0] - want, 0, want - (ab[1] - o.width_m)))
    new = round(min(max(want, a), b - o.width_m), 3)
    moved = abs(new - o.offset_m) > 0.01
    o.offset_m = new
    return int(moved)


def symmetric_front(geo: Geometry) -> int:
    """Symmetric front: on each floor the front windows slide toward evenly spaced bays across the front and the street
    door toward the middle. Each opening keeps its size and stays on its own wall in free space, so the rooms and the
    daylight they need are unchanged; where a wall has no room for the bay, the opening goes as close as it can.
    Returns how many openings moved."""
    walls = {w.id: w for w in geo.walls}
    front = [w for w in geo.walls if w.faces == "front" and w.kind == "wall"]
    n_moved = 0
    for f in sorted({w.floor for w in front}):
        fw = [w for w in front if w.floor == f]
        X0, X1 = min(min(w.x0, w.x1) for w in fw), max(max(w.x0, w.x1) for w in fw)
        ids = {w.id for w in fw}
        wins = sorted((o for o in geo.openings if o.wall in ids and o.kind == "window"), key=lambda o: _centre(walls, o))
        for i, o in enumerate(wins):
            n_moved += _slide(geo, walls, o, X0 + (i + 0.5) * (X1 - X0) / len(wins))
        door = next((o for o in geo.openings if o.wall in ids and o.kind == "door" and None in o.connects), None)
        if door:
            n_moved += _slide(geo, walls, door, (X0 + X1) / 2)
    return n_moved


ALIGN_M = 1.5  # an upper window within this of one below on the same face slides over it


def align_windows(geo: Geometry) -> int:
    """Windows stacked floor over floor, as an architect composes a facade: on every outside face, an upper-floor window
    whose centre is within ALIGN_M of a window on the floor below slides to sit over it (free wall space allowing).
    Sizes, walls and rooms are unchanged. Returns how many moved."""
    walls = {w.id: w for w in geo.walls}
    faced = lambda o: walls[o.wall].faces if o.wall in walls else None
    wins = [o for o in geo.openings if o.kind == "window" and faced(o)]
    n = 0
    for o in sorted(wins, key=lambda o: o.floor):
        below = [x for x in wins if x.floor == o.floor - 1 and faced(x) == faced(o)]
        if not below:
            continue
        c = _centre(walls, o)
        near = min(below, key=lambda x: abs(_centre(walls, x) - c))
        if 0.01 < abs(_centre(walls, near) - c) <= ALIGN_M:
            n += _slide(geo, walls, o, _centre(walls, near))
    return n


def _linked_to_street(ops: List[Opening], f: int) -> set:
    """Spaces on floor f already joined to the street by a front door and archways."""
    seen, todo = set(), [o.connects[0] for o in ops if o.floor == f and o.connects[1] is None]
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        todo += [y for o in ops if o.floor == f and o.kind == "archway" and x in o.connects for y in o.connects if y]
    return seen


def _bbox(rs):
    return (min(x["x"] for x in rs), min(x["y"] for x in rs), max(x["x"] + x["w"] for x in rs), max(x["y"] + x["d"] for x in rs))


def terraces(rooms, floors, spaces, walls, ops, s: SiteFacts, dh: float = DOOR_H) -> None:
    """Roof of a floor that the floor above leaves open, as a space: the biggest strip at least TERRACE_MIN deep, with a
    door from the room behind it (a lounge or passage first). A strip nobody can step onto stays a roof, not a terrace."""
    pref = ("lounge", "passage", "living", "dining", "study", "bedroom_master", "bedroom")
    for f in floors[1:]:
        lo, up = [x for x in rooms if x["floor"] == f - 1], [x for x in rooms if x["floor"] == f]
        if not lo or not up:
            continue
        (lx0, ly0, lx1, ly1), (ux0, uy0, ux1, uy1) = _bbox(lo), _bbox(up)
        strips = [("front", lx0, ly0, lx1, uy0), ("rear", lx0, uy1, lx1, ly1), ("left", lx0, uy0, ux0, uy1), ("right", ux1, uy0, lx1, uy1)]
        strips = [(side, x0, y0, x1 - x0, y1 - y0) for side, x0, y0, x1, y1 in strips if min(x1 - x0, y1 - y0) >= TERRACE_MIN - EPS]
        if not strips:
            continue
        side, x, y, w, d = max(strips, key=lambda t: t[3] * t[4])
        tid = f"terrace_{f}"
        spaces.append(Space(id=tid, type="terrace", floor=f, x=round(x, 3), y=round(y, 3), w=round(w, 3), d=round(d, 3),
                            level_m=next(sp.level_m for sp in spaces if sp.floor == f)))
        on = [wl for wl in walls if wl.floor == f and wl.faces == side and wl.kind == "wall"
              and next(i for i in wl.sides if i) in {x["id"] for x in up}]
        on.sort(key=lambda wl: (next((k for k, t in enumerate(pref) if t == next(sp.type for sp in spaces if sp.id == next(i for i in wl.sides if i))), 99),
                                -_length(wl)))
        for wl in on:
            room = next(i for i in wl.sides if i)
            pl = _place(wl, 0.9, ops)
            if pl and pl[1] >= 0.9 - EPS:  # a full door or none: a squeezed door would fail its width
                ops.append(Opening(id=f"o{len(ops)}", kind="door", floor=f, wall=wl.id, offset_m=pl[0], width_m=pl[1], height_m=dh,
                                   clear_width_m=round(pl[1] - FRAME, 3), connects=[room, tid], swing_into=room, threshold_mm=12))
                break


def features(geo: Geometry, rooms, outdoor, voids) -> List[Feature]:
    out = []
    walls = {w.id: w for w in geo.walls}

    def facing(ids):
        ops = [o for o in geo.openings if walls.get(o.wall) and (set(walls[o.wall].sides) & ids)]
        access = sorted({x for o in ops if o.kind == "door" for x in o.connects if x and x not in ids})
        sees = sorted({next(i for i in walls[o.wall].sides if i and i not in ids) for o in ops if o.kind in ("window", "vent")
                       if any(i and i not in ids for i in walls[o.wall].sides)}
                      | {x for w in geo.walls if w.kind == "parapet" and set(w.sides) & ids for x in w.sides if x and x not in ids})
        return [o.id for o in ops], access, sees
    court = next((x for x in rooms if x["type"] == "courtyard"), None)
    if court:
        ids = {court["id"]} | set(outdoor)
        o, a, se = facing(ids)
        out.append(Feature(id=court["id"], kind="courtyard", floors=sorted({x["floor"] for x in rooms if x["id"] in ids}),
                           x=court["x"], y=court["y"], w=court["w"], d=court["d"], area_m2=round(court["w"] * court["d"], 2),
                           open_to_sky=True, openings=o, access=a, sees=se))
    for v in (x for x in rooms if x["id"] in voids):
        below = next((x["id"] for x in rooms if x["floor"] == v["floor"] - 1 and x["x"] <= v["x"] + EPS and x["y"] <= v["y"] + EPS
                      and x["x"] + x["w"] >= v["x"] + v["w"] - EPS and x["y"] + x["d"] >= v["y"] + v["d"] - EPS), None)
        o, a, se = facing({v["id"]})
        out.append(Feature(id=v["id"], kind="void", floors=[v["floor"] - 1, v["floor"]], x=v["x"], y=v["y"], w=v["w"], d=v["d"],
                           area_m2=round(v["w"] * v["d"], 2), open_to_sky=False, openings=o, access=a,
                           sees=sorted(set(se) | ({below} if below else set()))))
    for t in (sp for sp in geo.spaces if sp.type == "terrace"):
        doors = [o for o in geo.openings if t.id in o.connects]
        out.append(Feature(id=t.id, kind="terrace", floors=[t.floor], x=t.x, y=t.y, w=t.w, d=t.d, area_m2=round(t.w * t.d, 2),
                           open_to_sky=True, openings=[o.id for o in doors],
                           access=sorted({x for o in doors for x in o.connects if x and x != t.id})))
    return out


def stairs(rooms: List[Dict[str, Any]], r: Dict[str, Any], structural: Optional[Dict[str, Any]] = None) -> List[Stair]:
    """Dog-leg flights in each stair box that has a stair above it. Landing and headroom stay None when not modelled."""
    h = pack.floor_h(r)
    out = []
    st = sorted((rm for rm in rooms if rm["type"] == "stair"), key=lambda x: x["floor"])
    for s in st:
        up = next((u for u in st if u["floor"] == s["floor"] + 1 and abs(u["x"] - s["x"]) < 0.1 and abs(u["y"] - s["y"]) < 0.1), None)
        if not up:
            continue
        axis = "y" if s["d"] >= s["w"] else "x"
        long_, short = max(s["w"], s["d"]), min(s["w"], s["d"])
        risers = -(-int(h * 1000) // int(r["stair_max_riser_mm"]))
        rise, tread = h * 1000 / risers, float(r["stair_min_tread_mm"])
        dogleg = short >= 2 * r["stair_min_width_m"] + 0.1 - EPS
        if dogleg:
            n1 = risers // 2
            flights = [StairFlight(risers=n, rise_mm=round(rise, 1), tread_mm=tread, width_m=round((short - 0.1) / 2, 3),
                                   run_m=round(n * tread / 1000, 3)) for n in (n1, risers - n1)]
        else:
            flights = [StairFlight(risers=risers, rise_mm=round(rise, 1), tread_mm=tread, width_m=round(short, 3), run_m=round(risers * tread / 1000, 3))]
        run = max(fl.run_m for fl in flights)
        landing = round(long_ - run, 3) if dogleg and long_ - run > -EPS else None
        head, note = headroom(s, axis, run, structural, pack.floor_h(r))
        out.append(Stair(id=f"stair_{s['floor']}_{s['floor'] + 1}", space=s["id"], from_floor=s["floor"], to_floor=s["floor"] + 1,
                         axis=axis, flights=flights, landing_depth_m=landing, headroom_m=head,
                         headroom_note=note or ("Flights do not fit the stair box." if landing is None and dogleg else "")))
    return out


def headroom(s: Dict[str, Any], axis: str, run: float, structural: Optional[Dict[str, Any]], h: float = pack.FLOOR_HEIGHT_M) -> Tuple[Optional[float], str]:
    """Least clear height over the flights under the floor above. Flights start at the front (or left) end of the box; the
    second flight climbs back over the first. Unknown (None) until the frame above the stair is designed."""
    if not structural or structural.get("status") in (None, "skipped", "failed") or "beams" not in structural:
        return None, "Overhead structure not designed yet."
    slab = max((sl.get("thickness_mm", 150) for sl in structural.get("slabs", []) if sl.get("level") == s["floor"] + 1), default=150) / 1000
    best, why = h - slab, "Slab above the start of the flight."
    x0, y0, x1, y1 = s["x"] + 0.05, s["y"] + 0.05, s["x"] + s["w"] - 0.05, s["y"] + s["d"] - 0.05
    start = s["y"] if axis == "y" else s["x"]
    for bm in structural["beams"]:
        if bm.get("level") != s["floor"] + 1:
            continue
        (px, py), (qx, qy) = [v * FT for v in bm["from_ft"]], [v * FT for v in bm["to_ft"]]
        ax0, ax1, ay0, ay1 = min(px, qx), max(px, qx), min(py, qy), max(py, qy)
        if ax1 < x0 or ax0 > x1 or ay1 < y0 or ay0 > y1:
            continue  # misses the stair opening
        lo, hi = (max(ay0, y0), min(ay1, y1)) if axis == "y" else (max(ax0, x0), min(ax1, x1))
        s_min = max(0.0, lo - start)  # the highest point of the second flight under this beam
        top = h / 2 + max(0.0, run - s_min) / run * h / 2 if s_min <= run else h / 2
        clear = h - bm.get("D_mm", 450) / 1000 - top
        if clear < best:
            best, why = clear, f"Beam {bm.get('id', '?')} crosses the stair opening."
    return round(best, 3), why


def graph(geo: Geometry):
    """Portal graph: space -> [(other space or 'street', opening or None for a stair, kind)]."""
    g: Dict[str, List[Tuple[str, Optional[Opening]]]] = {sp.id: [] for sp in geo.spaces}
    g["street"] = []
    by_floor_porch = {sp.id for sp in geo.spaces if sp.type == "porch" and sp.y < EPS}
    for o in geo.openings:
        if o.kind in ("window", "vent"):
            continue
        a, b = (x or "street" for x in o.connects)
        g[a].append((b, o))
        g[b].append((a, o))
    for p in by_floor_porch:  # an open porch on the front line is part of the street approach
        g["street"].append((p, None))
        g[p].append(("street", None))
    for st in geo.stairs:
        up = next((sp.id for sp in geo.spaces if sp.type == "stair" and sp.floor == st.to_floor), None)
        if up:
            g[st.space].append((up, None))
            g[up].append((st.space, None))
    return g


def reach(geo: Geometry, start: str = "street", blocked=lambda sp: False, edge_ok=lambda o: True) -> Dict[str, List[str]]:
    """Spaces reachable from start through openings (and stairs); each with the path that got there."""
    g = graph(geo)
    types = {sp.id: sp for sp in geo.spaces}
    seen = {start: [start]}
    todo = [start]
    while todo:
        a = todo.pop(0)
        for b, o in g.get(a, []):
            if b in seen or (o is not None and not edge_ok(o)) or (o is None and a != "street" and b != "street" and not edge_ok(None)):
                continue
            seen[b] = seen[a] + [b]
            if b == "street" or not (blocked(types[b]) or types[b].type == "lift"):
                todo.append(b)
    return seen


def unreached(geo: Geometry) -> List[str]:
    got = reach(geo)
    return [sp.id for sp in geo.spaces if sp.id not in got and sp.type not in ("utility", "void", "terrace")]
