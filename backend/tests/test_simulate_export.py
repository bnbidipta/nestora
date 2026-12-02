"""EnergyPlus model export (scripts/simulate.py) checked without EnergyPlus: names, paired walls, windows, rain, comfort."""
import glob
import importlib.util
import math
import os
import random
import re

from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import derive, generator, pack, solver

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("simulate", os.path.join(ROOT, "scripts", "simulate.py"))
sim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sim)


def _twin():
    b = Brief(plot_width_ft=40, plot_depth_ft=60, road_width_m=9, floors_wanted=2)
    r = pack.rules(40 * pack.FT, 60 * pack.FT, 9, "mumbai")
    c = solver.solve(b, generator.strategies(b, r)[0], random.Random(0))
    t = HouseTwin(house_id="t")
    derive.apply(t, b, c)
    return t.model_dump(mode="json")


def _objects(idf):
    return [[f.strip() for f in o.replace("\n", " ").split(",")] for o in idf.split(";") if o.strip()]


def _area(pts):
    # polygon area in 3D (Newell)
    n = [0.0, 0.0, 0.0]
    for (x1, y1, z1), (x2, y2, z2) in zip(pts, pts[1:] + pts[:1]):
        n[0] += (y1 - y2) * (z1 + z2); n[1] += (z1 - z2) * (x1 + x2); n[2] += (x1 - x2) * (y1 + y2)
    return math.sqrt(sum(c * c for c in n)) / 2


def test_model_is_consistent():
    twin = _twin()
    for cooled in (False, True):
        idf, names = sim.build_idf(twin, cooled=cooled)
        objs = _objects(idf)
        surf = {o[1]: o for o in objs if o[0] == "BuildingSurface:Detailed"}
        fen = {o[1]: o for o in objs if o[0] == "FenestrationSurface:Detailed"}
        allnames = [o[1] for o in objs if o[0] in ("BuildingSurface:Detailed", "FenestrationSurface:Detailed", "Zone")]
        assert len(allnames) == len(set(allnames)), "duplicate names"
        assert all(len(n) <= 100 and re.fullmatch(r"[\w:>.\-]+", n) for n in allnames)
        pts = lambda o, k: [tuple(map(float, o[i:i + 3])) for i in range(k, len(o) - 2, 3)]
        for n, o in surf.items():
            if o[6] == "Surface":
                other = surf[o[7]]
                assert other[7] == n and abs(_area(pts(o, 12)) - _area(pts(other, 12))) < 0.05
        for n, o in fen.items():
            if o[2] == "Door":
                assert fen[o[5]][5] == n
            assert o[4] in surf and _area(pts(o, 9)) < _area(pts(surf[o[4]], 12))
        zones = {o[1] for o in objs if o[0] == "Zone"}
        assert zones and all(any(s[4] == z and s[2] == "Floor" for s in surf.values()) for z in zones)
        if not cooled:
            assert names["windows"] and names["doors"] and "AirflowNetwork:SimulationControl" in idf
        else:
            assert "HVACTemplate:Zone:IdealLoadsAirSystem" in idf and "AirflowNetwork" not in idf


def test_comfort_and_rain(tmp_path):
    up = sim.adaptive_upper([30.0] * 24 * 10)
    assert abs(up[-1] - (0.31 * 30 + 17.8 + 3.5)) < 1e-9
    rows = ["x"] * 8
    for h in range(10):  # 10 rainy hours, 2 mm each, wind 5 m/s from the east
        r = ["0"] * 35
        r[20], r[21], r[33] = "90", "5", "2"
        rows.append(",".join(r))
    p = tmp_path / "w.epw"
    p.write_text("\n".join(rows))
    res = sim.driving_rain(str(p), "East")
    assert res["available"] and res["worst_face"] == "front" and res["faces_l_m2"]["back"] == 0
    assert abs(res["faces_l_m2"]["front"] - 10 * 2 / 9 * 5 * 2 ** (8 / 9)) < 0.1


def test_real_weather_file_if_present():
    files = glob.glob(os.path.join(ROOT, "data", "weather", "*.epw"))
    if not files:
        return  # weather files are not in git; CI downloads one in the simulation job
    res = sim.driving_rain(files[0], "West")
    assert "available" in res
