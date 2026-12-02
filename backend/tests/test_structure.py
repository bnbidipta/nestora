"""Structural design: formulas against hand values, the frame solver against a textbook case, and a whole house."""
import math
import random

from backend.app.models.brief import Brief
from backend.app.models.twin import HouseTwin
from backend.app.services import derive, generator, pack, solver
from backend.app.services.engines import structure as st


def test_formulas_match_hand_values():
    # Ast for Mu 100 kN m on 230 x d 400, M25 / Fe 500 (IS 456 Annex G): about 674 mm2
    assert abs(st.ast_required(100, 230, 400, 25, 500) - 674) < 5
    assert abs(st.mu_lim(230, 400, 25) - 122.4) < 0.5          # 0.133 fck b d^2
    assert abs(st.tau_c(1.0, 25) - 0.64) < 0.03                 # IS 456 Table 19
    assert abs(st.tau_c(0.25, 25) - 0.36) < 0.03
    assert st.slab_coeffs(1.0)[:2] == (0.032, 0.024)            # IS 456 Table 26 interior panel, ly/lx = 1


def test_fixed_beam_moment_matches_wl2_over_12():
    from Pynite import FEModel3D
    m = FEModel3D()
    m.add_node("A", 0, 0, 0); m.add_node("B", 5, 0, 0)
    m.add_material("C", 25e6, 1e7, 0.2, 25)
    m.add_section("s", 0.1, 1e-3, 2e-3, 1e-3)
    m.add_member("b", "A", "B", "C", "s")
    for n in "AB":
        m.def_support(n, True, True, True, True, True, True)
    m.add_member_dist_load("b", "FY", -20, -20, case="D")
    m.add_load_combo("D", {"D": 1.0})
    m.analyze(check_statics=False)
    end = max(abs(m.members["b"].min_moment("Mz", "D")), abs(m.members["b"].max_moment("Mz", "D")))
    assert abs(end - 20 * 25 / 12) / (20 * 25 / 12) < 0.05


def _house(floors=2):
    b = Brief(plot_width_ft=40, plot_depth_ft=60, road_width_m=9, floors_wanted=floors)
    r = pack.rules(40 * pack.FT, 60 * pack.FT, 9, "mumbai")
    c = solver.solve(b, generator.strategies(b, r)[0], random.Random(0))
    t = HouseTwin(house_id="t")
    derive.apply(t, b, c)
    return t, {**r, **pack.structural()}


def test_whole_house_design_is_consistent():
    t, r = _house()
    d = st.design(t, r)
    assert d["status"] == "done" and d["soil"]["assumed"]
    assert d["beams"] and d["columns"] and d["footings"] and d["slabs"]
    assert all(b["shear_ok"] for b in d["beams"])
    assert all(c["b_mm"] >= 300 and c["D_mm"] >= 300 for c in d["columns"])                 # IS 13920 minimum
    assert all(0.8 <= c["steel_pct"] <= 4.0 for c in d["columns"])
    assert all(f["pressure_kn_m2"] <= f["sbc_kn_m2"] + 1e-6 for f in d["footings"])
    assert d["loads"]["seismic"]["Vb_kn"] > 0 and d["loads"]["seismic"]["Z"] == 0.16
    bbs = d["bbs"]
    assert math.isclose(bbs["total_kg"], sum(x["kg"] for x in bbs["rows"]), abs_tol=1.0)
    assert math.isclose(bbs["total_kg"], sum(bbs["kg_by_dia"].values()), abs_tol=0.5)
    # a stronger soil never needs bigger footings
    strong = st.design(t, r, 300)
    assert sum(f["side_m"] for f in strong["footings"]) <= sum(f["side_m"] for f in d["footings"])


def test_dxf_has_structural_sheets():
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.services.repository import HouseTwinRepository
    t, r = _house(1)
    t.house_id = "struct-dxf"
    t.structural_design = st.design(t, r)
    HouseTwinRepository.save(t)
    body = TestClient(app).get("/api/v1/house/struct-dxf/export/dxf").text
    assert "S_BEAMS" in body and "S_FOOTINGS" in body and "BAR BENDING SCHEDULE" in body
