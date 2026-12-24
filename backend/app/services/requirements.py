"""
What the family asked for versus what a candidate actually contains: one check used by the options board, ranking,
selection, every edit, what-if and export, so they can never disagree (HANDOFF.md, PR 1).

Each item: {id, priority, requested, observed, status (met|unmet), evidence, source}.
- priority: "required" when the family set the input themselves (brief.sources says user or site, or a legacy brief
  without sources), "preferred" for defaults they never touched; brief.priorities can demote an item to preferred.
- A room counts only when it is on a usable route: a door path from the street through placed openings
  (services/geometry.py). A bathroom nobody can walk to is not a bathroom.
- Law and physical safety are not in here: the Judge and the route screen are never waivable.
route_blocked lists rooms the screen cannot reach (balconies excepted); such a candidate is never eligible.
"""
from typing import Any, Dict, List

from backend.app.models.brief import Brief

CAR_W, CAR_L = 2.7, 5.0  # m per bay, as the program sizes the porch (generator.BAY_W / BAY_L)
FT = 0.3048
RAMP = 12.0  # 1:12 ramp for a wheelchair or walker (NBC 2016 Part 3 / accessibility guidelines; unverified)
LANDING_M = 1.5
RAMP_W = 1.2  # clear ramp width
HOUSEHOLD = ("bedrooms", "couples", "singles", "adults", "kids", "elders", "elder_couples", "elder_singles")
FAMILY_BEDS = ("bedroom", "bedroom_master", "bedroom_elder")


