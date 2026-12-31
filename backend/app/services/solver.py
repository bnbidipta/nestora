"""
Floor-plan solver (OR-Tools CP-SAT), merged with the rule-based generator:
the generator proposes the rooms and roughly where each goes (its arrangement and learned room order); the solver turns
that into a plan with hard guarantees, staying as close to the proposal as the guarantees allow.

Hard: rooms inside the floor's footprint, no overlaps, code minimum sizes and widths, proportions, every room reachable
(bedrooms open off a passage, lounge, living or dining; attached baths off their bedroom; kitchen off dining or living;
circulation chained to the stair), habitable rooms and kitchen on an outside wall, stair and lift stacked on every floor,
store and puja kept unless physically impossible, FSI cap. Upper floors may step back from the front, leaving a real terrace below.
Soft: fill the footprint, bathrooms over bathrooms, close to the generator's positions.
Grid: 20 cm; a final pass grows rooms into any gap the solver left. Coordinates: x along the road, y away from it (front = 0), metres in the output.
"""
import logging
import os
import random
import threading
from typing import Any, Dict, List, Optional


from backend.app.models.brief import Brief
from backend.app.services import generator, pack

log = logging.getLogger(__name__)
S = 5  # grid cells per metre (20 cm)
DOOR = 5  # shared wall needed for a door, 1.0 m
CIRC = ("passage", "lounge", "living", "dining", "entrance")
TIME_LIMIT_S = float(os.environ.get("NESTORA_SOLVER_SECONDS", 3.0))
WORKERS = int(os.environ.get("NESTORA_SOLVER_WORKERS", 8))
CONTAIN = True  # upper floors inside the floor below
HOLE_M2 = 0.4  # gaps inside a floor's footprint the solver may leave for the grow pass to close
KEEP = ("store", "puja")
# extra size caps (m2) for service rooms, so leftover space goes to the rooms people live in
CAP = {"living": 30.0, "lounge": 18.0, "toilet": 5.5, "entrance": 5.0, "puja": 3.5, "store": 4.5, "laundry": 4.5, "balcony": 9.0, "porch": 40.0}
GROWS = ("living", "dining", "kitchen", "lounge", "bedroom", "bedroom_master", "bedroom_elder", "study", "help")  # passages never grow
PRIVATE = ("passage", "lounge", "entrance")  # what a private bedroom may open onto  # small rooms the old engine used to drop; the solver must find them a place


def _rect(m, W, D, y_min, rm, present=None):
    """A room rectangle. With `present` (an optional room's BoolVar), its size bounds bind only when it is placed,
    so a left-out room adds no constraint (HANDOFF PR 1: an absent 15 m2 study made the model infeasible)."""
    t = rm["type"]
    lo = max(1, int(round(rm["min_w"] * S)))
    lo_d = int(round(rm.get("min_d", 0) * S)) if rm.get("bays") else max(lo, int(round(rm.get("min_d", 0) * S)))
    lo_d = max(1, lo_d)  # a car bay's length is its own axis: widening it for a second car doesn't deepen it
    x, y = m.NewIntVar(0, W, f"x_{rm['key']}"), m.NewIntVar(y_min, D, f"y_{rm['key']}")
    # minimum width/depth stay in the domains (always satisfiable on their own, and they keep the search fast); the
    # bounds that can contradict each other (area, cap, aspect, an edit's resize) bind only a present room
    if present is not None:  # an optional room wider than the plot can still be left out
        lo, lo_d = min(lo, W), min(lo_d, D)
    w, h = m.NewIntVar(lo, W, f"w_{rm['key']}"), m.NewIntVar(lo_d, D, f"h_{rm['key']}")

    def when(c):
        return c.OnlyEnforceIf(present) if present is not None else c
    m.Add(x + w <= W)
    m.Add(y + h <= D)
    area = m.NewIntVar(0, W * D, f"a_{rm['key']}")
    m.AddMultiplicationEquality(area, [w, h])
    when(m.Add(area >= int(rm["min_area"] * S * S)))
    cap = rm.get("max_area") or generator.MAX_AREA.get(t) or CAP.get(t)
    if cap:
        when(m.Add(area <= int(max(cap, rm["min_area"]) * S * S)))  # the family's own size wins over the generic cap
    asp = rm.get("aspect") or generator.TYPES[t].get("aspect", generator.MAX_ASPECT.get(t, 2.2))
    if asp < 50:
        when(m.Add(10 * w <= int(asp * 10) * h))
        when(m.Add(10 * h <= int(asp * 10) * w))
    return {"x": x, "y": y, "w": w, "h": h, "area": area}


def _adjacent(m, a, b, door=DOOR):
    """A bool that, when true, forces rectangles a and b to share a wall long enough for a door."""
    sides = []
    for horiz in (False, True):
        for first, second in ((a, b), (b, a)):
            s = m.NewBoolVar("")
            if not horiz:  # side by side: first's right edge = second's left edge, overlapping in y
                m.Add(first["x"] + first["w"] == second["x"]).OnlyEnforceIf(s)
                m.Add(a["y"] + door <= b["y"] + b["h"]).OnlyEnforceIf(s)
                m.Add(b["y"] + door <= a["y"] + a["h"]).OnlyEnforceIf(s)
            else:  # one behind the other, overlapping in x
                m.Add(first["y"] + first["h"] == second["y"]).OnlyEnforceIf(s)
                m.Add(a["x"] + door <= b["x"] + b["w"]).OnlyEnforceIf(s)
                m.Add(b["x"] + door <= a["x"] + a["w"]).OnlyEnforceIf(s)
            sides.append(s)
    adj = m.NewBoolVar("")
    m.AddBoolOr(sides + [adj.Not()])
    return adj


