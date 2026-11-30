import random

from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import derive, generator, pack, solver


def test_services_follow_the_rules():
    b = Brief(plot_width_ft=40, plot_depth_ft=60, road_width_m=9, floors_wanted=2, styles=["indian_contemporary"])
    r = pack.rules(40 * pack.FT, 60 * pack.FT, 9, "mumbai")
    c = solver.solve(b, generator.strategies(b, r)[0], random.Random(0))
    t = HouseTwin(house_id="t")
    derive.apply(t, b, c)
    m = t.mep_routes
    lighting = [x for x in m["circuits"] if x["kind"] == "lighting"]
    assert lighting and all(x["load_w"] <= 800 and len(x["points"]) <= 10 for x in lighting)  # NBC 10 points / 800 W
    assert all(len(x["points"]) <= 2 for x in m["circuits"] if x["kind"] == "power")
    assert all(x.get("circuit") for f in m["floors"].values() for x in f["fixtures"] if x["kind"] in ("light", "fan", "socket", "ac", "geyser"))
    assert m["storage"]["overhead_tank_l"] >= m["storage"]["demand_l_day"]
    assert len(m["vents"]) == len(m["stacks"])
    assert all(min(col.size_mm, col.size_y_mm) >= 300 for col in t.structure.columns)  # IS 13920 cl. 7.1.1, zone III
