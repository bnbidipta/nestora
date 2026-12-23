"""
Door and window schedule and area statement, as on an architect's drawing set.
- Schedule: openings of the same kind and size share a type tag (D1, D2.. doors and archways, W1.. windows, V1..
  ventilators, MD for the street door), with size (W x H, sill), count and where they are.
- Area statement: per floor built-up (FSI) and open areas (parking, courtyard, void, deck, balconies), totals, plot
  area, FSI used and ground coverage. Square metres and square feet; rounded only here, at display.
"""
from collections import defaultdict
from typing import Any, Dict, List

from backend.app.services import generator, names

SQFT = 10.7639
PREFIX = {"door": "D", "archway": "D", "window": "W", "vent": "V"}


def schedule(geo) -> Dict[str, Any]:
    """{'types': [...], 'tag_of': {opening id: tag}} for the geometry's openings."""
    groups: Dict[tuple, List[Any]] = defaultdict(list)
    street = {o.id for o in geo.openings if o.kind == "door" and o.floor == min((x.floor for x in geo.openings), default=0)
              and None in o.connects}
    for o in geo.openings:
        main = o.id in street
        key = ("MD" if main else PREFIX.get(o.kind, "D"), round(o.width_m, 2), round(o.height_m, 2), round(o.sill_m, 2))
        groups[key].append(o)
    types, tag_of, n = [], {}, defaultdict(int)
    for key in sorted(groups, key=lambda k: ("MDWV".index(k[0][0]) if k[0] != "MD" else -1, -k[1] * k[2])):
        p, w, h, sill = key
        n[p] += 1
        tag = p if p == "MD" and n[p] == 1 else f"{p}{n[p]}"
        ops = groups[key]
        where = sorted({names.display(r) for o in ops for r in o.connects if r})
        types.append({"tag": tag, "kind": ops[0].kind, "width_m": w, "height_m": h, "sill_m": sill, "count": len(ops),
                      "width_ft_in": ft_in(w), "height_ft_in": ft_in(h), "where": where})
        for o in ops:
            tag_of[o.id] = tag
    return {"types": types, "tag_of": tag_of}


def ft_in(m: float) -> str:
    """3'-0" style, to the nearest inch."""
    inches = round(m / 0.0254)
    return f"{inches // 12}'-{inches % 12}\""


def area_statement(geo, plot_w_m: float, plot_d_m: float) -> Dict[str, Any]:
    """Built-up and open areas per floor (m2 and sqft), FSI used and ground coverage."""
    floors: Dict[int, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for sp in geo.spaces:
        a = sp.w * sp.d
        part = "built_up" if sp.type not in generator.NON_FSI + ("balcony", "terrace") else sp.type
        floors[sp.floor][part] += a
    plot = plot_w_m * plot_d_m
    rows, total = [], 0.0
    for f in sorted(floors):
        d = floors[f]
        total += d["built_up"]
        rows.append({"floor": f, "built_up_m2": round(d["built_up"], 1), "built_up_sqft": round(d["built_up"] * SQFT),
                     "open": {k: {"m2": round(v, 1), "sqft": round(v * SQFT)} for k, v in d.items() if k != "built_up" and v > 0}})
    ground = floors[min(floors)]["built_up"] + floors[min(floors)].get("porch", 0) if floors else 0.0
    return {"floors": rows, "total_built_up_m2": round(total, 1), "total_built_up_sqft": round(total * SQFT),
            "plot_m2": round(plot, 1), "plot_sqft": round(plot * SQFT), "fsi_used": round(total / plot, 3) if plot else None,
            "ground_coverage": round(ground / plot, 3) if plot else None}


if __name__ == "__main__":  # self-check: same-size openings share a tag; the street door is MD
    from types import SimpleNamespace as N
    ops = [N(id="a", kind="door", floor=0, width_m=1.0, height_m=2.1, sill_m=0, connects=["living", None]),
           N(id="b", kind="door", floor=0, width_m=0.9, height_m=2.1, sill_m=0, connects=["bedroom", "passage"]),
           N(id="c", kind="door", floor=1, width_m=0.9, height_m=2.1, sill_m=0, connects=["bedroom_2", "passage"]),
           N(id="d", kind="window", floor=0, width_m=1.5, height_m=1.2, sill_m=0.9, connects=["living", None])]
    s = schedule(N(openings=ops))
    assert s["tag_of"]["a"] == "MD" and s["tag_of"]["b"] == s["tag_of"]["c"] == "D1" and s["tag_of"]["d"] == "W1", s
    assert ft_in(0.9144) == "3'-0\"" and ft_in(2.74) == "9'-0\""
    print("ok", [t["tag"] for t in s["types"]])