def _apart(m, a, b, enforce):
    """a and b share no wall of any length (a corner touch is allowed): an acoustic and privacy buffer."""
    opts = []
    for lo, hi in (("x", "w"), ("y", "h")):
        for p, q in ((a, b), (b, a)):  # a strict gap along this axis
            g = m.NewBoolVar("")
            m.Add(p[lo] + p[hi] + 1 <= q[lo]).OnlyEnforceIf(g)
            opts.append(g)
    for px, qx in ((a, b), (b, a)):  # or only a corner in common
        for py, qy in ((a, b), (b, a)):
            k = m.NewBoolVar("")
            m.Add(px["x"] + px["w"] <= qx["x"]).OnlyEnforceIf(k)
            m.Add(py["y"] + py["h"] <= qy["y"]).OnlyEnforceIf(k)
            opts.append(k)
    m.AddBoolOr(opts).OnlyEnforceIf(enforce)


PRIVACY_APART = (("bedroom_elder", ("living", "kitchen", "dining")), ("bedroom_master", ("bedroom", "bedroom_elder")))


def _privacy_pairs(fr):
    return [(a, b) for a_t, b_ts in PRIVACY_APART for a in fr if a["type"] == a_t for b in fr if b["type"] in b_ts and b is not a]


def _shares_wall(a, b) -> bool:
    """Two (x, y, w, h) cell boxes touch along a wall of positive length."""
    ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return (ox == 0 and oy > 0) or (oy == 0 and ox > 0)


COURT_MIN_ENV_W = 7.6  # m of buildable width for a 3 m courtyard beside the stair and a habitable room
CONCEPT_TIME_X = float(os.environ.get("NESTORA_CONCEPT_TIME_X", 3))  # the comparison runs in the background: more time per floor
CONCEPTS = ("outdoor_room", "privacy")


def concept_rooms(concept: Optional[str], strat: Dict[str, Any], env: Dict[str, float], r: Dict[str, Any]):
    """(mode, extra rooms) for a design concept, or (None, None) when the concept can't apply to this strategy.
    outdoor_room: an open-to-sky courtyard when the plot is wide enough (rooms above leave it open), else a skylit
    double-height void over the living room. privacy: no extra rooms (constraints only)."""
    if concept != "outdoor_room":
        return (concept, []) if concept in (None, "privacy") else (None, None)
    first = 1 if strat["stilt"] else 0
    top = first + strat["floors"] - (0 if strat["stilt"] else 1)
    if env["width_m"] >= COURT_MIN_ENV_W:
        rooms = [generator._room("courtyard", "courtyard", first, 1, r)]
        rooms += [generator._room(f"void_{f}", "void", f, 1, r) for f in range(first + 1, top + 1)]
        return "courtyard", rooms
    if top <= first:  # one storey and too narrow for a courtyard: no double height to make
        return None, None
    void = generator._room(f"void_{first + 1}", "void", first + 1, 1, r)
    void.update(min_w=2.0, min_area=4.0)  # a small skylit void still lights the living room and joins the two floors
    return "void", [void]


def brief_spaces(brief, strat: Dict[str, Any], env: Dict[str, float], r: Dict[str, Any]):
    """(mode, rooms) for the special spaces the family asked for in the brief: a courtyard (open to sky where the plot
    is wide enough, else a skylit double-height void) or a double-height living room. (None, []) when not asked or the
    house can't hold it; the requirements check then tells the family."""
    if not (brief.courtyard or brief.double_height_living):
        return None, []
    if brief.courtyard:
        mode, rooms = concept_rooms("outdoor_room", strat, env, r)
        return (mode, rooms) if rooms is not None else (None, [])
    first = 1 if strat["stilt"] else 0
    if strat["floors"] - (0 if strat["stilt"] else 1) < 1:
        return None, []
    void = generator._room(f"void_{first + 1}", "void", first + 1, 1, r)
    return "void", [void]


def _needs(rm, floor_rooms, private=False):
    """Which rooms this one must open onto (any one of them). Private: bedrooms and study only off a passage/lounge;
    the elders' room is always private when its floor has a passage."""
    t, rid = rm["type"], rm["id"]
    of = lambda *types: [o for o in floor_rooms if o["type"] in types and o is not rm]
    if rid == "toilet_master":
        return of("bedroom_master")
    if rid == "toilet_elder":
        return of("bedroom_elder")
    if t in ("bedroom", "bedroom_master", "bedroom_elder", "study") and (private or t == "bedroom_elder") and of(*PRIVATE):
        return of(*PRIVATE)
    if t in ("bedroom", "bedroom_master", "bedroom_elder", "study", "help", "puja", "store", "toilet", "lift"):
        return of(*CIRC)
    if t == "kitchen":
        return of("dining", "living")
    if t == "dining":
        return of("living", "passage", "lounge")
    if t == "laundry":
        return of("kitchen", *CIRC)
    if t == "balcony":
        return of(*CIRC, "bedroom", "bedroom_master")
    if t in ("passage", "lounge"):
        return of("stair", "living", "dining", "lounge", "passage")
    if t == "stair":
        return of(*CIRC)
    if t in ("porch", "entrance"):
        return of("living", "entrance", "passage")
    if t == "courtyard":  # the family's outdoor room: entered from the living or dining room
        return of("living", "dining")
    if t == "void":  # overlooked from the passage or lounge of the floor it opens on
        return of(*CIRC)
    if rid.startswith("dress_"):  # a dressing room opens only into its own bedroom
        return [o for o in floor_rooms if o["id"] == rid[len("dress_"):]]
    if t in ("pantry", "kitchen_work"):
        return of("kitchen")
    if t == "mud":  # side door from outside; inside, to the kitchen (deliveries) or the hall
        return of("kitchen", "kitchen_work", *CIRC)
    if t == "gym":
        return of(*CIRC)
    if t == "deck":
        return of("living", "dining", "lounge")
    return []


