"""
Test houses for the style-LoRA gate: one house per style, built from that style's own look (its best-fitting archetype,
roof form, pitch, porch and exterior defaults) on the 40x60 ft bake-off plot, so a style is judged on a shape it can
actually appear on. Writes frontend/public/_style_twins.json for the dev-bake page, which renders guide + depth.
Usage: python scripts/style_test_houses.py farmhouse georgian ...
"""
import copy
import json
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from backend.app.models.twin import Geometry  # noqa: E402
from backend.app.services import derive, geometry, look  # noqa: E402

FT = 0.3048


def house(base, style_id):
    st = derive.styles()[style_id]
    m = base["metadata"]
    w = look.prior(st)["w"]
    cand = {"id": f"test_{style_id}", "floors": len(base["floors"]),
            "look_archetype": look.ARCHETYPES[max(range(4), key=lambda i: w[i])],
            "envelope": {"width_m": m["envelope_width_ft"] * FT, "depth_m": m["envelope_depth_ft"] * FT},
            "rules": {"max_height_m": 15.0, "setback_front_m": m["setback_front_m"], "setback_side_m": m["setback_side_m"],
                      "setback_rear_m": m["setback_rear_m"]}}
    t = copy.deepcopy(base)
    t["metadata"]["look"] = look.build(SimpleNamespace(styles=[style_id], exterior={}), cand, st)
    t["style"].update(primary_style=style_id, secondary_style=None)
    if t["metadata"]["look"]["facade"]["symmetric"] and t.get("geometry"):  # as derive.apply does for a real design
        g = Geometry(**t["geometry"])
        geometry.symmetric_front(g)
        t["geometry"] = g.model_dump()
    return t


def main():
    pub = os.path.join(ROOT, "frontend", "public")
    base = json.load(open(os.path.join(pub, "_bake_twins.json"), encoding="utf-8"))["court_40x60"]
    out = {f"house_{s}": house(base, s) for s in sys.argv[1:]}
    json.dump(out, open(os.path.join(pub, "_style_twins.json"), "w", encoding="utf-8"))
    for k, t in out.items():
        lk = t["metadata"]["look"]
        print(k, lk["archetype"], lk["roof"]["form"], lk["roof"]["pitch_deg"], lk["exterior"]["entrance"], lk["exterior"]["roof_material"])


if __name__ == "__main__":
    main()
