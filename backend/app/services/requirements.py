"""
What the family asked for versus what a candidate actually contains: one check used by the options board, ranking,
selection, every edit, what-if and export, so they can never disagree (HANDOFF.md, PR 1).

Each item: {id, priority, requested, observed, status (met|unmet), evidence, source}.
- priority: "required" when the family set the input themselves (brief.sources says user or site, or a legacy brief
  without sources), "preferred" for defaults they never touched; brief.priorities can demote an item to preferred.
- A room counts only when it is on a usable route (solver.reachable): a bathroom nobody can walk to is not a bathroom.
- Law and physical safety are not in here: the Judge and the route screen are never waivable.
route_blocked lists rooms the screen cannot reach (balconies excepted); such a candidate is never eligible.
ponytail: reachability is the shared-wall screen until explicit doors exist (PR 3); car bays are counted from the
porch rectangle, approach not checked until PR 2 (access_checked: false).
"""
from typing import Any, Dict, List

from backend.app.models.brief import Brief

CAR_W, CAR_L = 2.7, 5.0  # m per bay, as the program sizes the porch
HOUSEHOLD = ("bedrooms", "couples", "singles", "adults", "kids", "elders", "elder_couples", "elder_singles")
FAMILY_BEDS = ("bedroom", "bedroom_master", "bedroom_elder")


def _bays(rooms: List[Dict[str, Any]]) -> int:
    n = 0
    for p in (r for r in rooms if r["type"] == "porch"):
        w, d = p["w"], p["d"]
        n += max(int((w + 1e-6) // CAR_W) if d >= CAR_L - 1e-6 else 0, int((d + 1e-6) // CAR_W) if w >= CAR_L - 1e-6 else 0)
    return n


def check(brief: Brief, cand: Dict[str, Any], tradition_veto: bool = False) -> Dict[str, Any]:
    from backend.app.services import solver
    rooms = cand["layout"]["rooms"]
    strat = cand["strategy"]
    unreached = set(solver.reachable(cand["layout"]))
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
    if brief.parking == "car":
        bays = _bays(rooms) if strat.get("parking") == "car" or strat.get("stilt") else 0
        add("household.car_count", ("parking", "cars"), brief.cars, bays, bays >= brief.cars, ["porch_rect"], access_checked=False)
    elif brief.parking == "two_wheeler":
        add("household.parking", ("parking",), "two-wheeler", strat.get("parking"), strat.get("parking") in ("two_wheeler", "car"), ["strategy"])
    for rid, fields, want, pred in (
            ("room.study", ("wfh_people",), bool(brief.wfh_people), lambda r: r["type"] == "study"),
            ("room.laundry", ("laundry",), brief.laundry, lambda r: r["type"] == "laundry"),
            ("room.puja", ("puja",), brief.puja != "none", lambda r: r["type"] == "puja"),
            ("room.guest", ("guest_room",), brief.guest_room, lambda r: r["id"] == "bedroom_guest"),
            ("room.help", ("help_room",), brief.help_room, lambda r: r["type"] == "help"),
            ("room.store", ("store_room",), brief.store_room, lambda r: r["type"] == "store")):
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
        "route_start": next((r["id"] for r in rooms if r["type"] in ("porch", "entrance", "living") and r["y"] < 1e-3), None),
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
    if i == "parking":
        return f"Two-wheeler parking asked, {item['observed']} here"
    if item["id"].startswith("tradition."):
        return f"{i.replace('_', ' ').title()} kept strictly was asked; this design relaxes it"
    return f"{i.replace('_', ' ').capitalize()} asked, not in this design"