def _bays(rooms: List[Dict[str, Any]]) -> int:
    """Car positions the porch rectangles hold, in either orientation (no access check): legacy count."""
    n = 0
    for p in (r for r in rooms if r["type"] == "porch"):
        w, d = p["w"], p["d"]
        n += max(int((w + 1e-6) // CAR_W) if d >= CAR_L - 1e-6 else 0, int((d + 1e-6) // CAR_W) if w >= CAR_L - 1e-6 else 0)
    return n


def parking(brief: Brief, cand: Dict[str, Any], twin=None) -> Dict[str, Any]:
    """Cars that can actually get in and out (HANDOFF PR 2): bays on their own axes, driven in from the front setback.
    - a bay counts only if the porch opens onto the frontage (its front edge on the setback line);
    - with a surveyed gate (brief.gate_ft), only the bay columns the gate lines up with count;
    - a column standing inside the bay (from the structural grid) blocks it;
    - tandem positions count only when the family doesn't need each car to leave on its own.
    Fitting a rectangle is not access: `access` says what was checked and what was assumed."""
    if brief.parking_place == "open_drive":
        return open_drive(brief, cand)
    rooms = cand["layout"]["rooms"]
    env = cand.get("envelope") or {}
    plot_w = brief.plot_width_ft * FT
    side = max(0.0, (plot_w - env.get("width_m", plot_w)) / 2)
    out = {"cars": 0, "positions": 0, "arrangement": None, "access": [], "blocked": []}
    for p in (r for r in rooms if r["type"] == "porch"):
        cols = int((p["w"] + 1e-6) // CAR_W) if p["d"] >= CAR_L - 1e-6 else 0
        rows = int((p["d"] + 1e-6) // CAR_L) if cols else 0
        out["positions"] += cols * rows
        out["arrangement"] = "side_by_side" if rows <= 1 else "tandem"
        if p["y"] > 1e-3 and not cand["strategy"].get("stilt"):
            out["blocked"].append(f"{p['id']} does not open onto the front setback")
            continue
        usable = cols
        if brief.gate_ft:
            g0, g1 = sorted(v * FT for v in brief.gate_ft)
            overlap = min(g1, side + p["x"] + p["w"]) - max(g0, side + p["x"])
            usable = min(cols, max(0, int((overlap + 0.3 + 1e-6) // CAR_W)))
            out["access"].append("gate_surveyed")
            if usable < cols:
                out["blocked"].append(f"the gate lines up with {usable} of {cols} bay(s)")
        else:
            out["access"].append("gate_assumed")
        if twin is not None:
            m = 0.15
            for c in twin.structure.columns:
                cx, cy = c.x * FT, c.y * FT
                if p["x"] + m < cx < p["x"] + p["w"] - m and p["y"] + m < cy < p["y"] + p["d"] - m:
                    usable = 0
                    out["blocked"].append(f"a column at ({c.x:.1f}, {c.y:.1f}) ft stands inside {p['id']}")
            out["access"].append("columns_checked")
        out["cars"] += usable * (1 if brief.independent_cars else rows)
    return out


DRIVE_GAP_M = 1.0  # clear between a parked car and the house
DRIVE_SHARE = 0.6  # of the plot's width given to the drive; the rest is path and garden


def open_drive(brief: Brief, cand: Dict[str, Any]) -> Dict[str, Any]:
    """Cars on an open drive in the front yard: bays across part of the frontage, as deep as the front setback allows
    (a car's length plus a gap from the house, tandem behind only if the family allows it)."""
    depth = float((cand.get("rules") or {}).get("setback_front_m") or 0)
    cols = int(brief.plot_width_ft * FT * DRIVE_SHARE // CAR_W)
    rows = max(0, int((depth - DRIVE_GAP_M + 1e-6) // CAR_L))
    cars = cols * (rows if not brief.independent_cars else min(rows, 1))
    blocked = [] if rows else [f"the front setback is {depth:.1f} m; an open drive needs {CAR_L + DRIVE_GAP_M:.1f} m"]
    return {"cars": cars, "positions": cols * rows, "arrangement": "open_drive", "access": ["open_drive", "gate_assumed"],
            "blocked": blocked, "drive": {"cols": cols, "rows": rows, "depth_m": depth}}


def street_route(brief: Brief, cand: Dict[str, Any]) -> Dict[str, Any]:
    """Step-free entry from the street at actual levels: a 1:12 ramp up to the plinth, plus a landing, must fit in the
    front setback beside the drive (or along it). Levels are the plinth policy until a survey gives them."""
    plinth = 0.9 if brief.flood_prone else 0.45
    run = plinth * RAMP  # ramp length, landings apart
    rooms = cand["layout"]["rooms"]
    front = (cand.get("rules") or {}).get("setback_front_m", 0.0)
    drive = sum(r["w"] for r in rooms if r["type"] == "porch" and r["y"] < 1e-3)
    across = brief.plot_width_ft * FT - drive  # front setback beside the drive
    # straight along the frontage (a landing at the top), or a two-run switchback when the setback is deep enough for
    # two ramp widths (a turning landing at each end)
    straight = max(across, front) - LANDING_M
    switchback = 2 * (across - 2 * LANDING_M) if front >= 2 * RAMP_W else 0.0
    avail = max(straight, switchback, 0.0)
    door = any(r["type"] in ("entrance", "living") and r["y"] < 1e-3 for r in rooms if r["floor"] == min(x["floor"] for x in rooms))
    fits = door and avail >= run - 1e-6
    return {"plinth_m": plinth, "ramp_run_m": round(run, 2), "available_m": round(avail, 2), "front_door": door,
            "shape": "switchback" if switchback > straight else "straight", "fits": fits, "levels": "assumed (plinth policy)"}


def check(brief: Brief, cand: Dict[str, Any], tradition_veto: bool = False, twin=None) -> Dict[str, Any]:
    from backend.app.services import geometry
    rooms = cand["layout"]["rooms"]
    strat = cand["strategy"]
    geo = twin.geometry if twin is not None and twin.geometry is not None else geometry.build(brief, cand)
    unreached = set(geometry.unreached(geo))
    main = next((o for o in geo.openings if None in o.connects and o.kind == "door"), None)
    ok = [r for r in rooms if r["id"] not in unreached]
    has = lambda pred: [r for r in ok if pred(r)]
    src_of = brief.sources or {}
    items: List[Dict[str, Any]] = []

    def add(rid: str, fields, requested, observed, met: bool, evidence: List[str], **extra):
        user = not src_of or any(src_of.get(f) in ("user", "site") for f in fields)
        src = next((src_of[f] for f in fields if src_of.get(f) in ("user", "site")), "user" if not src_of else "default")
        pr = brief.priorities.get(rid) or ("required" if user else "preferred")
        items.append({"id": rid, "priority": pr, "requested": requested, "observed": observed,
                      "status": "met" if met else "unmet", "evidence": evidence, "source": src, **extra})

    floors = cand.get("floors", strat.get("floors"))
    add("household.storeys", ("floors_wanted",), brief.floors_wanted, floors,
        floors == brief.floors_wanted and not strat.get("stilt"), ["strategy"], stilt=bool(strat.get("stilt")))
    beds = len(has(lambda r: r["type"] in FAMILY_BEDS and r["id"] != "bedroom_guest" and not r["id"].startswith("rental")))
    add("household.bedrooms", HOUSEHOLD, brief.bedrooms_needed, beds, beds >= brief.bedrooms_needed, ["rooms", "route_screen"])
    if brief.bathrooms:
        baths = len(has(lambda r: r["type"] == "toilet" and not r["id"].startswith("rental")))
        add("household.bathrooms", ("bathrooms",), brief.bathrooms, baths, baths >= brief.bathrooms, ["rooms", "route_screen"])
    if brief.elders:
        ground = min((r["floor"] for r in rooms), default=0)
        good = {r["id"] for r in has(lambda r: r["id"] in ("bedroom_elder", "toilet_elder") and r["floor"] == ground)}
        add("elder.ground_bedroom_route", ("elders", "elder_couples", "elder_singles"), "bedroom and bath on the ground floor, reachable",
            sorted(good) or "none", {"bedroom_elder", "toilet_elder"} <= good, ["rooms", "route_screen"])
        st = street_route(brief, cand)
        add("elder.street_route", ("elders", "elder_couples", "elder_singles"), f"step-free from the street (ramp 1:{RAMP:g})",
            f"{st['ramp_run_m']} m ramp needs room; {st['available_m']} m available", st["fits"], ["levels", "front_setback"], **st)
    if brief.parking == "car":
        pk = parking(brief, cand, twin) if strat.get("parking") == "car" or strat.get("stilt") else \
            {"cars": 0, "positions": 0, "arrangement": None, "access": [], "blocked": ["no car parking in this design"]}
        add("household.car_count", ("parking", "cars", "independent_cars", "gate_ft"), brief.cars, pk["cars"], pk["cars"] >= brief.cars,
            ["porch_rect", *pk["access"]], arrangement=pk["arrangement"], positions=pk["positions"], blocked=pk["blocked"],
            access_checked="gate_surveyed" in pk["access"])
    elif brief.parking == "two_wheeler":
        add("household.parking", ("parking",), "two-wheeler", strat.get("parking"), strat.get("parking") in ("two_wheeler", "car"), ["strategy"])
    for rid, fields, want, pred in (
            ("room.study", ("wfh_people",), bool(brief.wfh_people), lambda r: r["type"] == "study"),
            ("room.laundry", ("laundry",), brief.laundry, lambda r: r["type"] == "laundry"),
            ("room.puja", ("puja",), brief.puja != "none", lambda r: r["type"] == "puja"),
            ("room.guest", ("guest_room",), brief.guest_room, lambda r: r["id"] == "bedroom_guest"),
            ("room.help", ("help_room",), brief.help_room, lambda r: r["type"] == "help"),
            ("room.store", ("store_room",), brief.store_room, lambda r: r["type"] == "store"),
            ("room.dress", ("master_dressing", "dressing_all"), brief.master_dressing or brief.dressing_all, lambda r: r["type"] == "dress"),
            ("room.mud", ("mud_room",), brief.mud_room, lambda r: r["type"] == "mud"),
            ("room.pantry", ("pantry",), brief.pantry, lambda r: r["type"] == "pantry"),
            ("room.working_kitchen", ("working_kitchen",), brief.working_kitchen, lambda r: r["type"] == "kitchen_work"),
            ("room.gym", ("gym",), brief.gym, lambda r: r["type"] == "gym"),
            ("room.deck", ("deck",), brief.deck, lambda r: r["type"] == "deck"),
            ("space.courtyard", ("courtyard",), brief.courtyard, lambda r: r["type"] in ("courtyard", "void")),
            ("space.double_height", ("double_height_living",), brief.double_height_living, lambda r: r["type"] == "void")):
        if want:
            n = len(has(pred))
            add(rid, fields, True, n > 0, n > 0, ["rooms", "route_screen"])
    for name, mode in (brief.traditions or {}).items():
        if mode == "strict":
            add(f"tradition.{name}", ("traditions",), "strict", "relaxed" if tradition_veto else "kept", not tradition_veto, ["traditions"])

    blocked = sorted(r["id"] for r in rooms if r["id"] in unreached and r["type"] != "balcony")
    unmet = [i for i in items if i["status"] == "unmet"]
    return {
        "requirements": items,
        "meets_brief": not any(i["priority"] == "required" for i in unmet),
        "requires_acceptance": any(i["priority"] == "required" for i in unmet),
        "unmet_required": [i["id"] for i in unmet if i["priority"] == "required"],
        "route_blocked": blocked,
        "route_start": main.connects[0] if main else next((r["id"] for r in rooms if r["type"] == "porch"), None),
    }


def describe(item: Dict[str, Any]) -> str:
    """One line a family can read: '2 cars asked, 0 here'."""
    i = item["id"].split(".", 1)[1]
    names = {"car_count": "cars", "bedrooms": "bedrooms", "bathrooms": "bathrooms", "storeys": "storeys"}
    if i in names:
        extra = " (with stilt parking)" if item.get("stilt") else ""
        return f"{item['requested']} {names[i]} asked, {item['observed']} here{extra}"
    if i == "ground_bedroom_route":
        return "Elder's bedroom and bath not both on the ground floor and reachable"
    if i == "street_route":
        return (f"No step-free way in from the street: a {item.get('ramp_run_m')} m ramp to the {item.get('plinth_m')} m plinth "
                f"doesn't fit ({item.get('available_m')} m available)" if item.get("front_door") else "No front door at the street side")
    if i == "car_count" and item.get("blocked"):
        return f"{item['requested']} cars asked, {item['observed']} can get in and out here ({'; '.join(item['blocked'])})"
    if i == "parking":
        return f"Two-wheeler parking asked, {item['observed']} here"
    if item["id"].startswith("tradition."):
        return f"{i.replace('_', ' ').title()} kept strictly was asked; this design relaxes it"
    return f"{i.replace('_', ' ').capitalize()} asked, not in this design"