_LOCK = threading.Lock()  # one solve at a time: CP-SAT models must not be built from parallel threads, and it bounds CPU


class _Outcome:
    """Why a floor solve stopped: infeasible (proved under this model and placement), search_limit, or error."""
    def __init__(self, status: str, scope: Dict[str, Any], why: str):
        self.status, self.scope, self.why = status, scope, why


def preflight(brief: Brief, strat: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Cheap, justified conflicts in the encoded model, before any search: a required room whose minimum size exceeds
    its size cap, or required rooms whose minimum areas exceed a floor's buildable area. None when nothing is proved."""
    W_m, D_m = brief.plot_width_ft * pack.FT, brief.plot_depth_ft * pack.FT
    r = pack.for_brief(brief)
    env = pack.envelope(W_m, D_m, r)
    rooms = generator.program(brief, r, strat["floors"], strat["parking"], strat["stilt"])
    for rm in rooms:
        cap = rm.get("max_area") or generator.MAX_AREA.get(rm["type"]) or CAP.get(rm["type"])
        need = max(rm["min_area"], rm["min_w"] * (rm.get("min_d", 0) if rm.get("bays") else max(rm.get("min_d", 0), rm["min_w"])))
        if rm["prio"] == 1 and cap and need > max(cap, rm["min_area"]) + 1e-6:
            return {"status": "infeasible", "scope": {"room": rm["id"], "min_m2": round(need, 2), "cap_m2": cap},
                    "why": f"{rm['id']} needs at least {need:.1f} m² but the model caps it at {cap:g} m²."}
    plate = env["width_m"] * env["depth_m"]
    stair = pack.stair_box(r)
    for f in sorted({rm["floor"] for rm in rooms}):
        need = sum(stair["width_m"] * stair["length_m"] if rm["type"] == "stair" else generator.LIFT_M ** 2 if rm["type"] == "lift"
                   else rm["min_area"] for rm in rooms if rm["floor"] == f and rm["prio"] == 1)
        if need > plate + 1e-6:
            return {"status": "infeasible", "scope": {"floor": f, "need_m2": round(need, 2), "buildable_m2": round(plate, 2)},
                    "why": f"The {_floor(f)}'s rooms need {need:.1f} m² before corridors and stairs, but only {plate:.1f} m² can be built on."}
    return None



def _floor(f: int) -> str:
    return ("ground floor", "first floor", "second floor", "third floor")[f] if 0 <= f <= 3 else f"floor {f}"

def solve_ex(brief: Brief, strat: Dict[str, Any], rng: random.Random, hint: Optional[Dict[str, Any]] = None,
             step_m: Optional[float] = None, resize: Optional[Dict[str, tuple]] = None, concept: Optional[str] = None) -> Dict[str, Any]:
    """The search result with its meaning kept: feasible (with the candidate), infeasible (proved under the encoded
    constraints, with scope), search_limit (time limit, or only some placements tried), busy, or error."""
    pre = preflight(brief, strat)
    if pre:
        return {**pre, "candidate": None, "strategy": strat}
    if not _LOCK.acquire(timeout=2):  # never queue behind another user
        log.warning("solver busy; skipped")
        return {"status": "busy", "candidate": None, "scope": {}, "why": "Another search was running.", "strategy": strat}
    try:
        private = brief.bedroom_privacy == "private" or concept == "privacy"
        # then: floor area shared evenly (lower floors otherwise take what the top floor needs);
        # last: no privacy rule (too tight for private passages, or the elders' one); never for the privacy concept
        tries = []
        passes = ((private, False), (private, True)) if concept == "privacy" else ((private, False), (private, True), (None, True))
        for priv, even in passes:
            c = _solve(brief, strat, rng, hint, step_m, resize, priv, even, concept)
            if isinstance(c, dict):
                return {"status": "feasible", "candidate": c, "scope": {}, "why": "", "strategy": strat, "attempts": tries}
            tries.append({"status": c.status, "scope": c.scope, "why": c.why})
            if even and strat["floors"] == 1:
                break
        worst = (next((t for t in tries if t["status"] == "search_limit"), None)
                 or next((t for t in tries if t["status"] == "error"), None) or tries[-1])
        return {**worst, "candidate": None, "strategy": strat, "attempts": tries}
    except Exception as e:  # noqa: BLE001 - reported, never hidden
        log.warning("solver error", exc_info=True)
        return {"status": "error", "candidate": None, "scope": {}, "why": f"{type(e).__name__}: {e}", "strategy": strat}
    finally:
        _LOCK.release()


def solve(brief: Brief, strat: Dict[str, Any], rng: random.Random, hint: Optional[Dict[str, Any]] = None,
          step_m: Optional[float] = None, resize: Optional[Dict[str, tuple]] = None, concept: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The candidate, or None (callers that only need a layout); solve_ex says why there is none."""
    return solve_ex(brief, strat, rng, hint, step_m, resize, concept)["candidate"]


def _solve(brief: Brief, strat: Dict[str, Any], rng: random.Random, hint: Optional[Dict[str, Any]] = None,
           step_m: Optional[float] = None, resize: Optional[Dict[str, tuple]] = None,
           private: Optional[bool] = False, even: bool = False, concept: Optional[str] = None):
    """private: True/False as asked; None = no privacy rule at all (last resort). A guaranteed plan for one strategy, near the generator candidate `hint` (its positions) when given.
    Floors are solved bottom-up: the stair/lift position is chosen on the first floor and fixed above, and each
    upper floor sees the wet rooms below it, so bathrooms can stack."""
    from ortools.sat.python import cp_model  # here, not at the top: ortools pulls in pandas (~5 s of cold start)
    W_m, D_m = brief.plot_width_ft * pack.FT, brief.plot_depth_ft * pack.FT
    r = pack.for_brief(brief)
    env = pack.envelope(W_m, D_m, r)
    W, D = int(env["width_m"] * S), int(env["depth_m"] * S)
    rooms = generator.program(brief, r, strat["floors"], strat["parking"], strat["stilt"])
    first_living = 1 if strat["stilt"] else 0
    mode, extra = concept_rooms(concept, strat, env, r)
    if extra is None:
        return _Outcome("infeasible", {"concept": concept}, f"The {concept} concept needs a wider plot or a second storey.")
    if not concept:  # the family's own courtyard / double-height living from the brief
        mode, extra = brief_spaces(brief, strat, env, r)
    rooms += extra
    if mode == "void":  # the double-height living room must be big enough to hold the void and still seat the family
        for rm in rooms:
            if rm["type"] == "living" and rm["floor"] == first_living:
                rm["min_w"], rm["min_area"] = max(rm["min_w"], 3.0), max(rm["min_area"], 14.0)
    step = int(S * (step_m if step_m is not None else 0 if concept else rng.choice([0, 0, 1.5, 2.5])))
    stair_box = pack.stair_box(r)
    hint_pos = {rm["id"]: rm for rm in hint["layout"]["rooms"]} if hint else {}
    cap_left = cap_total = int(W_m * D_m * r["fsi_max"] * S * S)
    core = {}  # type -> fixed (x, y, w, h) once placed
    boxes, dropped = {}, []
    zone_y = {"front": 0.15, "middle": 0.5, "rear": 0.85}
    opens = {}  # room id -> the room its door opens onto
    rects = {}  # floor -> built footprint (x, y, w, h) in cells: one solid block, upper floors inside the one below

    for f in sorted({rm["floor"] for rm in rooms}):
        fr = [rm for rm in rooms if rm["floor"] == f]
        fy0 = step if f > first_living else 0
        m = cp_model.CpModel()
        vars_, present = {}, {}
        for rm in fr:
            rm["key"] = rm["id"]
            if rm["type"] in ("stair", "lift"):
                sw, sl = ((stair_box["width_m"], stair_box["length_m"]) if rm["type"] == "stair" else (generator.LIFT_M, generator.LIFT_M))
                w, h = int(round(sw * S)), int(round(sl * S))
                if rm["type"] in core:
                    x, y = (m.NewConstant(core[rm["type"]][0]), m.NewConstant(core[rm["type"]][1]))
                else:
                    x, y = m.NewIntVar(0, W - w, ""), m.NewIntVar(step, D - h, "")  # behind the upper-floor step: it rises through every floor
                v = {"x": x, "y": y, "w": m.NewConstant(w), "h": m.NewConstant(h), "area": m.NewConstant(w * h)}
            p_opt = m.NewBoolVar("") if rm["prio"] >= 2 else None  # optional: may be left out; essentials never are
            if rm["type"] == "void" and "courtyard" in core:  # open to the sky: the floors above leave the courtyard open
                v = {k: m.NewConstant(c) for k, c in zip(("x", "y", "w", "h"), core["courtyard"])}
                v["area"] = m.NewConstant(core["courtyard"][2] * core["courtyard"][3])
            elif rm["type"] not in ("stair", "lift"):
                v = _rect(m, W, D, fy0, rm, p_opt)
                lo_hi = (resize or {}).get(rm["id"])
                if lo_hi:  # an edit: this room's area must move into [lo, hi] m2
                    for c in (m.Add(v["area"] >= int(lo_hi[0] * S * S)), m.Add(v["area"] <= int(lo_hi[1] * S * S))):
                        if p_opt is not None:
                            c.OnlyEnforceIf(p_opt)
            if rm["type"] == "void" and mode == "void":  # inside the living room below: a double-height living room
                lv = next((boxes[x["id"]] for x in rooms if x["type"] == "living" and x["floor"] == f - 1 and x["id"] in boxes), None)
                if lv:
                    m.Add(v["x"] >= lv[0])
                    m.Add(v["x"] + v["w"] <= lv[0] + lv[2])
                    m.Add(v["y"] >= lv[1])
                    m.Add(v["y"] + v["h"] <= lv[1] + lv[3])
            vars_[rm["id"]] = v
            present[rm["id"]] = p_opt if p_opt is not None else m.NewConstant(1)
            h0 = hint_pos.get(rm["id"])
            if h0 and rm["type"] not in ("stair", "lift", "void", "courtyard"):  # warm start from the generator's layout
                for k, val in (("x", h0["x"]), ("y", max(h0["y"] * S, fy0) / S), ("w", h0["w"]), ("h", h0["d"])):
                    m.AddHint(v[k], int(round(val * S)))

        # the floor's built footprint: a solid rectangle the rooms tile with no holes (the FSI leftover stays open
        # ground or terrace outside it); an upper floor stands inside the floor below, so its walls sit on walls
        stilt_floor = f < first_living
        lx, ly, lw, lh = rects.get(f - 1, (0, 0, W, D)) if CONTAIN else (0, 0, W, D)
        if stilt_floor:
            bx, by, bw, bd = (m.NewConstant(c) for c in (0, 0, W, D))
        else:
            bx, bw, bd = m.NewIntVar(lx, lx + lw, ""), m.NewIntVar(1, lw, ""), m.NewIntVar(1, D, "")
            by = m.NewIntVar(max(fy0, ly), ly + lh, "") if f > first_living else m.NewConstant(0)  # ground floor starts at the front
            m.Add(bx + bw <= lx + lw)
            m.Add(by + bd <= ly + lh)
            barea = m.NewIntVar(0, W * D, "")
            m.AddMultiplicationEquality(barea, [bw, bd])
        for rm in fr:
            v, p = vars_[rm["id"]], present[rm["id"]]
            m.Add(v["x"] >= bx).OnlyEnforceIf(p)
            m.Add(v["x"] + v["w"] <= bx + bw).OnlyEnforceIf(p)
            m.Add(v["y"] >= by).OnlyEnforceIf(p)
            m.Add(v["y"] + v["h"] <= by + bd).OnlyEnforceIf(p)

        xs, ys = [], []
        for rm in fr:
            v, p = vars_[rm["id"]], present[rm["id"]]
            ex, ey = m.NewIntVar(0, W, ""), m.NewIntVar(0, D, "")
            m.Add(ex == v["x"] + v["w"])
            m.Add(ey == v["y"] + v["h"])
            xs.append(m.NewOptionalIntervalVar(v["x"], v["w"], ex, p, ""))
            ys.append(m.NewOptionalIntervalVar(v["y"], v["h"], ey, p, ""))
        m.AddNoOverlap2D(xs, ys)
        if concept == "privacy":  # generations and couples kept apart: no shared walls between their rooms
            for a, b in _privacy_pairs(fr):
                _apart(m, vars_[a["id"]], vars_[b["id"]], [present[a["id"]], present[b["id"]]])
        st_, lf_ = (next((x for x in fr if x["type"] == t), None) for t in ("stair", "lift"))
        if st_ and lf_ and "stair" not in core:  # one stair-and-lift core: the lift beside the stair, so upper floors stay compact
            m.Add(_adjacent(m, vars_[st_["id"]], vars_[lf_["id"]], door=int(generator.LIFT_M * S)) == 1)

        door_links = {}
        for rm in fr:  # reachability, outside walls, main door
            v, p = vars_[rm["id"]], present[rm["id"]]
            need = _needs(rm, fr) if private is None else _needs(rm, fr, private)
            if private is None and rm["type"] == "bedroom_elder":
                need = [o for o in fr if o["type"] in CIRC]
            if need:
                links = []
                for o in need:
                    a = _adjacent(m, v, vars_[o["id"]])
                    m.AddImplication(a, present[o["id"]])
                    links.append(a)
                    door_links.setdefault(rm["id"], []).append((o["id"], a))
                m.AddBoolOr(links).OnlyEnforceIf(p)
            if rm["ext"] and rm["type"] not in ("stair", "lift"):
                e = [m.NewBoolVar("") for _ in range(4)]
                m.Add(v["x"] == bx).OnlyEnforceIf(e[0])
                m.Add(v["x"] + v["w"] == bx + bw).OnlyEnforceIf(e[1])
                m.Add(v["y"] == by).OnlyEnforceIf(e[2])
                m.Add(v["y"] + v["h"] == by + bd).OnlyEnforceIf(e[3])
                m.AddBoolOr(e).OnlyEnforceIf(p)
            if rm["type"] in ("porch", "entrance"):
                m.Add(v["y"] == 0).OnlyEnforceIf(p)
                if rm["type"] == "porch" and brief.gate_ft and rm.get("bays"):  # driven in through the surveyed gate
                    side = (W_m - env["width_m"]) / 2
                    g0, g1 = (int(round((g * pack.FT - side) * S)) for g in sorted(brief.gate_ft))
                    lo_o, hi_o = m.NewIntVar(-W, W, ""), m.NewIntVar(-W, 2 * W, "")
                    m.AddMaxEquality(lo_o, [v["x"], m.NewConstant(g0)])
                    m.AddMinEquality(hi_o, [v["x"] + v["w"], m.NewConstant(g1)])
                    need = int(round((generator.BAY_W * rm["bays"]["columns"] - 0.3) * S))
                    m.Add(hi_o - lo_o >= need).OnlyEnforceIf(p)
            elif rm["type"] == "living" and f == first_living:  # the living room is the front door only without an entrance
                ent = next((x for x in fr if x["type"] == "entrance"), None)
                if ent is None:
                    m.Add(v["y"] == 0)
                elif ent["prio"] >= 2:  # an optional entrance: when it is left out, the living room takes the front
                    m.Add(v["y"] == 0).OnlyEnforceIf(present[ent["id"]].Not())

        # circulation is one connected tree rooted at the front door (ground) or the stair (upper floors):
        # each circulation room links to one strictly closer to the root, so there are no closed loops
        circ = [x for x in fr if x["type"] in CIRC or x["type"] in ("stair", "porch")]
        root = next((x for x in circ if x["type"] == "entrance"), None) or next((x for x in circ if x["type"] == "living"), None)             if f == first_living else next((x for x in circ if x["type"] == "stair"), None)
        if f < first_living:  # stilt floor: porch and the stair hall only
            root = next((x for x in circ if x["type"] == "entrance"), None) or next((x for x in circ if x["type"] == "stair"), None)
        # an optional entrance roots the tree only when it is placed; left out, the living room is the front door and root
        alt = next((x for x in circ if x["type"] == "living"), None) if root and root["type"] == "entrance" and root["prio"] >= 2 else None
        if root:
            dist = {x["id"]: m.NewIntVar(0, len(circ), "") for x in circ}
            if alt:
                m.Add(dist[root["id"]] == 0).OnlyEnforceIf(present[root["id"]])
                m.Add(dist[alt["id"]] == 0).OnlyEnforceIf(present[root["id"]].Not())
            else:
                m.Add(dist[root["id"]] == 0)
            for x in circ:
                if x is root:
                    continue
                if x is alt:  # needs a link only while the entrance is there to be the root
                    links = []
                    for o in circ:
                        if o is x:
                            continue
                        e = m.NewBoolVar("")
                        m.AddImplication(e, present[o["id"]])
                        m.Add(dist[o["id"]] + 1 <= dist[x["id"]]).OnlyEnforceIf(e)
                        m.AddImplication(e, _adjacent(m, vars_[x["id"]], vars_[o["id"]]))
                        links.append(e)
                    m.AddBoolOr(links).OnlyEnforceIf([present[x["id"]], present[root["id"]]])
                    continue
                links = []
                for o in circ:
                    if o is x:
                        continue
                    e = m.NewBoolVar("")
                    m.AddImplication(e, present[o["id"]])
                    m.Add(dist[o["id"]] + 1 <= dist[x["id"]]).OnlyEnforceIf(e)
                    a = _adjacent(m, vars_[x["id"]], vars_[o["id"]])
                    m.AddImplication(e, a)
                    links.append(e)
                m.AddBoolOr(links).OnlyEnforceIf(present[x["id"]])

        eff = {}  # area that counts: zero for a room left out
        for x in fr:
            e = m.NewIntVar(0, W * D, "")
            m.Add(e == vars_[x["id"]]["area"]).OnlyEnforceIf(present[x["id"]])
            m.Add(e == 0).OnlyEnforceIf(present[x["id"]].Not())
            eff[x["id"]] = e
        built = [eff[x["id"]] for x in fr if x["type"] not in generator.NON_FSI and not (strat["stilt"] and f == 0 and x["type"] != "stair")]
        # leave enough FSI for the essential rooms of the floors above
        def need(x):
            if x["type"] == "stair":
                return stair_box["width_m"] * stair_box["length_m"]
            return generator.LIFT_M ** 2 if x["type"] == "lift" else x["min_area"]
        above = [x for x in rooms if x["floor"] > f]
        reserve = int(S * S * (1.15 * sum(need(x) for x in above if x["prio"] == 1 or x["type"] in ("stair", "lift", "toilet"))
                               + 6.0 * len({x["floor"] for x in above})))  # + a passage to reach them on each floor
        m.Add(sum(built) <= max(0, cap_left - reserve))
        if even and f >= first_living:  # this floor's fair share of the house's floor area
            m.Add(sum(built) <= int(cap_total * 1.1 / max(1, strat["floors"] - first_living)))
        if not stilt_floor:  # no holes: the rooms cover the footprint (a little slack the grow pass fills)
            m.Add(sum(eff.values()) >= barea - int(HOLE_M2 * S * S))

        terms = [(-1 if rm["type"] == "passage" else 2) * eff[rm["id"]] for rm in fr]  # fill the footprint with rooms, not corridor
        below = [boxes[x["id"]] for x in rooms if x["floor"] == f - 1 and x.get("wet") and x["id"] in boxes]
        for t in (x for x in fr if x["type"] == "toilet"):  # bathrooms over bathrooms (or the kitchen)
            a, hits = vars_[t["id"]], []
            for wx, wy, ww, wh in below:
                s = m.NewBoolVar("")
                m.Add(a["x"] + 3 <= wx + ww).OnlyEnforceIf(s)
                m.Add(a["x"] + a["w"] >= wx + 3).OnlyEnforceIf(s)
                m.Add(a["y"] + 3 <= wy + wh).OnlyEnforceIf(s)
                m.Add(a["y"] + a["h"] >= wy + 3).OnlyEnforceIf(s)
                hits.append(s)
            if hits:
                stacked = m.NewBoolVar("")
                m.AddBoolOr(hits + [stacked.Not()])
                terms.append(1500 * stacked)
        for rm in fr:  # near the generator's proposal, else near the zone
            if rm["type"] in ("stair", "lift"):
                continue
            h0, v = hint_pos.get(rm["id"]), vars_[rm["id"]]
            tg = [(2 * v["x"] + v["w"], int(S * (2 * h0["x"] + h0["w"]))), (2 * v["y"] + v["h"], int(S * (2 * h0["y"] + h0["d"])))] if h0 \
                else [(2 * v["y"] + v["h"], int(2 * D * zone_y[rm["zone"]]))]
            for c2, target in tg:
                dev = m.NewIntVar(0, 4 * max(W, D), "")
                m.AddAbsEquality(dev, c2 - target)
                terms.append(-6 * dev)
            if rm["prio"] >= 2:  # dropped only when it truly cannot fit: optional first, store/puja last
                terms.append((20000 if rm["type"] in KEEP else 6000 if rm["prio"] == 2 else 1500) * present[rm["id"]])
        m.Maximize(sum(terms))

        sol = cp_model.CpSolver()
        # a villa-sized programme (dressing rooms, working kitchen, courtyard...) gets proportionally more time
        sol.parameters.max_time_in_seconds = TIME_LIMIT_S * (CONCEPT_TIME_X if concept else 1) * max(1.0, min(4.0, (len(rooms) - 12) / 4))  # concept homes are solved in the background
        sol.parameters.num_workers = WORKERS
        sol.parameters.random_seed = rng.randrange(1000)
        status = sol.Solve(m)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            log.info("solver: floor %s %s (FSI left %.1f m2, reserve %.1f m2)", f, sol.StatusName(status), cap_left / S / S, reserve / S / S)
            scope = {"floor": f, "privacy": "none" if private is None else "private" if private else "open", "even_split": even,
                     "stair_fixed": "stair" in core, "rooms": [x["id"] for x in fr], "time_limit_s": TIME_LIMIT_S}
            if status == cp_model.INFEASIBLE and "stair" in core:  # only this stair position is ruled out, not the site
                return _Outcome("search_limit", scope, f"The {_floor(f)} couldn't be laid out around the stair from the floor "
                                                       "below; other stair positions weren't tried.")
            if status == cp_model.INFEASIBLE:
                return _Outcome("infeasible", scope, f"The {_floor(f)} can't fit all the rooms you asked for at the sizes the rules need.")
            if status == cp_model.MODEL_INVALID:
                return _Outcome("error", scope, "The solver model was invalid.")
            return _Outcome("search_limit", scope, f"No layout for the {_floor(f)} was found in the time allowed.")
        for rm in fr:
            if not sol.Value(present[rm["id"]]):
                dropped.append(rm["id"])
                continue
            boxes[rm["id"]] = [sol.Value(vars_[rm["id"]][k]) for k in ("x", "y", "w", "h")]
            to = next((o for o, a in door_links.get(rm["id"], []) if sol.Value(a)), None)
            if to:
                opens[rm["id"]] = to
            if rm["type"] in ("stair", "lift", "courtyard"):
                core.setdefault(rm["type"], boxes[rm["id"]])
        rects[f] = tuple(sol.Value(c) for c in (bx, by, bw, bd))
        used = sum(boxes[x["id"]][2] * boxes[x["id"]][3] for x in fr if x["id"] in boxes and x["type"] not in generator.NON_FSI)
        placed_here = [rm for rm in fr if rm["id"] in boxes]
        budget = max(0, cap_left - reserve - used)
        before_grow = {k: list(v) for k, v in boxes.items()}
        _grow(boxes, placed_here, rects[f], budget=budget)
        used2 = sum(boxes[x["id"]][2] * boxes[x["id"]][3] for x in placed_here if x["type"] not in generator.NON_FSI)
        # then any room but the stair/lift may close a leftover gap (within its own size cap)
        _grow(boxes, placed_here, rects[f], budget=max(0, budget - (used2 - used)), types=tuple(t for t in generator.TYPES if t not in ("stair", "lift", "courtyard", "void")))
        if concept == "privacy":  # growing into a gap must not undo a privacy buffer: such a pair keeps its solved size
            for a, b in _privacy_pairs(placed_here):
                if _shares_wall(boxes[a["id"]], boxes[b["id"]]):
                    for x in (a, b):
                        boxes[x["id"]][:] = before_grow[x["id"]]
        cap_left -= sum(boxes[x["id"]][2] * boxes[x["id"]][3] for x in fr if x["id"] in boxes and x["type"] not in generator.NON_FSI
                        and not (strat["stilt"] and f == 0 and x["type"] != "stair"))

    c = _candidate(rooms, boxes, rects, opens, dropped, strat, env, r, step, "private" if private else "open",
                   hint["arrangement"] if hint else "solver", hint["id"] if hint else None, rng)
    if concept:
        c["layout"]["concept"] = {"id": concept, "mode": mode}
    elif mode:  # the brief's own courtyard / double-height living: geometry reads the mode to open it to the sky
        c["layout"]["concept"] = {"id": None, "mode": mode}
        c["arrangement"] = f"concept:{concept}" + (f":{mode}" if mode and mode != concept else "")
    return c


def _candidate(rooms, boxes, rects, opens, dropped, strat, env, r, step, privacy, arrangement, parent, rng, engine="solver"):
    """The plan as the rest of the app reads it (metres), from grid boxes (cells) and floor footprints."""
    placed = []
    for rm in rooms:
        if rm["id"] not in boxes:
            continue
        x, y, w, h = (val / S for val in boxes[rm["id"]])
        out = {k: val for k, val in rm.items() if k != "key"}
        fx, fy, fw, fd = (c / S for c in rects[rm["floor"]])
        if rm["id"] in opens:
            out["opens_to"] = opens[rm["id"]]
        out.update(x=round(x, 3), y=round(y, 3), w=round(w, 3), d=round(h, 3),
                   exterior=abs(x - fx) < 1e-3 or abs(y - fy) < 1e-3 or abs(x + w - fx - fw) < 1e-3 or abs(y + h - fy - fd) < 1e-3)
        placed.append(out)
    stair = next((p for p in placed if p["type"] == "stair"), None)
    return {
        "id": f"s{rng.randrange(16**6):06x}", "strategy": strat, "arrangement": arrangement, "jitter": 0,
        "layout": {"rooms": placed, "dropped": dropped, "depths": {}, "stair_left": bool(stair and stair["x"] < env["width_m"] / 2),
                   "collapse": False, "stilt": strat["stilt"], "engine": engine, "privacy": privacy, "upper_step_m": step / S,
                   "footprints": {f: [round(c / S, 3) for c in rc] for f, rc in rects.items()}},
        "envelope": env, "rules": r, "floors": strat["floors"], "parent": parent,
    }


def mirror(c: Dict[str, Any]) -> None:
    """Flip a layout left-right in place (every guarantee survives a reflection)."""
    W = c["envelope"]["width_m"]
    for rm in c["layout"]["rooms"]:
        rm["x"] = round(W - rm["x"] - rm["w"], 3)
    for fp in c["layout"].get("footprints", {}).values():
        fp[0] = round(W - fp[0] - fp[2], 3)
    c["layout"]["stair_left"] = not c["layout"].get("stair_left", True)


def _grow(boxes, rooms, rect, budget=10**9, types=GROWS):
    """Extend rooms into empty space next to them (largest gain first) so the footprint `rect` (x, y, w, h) has no
    leftover holes, within the FSI area still allowed (budget, in grid cells)."""
    X0, y0, RW, RH = rect
    by_floor = {}
    for rm in rooms:
        if rm["id"] in boxes:
            by_floor.setdefault(rm["floor"], []).append(rm)
    for f, fr in by_floor.items():
        changed = True
        while changed:
            changed = False
            best = None
            for rm in fr:
                if rm["type"] not in types:
                    continue
                x, y, w, h = boxes[rm["id"]]
                cap = max(generator.MAX_AREA.get(rm["type"]) or CAP.get(rm["type"]) or 60, rm["min_area"]) * S * S * 1.15
                others = [boxes[o["id"]] for o in fr if o is not rm]
                for side in ("l", "r", "t", "b"):
                    room_for = {"l": x - X0, "r": X0 + RW - x - w, "t": y - y0, "b": y0 + RH - y - h}[side]
                    for o in others:
                        ox, oy, ow, oh = o
                        if side in ("l", "r") and oy < y + h and y < oy + oh:
                            room_for = min(room_for, x - (ox + ow) if side == "l" and ox + ow <= x else room_for,
                                           ox - (x + w) if side == "r" and ox >= x + w else room_for)
                        if side in ("t", "b") and ox < x + w and x < ox + ow:
                            room_for = min(room_for, y - (oy + oh) if side == "t" and oy + oh <= y else room_for,
                                           oy - (y + h) if side == "b" and oy >= y + h else room_for)
                    if room_for <= 0:
                        continue
                    nw, nh = (w + room_for, h) if side in ("l", "r") else (w, h + room_for)
                    if (max(nw, nh) > 2.6 * min(nw, nh) or nw * nh > cap) and rm["type"] != "passage":
                        continue
                    gain = room_for * (h if side in ("l", "r") else w)
                    if gain > budget:
                        continue
                    if not best or gain > best[0]:
                        best = (gain, rm["id"], side, room_for)
            if best:
                _, rid, side, d = best
                x, y, w, h = boxes[rid]
                boxes[rid] = {"l": [x - d, y, w + d, h], "r": [x, y, w + d, h], "t": [x, y - d, w, h + d], "b": [x, y, w, h + d]}[side]
                budget -= best[0]
                changed = True


def reachable(layout: Dict[str, Any], door=0.9) -> List[str]:
    """Independent check: rooms not reachable from the front door / stair by doors through circulation rooms."""
    rooms = layout["rooms"]
    def touch(a, b):
        if a["floor"] != b["floor"]:
            return False
        ox = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
        oy = min(a["y"] + a["d"], b["y"] + b["d"]) - max(a["y"], b["y"])
        return (abs(ox) < 1e-3 and oy >= door - 1e-3) or (abs(oy) < 1e-3 and ox >= door - 1e-3)
    passable = set(CIRC) | {"stair", "porch"}
    start = [rm for rm in rooms if rm["type"] in ("porch", "entrance", "living") and rm["y"] < 1e-3 and rm["floor"] == min(r["floor"] for r in rooms)]
    seen = {id(x) for x in start}
    todo = list(start)
    stairs = [rm for rm in rooms if rm["type"] == "stair"]
    while todo:
        a = todo.pop()
        nxt = [b for b in rooms if id(b) not in seen and touch(a, b)]
        if a["type"] == "stair":
            nxt += [s for s in stairs if id(s) not in seen]
        for b in nxt:
            seen.add(id(b))
            if b["type"] in passable or b["type"].startswith("bedroom"):  # attached baths and balconies open off bedrooms
                todo.append(b)
    return [rm["id"] for rm in rooms if id(rm) not in seen and rm["type"] not in ("utility",)]


if __name__ == "__main__":  # self-check: a 40x60 G+1 family brief solves with every guarantee
    import time
    b = Brief(plot_width_ft=40, plot_depth_ft=60, floors_wanted=2, couples=1, elder_couples=1, kids=2, store_room=True, puja="nook",
              styles=["indian_contemporary"])
    rng = random.Random(3)
    st = generator.strategies(b, pack.rules(40 * pack.FT, 60 * pack.FT, b.road_width_m, b.city))[0]
    t0 = time.time()
    c = solve(b, st, rng, step_m=1.5)
    assert c, "no solution"
    ids = {x["id"] for x in c["layout"]["rooms"]}
    assert {"store", "puja"} <= ids, c["layout"]["dropped"]
    assert not reachable(c["layout"]), reachable(c["layout"])
    print(f"{time.time() - t0:.1f}s", len(ids), "rooms; dropped", c["layout"]["dropped"])
    for x in sorted(c["layout"]["rooms"], key=lambda x: (x["floor"], x["y"], x["x"])):
        print(x["floor"], f"{x['id']:16s}", x["x"], x["y"], x["w"], x["d"])
