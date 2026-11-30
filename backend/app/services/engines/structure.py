"""
Structural design of the RCC frame (IS 456:2000 limit state, IS 13920:2016 ductile detailing, loads from IS 875 and
IS 1893), on the column grid the quick estimate (services/derive.build_structure) lays out:
- Loads: slab self-weight, floor finish, walls on beams (230 mm outer, 115 mm inner brick), live load (IS 875-2),
  roof live or snow (IS 875-4, whichever is larger), wind (IS 875-3) and earthquake (IS 1893 equivalent static), with
  the IS 456 Table 18 load combinations.
- Analysis: a 3D frame (PyNite, MIT licence) with fixed bases; slabs carry load to beams by the two-way rules.
- Design: two-way slabs (IS 456 Annex D, interior-panel coefficients), beams for bending and shear, columns for axial
  load and bending in both directions, isolated footings (or a raft) on the soil's safe bearing capacity, with the
  IS 13920 detailing limits (minimum sizes and bars, confining ties near joints).
- Output: every member's size, steel and checks; a bar-bending schedule with steel weights.
ponytail: one frame analysis per house with sections fixed from the estimate, then members re-sized locally when a
check fails (no re-analysis loop); column design uses a simplified biaxial interaction, not SP 16 charts. It is a
design for a structural engineer to check and sign, not a stamped drawing.
"""
import math
from typing import Any, Dict, List, Tuple

FT = 0.3048
GAMMA_RCC, GAMMA_BRICK = 25.0, 19.0  # kN/m3
BARS = (8, 10, 12, 16, 20, 25)  # mm
MAX_COLUMNS, MAX_LEVELS = 100, 5


def _bar_area(d: float) -> float:
    return math.pi * d * d / 4


def _kg_per_m(d: float) -> float:
    return d * d / 162.0


def ast_required(mu_knm: float, b_mm: float, d_mm: float, fck: float, fy: float) -> float:
    """IS 456 Annex G.1.1(b): tension steel for a singly reinforced section (mm2); inf if over the limiting moment."""
    mu = abs(mu_knm) * 1e6
    k = 4.6 * mu / (fck * b_mm * d_mm * d_mm)
    if k >= 1:
        return math.inf
    return 0.5 * fck / fy * (1 - math.sqrt(1 - k)) * b_mm * d_mm


def mu_lim(b_mm: float, d_mm: float, fck: float) -> float:
    """Limiting moment (kN m) for Fe 500: 0.133 fck b d^2 (xu,max/d = 0.46)."""
    return 0.133 * fck * b_mm * d_mm * d_mm / 1e6


def tau_c(pt: float, fck: float) -> float:
    """IS 456 Table 19 design shear strength of concrete (N/mm2), by the formula behind the table."""
    pt = min(max(pt, 0.15), 3.0)
    beta = max(0.8 * fck / (6.89 * pt), 1.0)
    return 0.85 * math.sqrt(0.8 * fck) * (math.sqrt(1 + 5 * beta) - 1) / (6 * beta)


def pick_bars(ast: float, min_n: int = 2, choices=(12, 16, 20, 25), max_n: int = 6) -> Tuple[int, int]:
    """Fewest bars (at least min_n) of one size covering the area; (count, diameter)."""
    for d in choices:
        n = max(min_n, math.ceil(ast / _bar_area(d)))
        if n <= max_n:
            return n, d
    d = choices[-1]
    return max(min_n, math.ceil(ast / _bar_area(d))), d


def slab_coeffs(ratio: float) -> Tuple[float, float, float, float]:
    """IS 456 Table 26 interior panel: short-span negative/positive, long-span negative/positive moment coefficients."""
    r = min(max(ratio, 1.0), 2.0)
    t = (r - 1.0)  # 1.0 -> 2.0
    return 0.032 + t * 0.024, 0.024 + t * 0.019, 0.032, 0.024


def design_slab(lx: float, ly: float, w_kn_m2: float, fck: float, fy: float, cover: float) -> Dict[str, Any]:
    """lx short, ly long span (m); w factored load (kN/m2). Thickness from the deflection limit, steel per metre."""
    lx, ly = min(lx, ly), max(lx, ly)
    D = max(125, int(math.ceil((lx * 1000 / 32 + cover + 5) / 5) * 5))
    d = D - cover - 5
    one_way = ly / lx > 2
    if one_way:
        mx_neg = mx_pos = w_kn_m2 * lx * lx / 10
        my_neg = my_pos = 0.0
    else:
        a1, a2, a3, a4 = slab_coeffs(ly / lx)
        mx_neg, mx_pos, my_neg, my_pos = (a * w_kn_m2 * lx * lx for a in (a1, a2, a3, a4))
    ast_min = 0.0012 * 1000 * D  # IS 456 cl. 26.5.2.1 for HYSD bars

    def spacing(m, depth):
        a = max(ast_required(m, 1000, depth, fck, fy), ast_min)
        for dia in (8, 10, 12):
            s = min(1000 * _bar_area(dia) / a, 3 * depth, 300)
            if s >= 100:
                return {"dia": dia, "spacing_mm": int(s // 10 * 10), "ast_mm2_per_m": round(a)}
        return {"dia": 12, "spacing_mm": 100, "ast_mm2_per_m": round(a)}
    return {"lx_m": round(lx, 2), "ly_m": round(ly, 2), "thickness_mm": D, "one_way": one_way,
            "short_bottom": spacing(mx_pos, d), "short_top": spacing(mx_neg, d),
            "long_bottom": spacing(my_pos, d - 10), "long_top": spacing(my_neg, d - 10),
            "moments_knm_per_m": [round(x, 2) for x in (mx_neg, mx_pos, my_neg, my_pos)]}


def design_beam(span: float, b: int, D: int, m_hog: float, m_sag: float, v: float, fck: float, fy: float, cover: int) -> Dict[str, Any]:
    """Bending (top over supports, bottom at mid-span) and shear; deepened in 75 mm steps when over the limit."""
    notes = []
    while True:
        d = D - cover - 8 - 10
        if max(abs(m_hog), abs(m_sag)) <= mu_lim(b, d, fck) or D >= max(span * 1000 / 8, 750):
            break
        D += 75
        notes.append(f"deepened to {D} mm (over the limiting moment)")
    ast_min = max(0.85 * b * d / fy, 2 * _bar_area(12))  # IS 456 cl. 26.5.1.1; IS 13920: 2 bars of 12 mm top and bottom
    top = max(ast_required(m_hog, b, d, fck, fy), ast_min)
    bot = max(ast_required(m_sag, b, d, fck, fy), ast_min, top / 2)  # IS 13920 cl. 6.2.3: bottom >= half the top at joints
    nt, dt = pick_bars(top); nb, db = pick_bars(bot)
    pt = 100 * nb * _bar_area(db) / (b * d)
    vu = abs(v) * 1000
    tv, tc = vu / (b * d), tau_c(pt, fck)
    tmax = 0.62 * math.sqrt(fck)  # IS 456 Table 20 approx. (3.1 N/mm2 for M25)
    asv = 2 * _bar_area(8)
    need = max(vu - tc * b * d, 0)
    s = 0.87 * fy * asv * d / need if need > 0 else math.inf
    s_min_reinf = 0.87 * fy * asv / (0.4 * b)
    s_mid = int(min(s, s_min_reinf, d / 2, 300) // 25 * 25)
    s_end = int(min(s_mid, d / 4, 6 * min(dt, db), 100) // 25 * 25)  # IS 13920 cl. 6.3.5, over 2d from each face
    return {"b_mm": b, "D_mm": D, "top": f"{nt}-{dt}", "bottom": f"{nb}-{db}", "top_bars": [nt, dt], "bottom_bars": [nb, db],
            "ast_top_mm2": round(top), "ast_bottom_mm2": round(bot), "stirrups": f"2L-8 @ {s_end} c/c near supports, {s_mid} c/c mid-span",
            "stirrup_spacing_mm": [s_end, s_mid], "tau_v": round(tv, 2), "tau_c": round(tc, 2), "shear_ok": tv <= tmax,
            "m_hog_knm": round(m_hog, 1), "m_sag_knm": round(m_sag, 1), "v_kn": round(v, 1), "notes": notes}


def design_column(b: int, D: int, pu: float, mux: float, muy: float, h: float, fck: float, fy: float, cover: int) -> Dict[str, Any]:
    """Axial load with biaxial bending, simplified: an equivalent uniaxial moment, steel from the axial and the bending
    demand, 0.8-4% (IS 456 cl. 26.5.3.1, IS 13920 cl. 7.3); enlarged in 75 mm steps when over 4%."""
    notes = []
    emin = max(h * 1000 / 500 + D / 30, 20) / 1000  # IS 456 cl. 25.4 minimum eccentricity (m)
    while True:
        mx, my = max(abs(mux), pu * emin), max(abs(muy), pu * emin)
        mu = mx + my * (D / b) if D >= b else my + mx * (b / D)  # equivalent uniaxial about the stronger axis
        Dw = max(b, D)
        ag = b * D
        dd = cover + 8 + 8
        asc_axial = max((pu * 1000 - 0.4 * fck * ag) / (0.67 * fy - 0.4 * fck), 0)
        lever = (Dw - 2 * dd) / 1000
        asc_bend = max(mu - 0.1 * pu * Dw / 1000, 0) * 1e6 / (0.87 * fy * lever * 1000) * 2 / 1000 * 1000
        asc = max(asc_axial + asc_bend * 0.5, asc_bend, 0.008 * ag)
        if asc <= 0.04 * ag or max(b, D) >= 600:
            break
        b, D = b + 75, D + 75
        notes.append(f"enlarged to {b}×{D} mm (steel over 4%)")
    n, d = 4, 12
    for dia in (12, 16, 20, 25):
        n = max(4, math.ceil(asc / _bar_area(dia) / 2) * 2)
        d = dia
        if n <= 12:
            break
    tie_s = int(min(min(b, D), 16 * d, 300) // 25 * 25)
    conf_s = int(min(min(b, D) / 4, 6 * d, 100) // 25 * 25)  # IS 13920 cl. 8.1 special confining reinforcement
    conf_len = max(max(b, D), h * 1000 / 6, 450)
    return {"b_mm": b, "D_mm": D, "bars": f"{n}-{d}", "main_bars": [n, d], "asc_mm2": round(asc), "steel_pct": round(100 * n * _bar_area(d) / (b * D), 2),
            "ties": f"8 mm @ {conf_s} c/c over {conf_len:.0f} mm at each end, {tie_s} c/c between",
            "tie_spacing_mm": [conf_s, tie_s], "confining_length_mm": round(conf_len), "pu_kn": round(pu, 1),
            "mux_knm": round(abs(mux), 1), "muy_knm": round(abs(muy), 1), "notes": notes}


def design_footing(p_service: float, pu: float, col_b: int, col_D: int, sbc: float, fck: float, fy: float, cover: int) -> Dict[str, Any]:
    """Square isolated footing: area from the service load (+10% self-weight), depth from punching and one-way shear,
    steel from the moment at the column face (IS 456 cl. 34)."""
    side = math.ceil(math.sqrt(1.1 * p_service / sbc) * 10) / 10
    side = max(side, 1.0)
    qu = pu / (side * side)  # factored net upward pressure, kN/m2
    a = (side - min(col_b, col_D) / 1000) / 2
    d = 250
    tau = 0.25 * math.sqrt(fck)  # IS 456 cl. 31.6.3.1 punching
    while d < 1500:
        bo = 2 * ((col_b + d) + (col_D + d)) / 1000
        vp = pu - qu * ((col_b + d) / 1000) * ((col_D + d) / 1000)
        one_way = qu * side * max(a - d / 1000, 0)
        if vp * 1000 <= tau * bo * 1000 * d and one_way * 1000 <= tau_c(0.25, fck) * side * 1000 * d:
            break
        d += 25
    m = qu * side * a * a / 2
    ast = max(ast_required(m, side * 1000, d, fck, fy), 0.0012 * side * 1000 * (d + cover + 10))
    for dia in (10, 12, 16):
        s = side * 1000 * _bar_area(dia) / ast
        if s >= 100:
            break
    s = int(min(s, 300) // 10 * 10)
    return {"side_m": side, "depth_mm": d + cover + 10, "bars": f"{dia} mm @ {s} c/c both ways", "bar_dia": dia, "spacing_mm": s,
            "pressure_kn_m2": round(1.1 * p_service / (side * side), 1), "sbc_kn_m2": sbc}


# ---------------------------------------------------------------------------------------------------------------------
def _frame(twin) -> Dict[str, Any]:
    """Grid lines, levels and where each column stands, from the quick estimate and the floors."""
    xs = sorted({round(c.x, 3) for c in twin.structure.columns})
    ys = sorted({round(c.y, 3) for c in twin.structure.columns})
    levels, base = [], 0.0
    for f in twin.floors:
        rs = f.rooms
        bbox = (min(r.x for r in rs), min(r.y for r in rs), max(r.x + r.length_ft for r in rs), max(r.y + r.width_ft for r in rs)) if rs else None
        base += f.floor_height_ft
        levels.append({"floor": f.floor_no, "top_ft": base, "bbox": bbox, "height_m": f.floor_height_ft * FT})
    return {"xs": xs, "ys": ys, "levels": levels}


def _covers(bbox, x, y) -> bool:
    return bbox is not None and bbox[0] - 0.6 <= x <= bbox[2] + 0.6 and bbox[1] - 0.6 <= y <= bbox[3] + 0.6


def design(twin, rules: Dict[str, Any], soil_sbc: float = None) -> Dict[str, Any]:
    from Pynite import FEModel3D  # imported here: only the background design needs it

    fck, fy = rules.get("concrete_grade_mpa", 25), rules.get("steel_grade_mpa", 500)
    covers = rules.get("clear_cover_mm") or {"slab": 20, "beam": 25, "column": 40, "footing": 50}
    ll, roof_ll = rules.get("live_load_kn_m2", 2.0), max(rules.get("roof_live_load_kn_m2", 1.5), rules.get("snow_load_kn_m2", 0.0))
    ff = rules.get("floor_finish_kn_m2", 1.0)
    Z, Vb = rules.get("seismic_zone_factor", 0.16), rules.get("basic_wind_speed_ms", 44)
    sbc_assumed = soil_sbc is None
    sbc = soil_sbc or rules.get("soil_bearing_kn_m2", 100)
    fr = _frame(twin)
    xs, ys, levels = fr["xs"], fr["ys"], fr["levels"]
    if len(xs) < 2 or len(ys) < 2 or not levels:
        return {"status": "skipped", "why": "no column grid"}
    if len(xs) * len(ys) > MAX_COLUMNS or len(levels) > MAX_LEVELS:  # houses only; bounds the analysis time
        return {"status": "skipped", "why": f"over {MAX_COLUMNS} columns or {MAX_LEVELS} storeys: needs a full structural study"}
    est_col = {(round(c.x, 3), round(c.y, 3)): c for c in twin.structure.columns}
    beam_D0 = max((bm.depth_mm for bm in twin.structure.beams), default=450)

    # where each column goes up to: the highest floor whose outline covers it
    top_of = {}
    for x in xs:
        for y in ys:
            k = 0
            for i, lv in enumerate(levels):
                if _covers(lv["bbox"], x, y):
                    k = i + 1
            top_of[(x, y)] = k
    m = FEModel3D()
    E = 5000 * math.sqrt(fck) * 1000  # kN/m2, IS 456 cl. 6.2.3.1
    m.add_material("RCC", E, E / 2.4, 0.2, GAMMA_RCC)
    zl = [0.0] + [lv["top_ft"] * FT for lv in levels]
    node = lambda x, y, k: f"N{xs.index(x)}_{ys.index(y)}_{k}"
    for (x, y), k_top in top_of.items():
        for k in range(0, k_top + 1):
            m.add_node(node(x, y, k), x * FT, zl[k], y * FT)
        m.def_support(node(x, y, 0), True, True, True, True, True, True)
    cols: Dict[str, Dict[str, Any]] = {}
    for (x, y), k_top in top_of.items():
        c = est_col.get((x, y))
        b, D = (c.size_mm, c.size_y_mm or c.size_mm) if c else (300, 300)
        sec = f"col{b}x{D}"
        if sec not in m.sections:
            bb, dd = b / 1000, D / 1000
            m.add_section(sec, bb * dd, dd * bb ** 3 / 12, bb * dd ** 3 / 12, 0.141 * min(bb, dd) ** 3 * max(bb, dd))
        for k in range(1, k_top + 1):
            nm = f"C{xs.index(x)}_{ys.index(y)}_{k}"
            m.add_member(nm, node(x, y, k - 1), node(x, y, k), "RCC", sec)
            cols[nm] = {"x": x, "y": y, "storey": k, "b": b, "D": D, "h": zl[k] - zl[k - 1]}
    bw = 230
    beams: Dict[str, Dict[str, Any]] = {}
    sec_b = f"bm{bw}x{beam_D0}"
    m.add_section(sec_b, bw / 1000 * beam_D0 / 1000, beam_D0 / 1000 * (bw / 1000) ** 3 / 12, bw / 1000 * (beam_D0 / 1000) ** 3 / 12, 0.003)
    for k in range(1, len(zl)):
        for line, other, along_x in ((ys, xs, True), (xs, ys, False)):
            for g in line:
                for a, b2 in zip(other, other[1:]):
                    p, q = ((a, g), (b2, g)) if along_x else ((g, a), (g, b2))
                    if top_of[p] >= k and top_of[q] >= k:
                        nm = f"B{k}_{'x' if along_x else 'y'}_{line.index(g)}_{other.index(a)}"
                        m.add_member(nm, node(*p, k), node(*q, k), "RCC", sec_b)
                        beams[nm] = {"level": k, "p": p, "q": q, "span": (b2 - a) * FT, "along_x": along_x,
                                     "outer": g in (line[0], line[-1])}
    # slabs: every grid panel carried at a level; loads to its four beams (two-way equivalent UDLs)
    slabs, level_w = [], {k: 0.0 for k in range(1, len(zl))}
    for k in range(1, len(zl)):
        roof = k == len(zl) - 1 or not any(top_of[(x, y)] > k for x in xs for y in ys)
        for i in range(len(xs) - 1):
            for j in range(len(ys) - 1):
                corners = [(xs[i], ys[j]), (xs[i + 1], ys[j]), (xs[i], ys[j + 1]), (xs[i + 1], ys[j + 1])]
                if not all(top_of[c] >= k for c in corners):
                    continue
                lx_m, ly_m = (xs[i + 1] - xs[i]) * FT, (ys[j + 1] - ys[j]) * FT
                s, l = min(lx_m, ly_m), max(lx_m, ly_m)
                t = max(0.125, s / 32 + 0.025)
                dl, live = GAMMA_RCC * t + ff, roof_ll if roof else ll
                slabs.append({"level": k, "i": i, "j": j, "lx": lx_m, "ly": ly_m, "dl": dl, "ll": live, "roof": roof})
                level_w[k] += (dl + 0.25 * live) * lx_m * ly_m  # IS 1893 seismic weight: 25% of live load up to 3 kN/m2
                for nm, bm in beams.items():
                    if bm["level"] != k:
                        continue
                    (px, py), (qx, qy) = bm["p"], bm["q"]
                    on_panel = (bm["along_x"] and px == xs[i] and qx == xs[i + 1] and py in (ys[j], ys[j + 1])) or \
                               (not bm["along_x"] and py == ys[j] and qy == ys[j + 1] and px in (xs[i], xs[i + 1]))
                    if not on_panel:
                        continue
                    span_is_long = bm["span"] >= l - 1e-6
                    factor = (s / 2) * (1 - (s / l) ** 2 / 3) if span_is_long and l / s <= 2 else (s / 3 if not span_is_long else s / 2)
                    m.add_member_dist_load(nm, "FY", -dl * factor, -dl * factor, case="D")
                    m.add_member_dist_load(nm, "FY", -live * factor, -live * factor, case="L")
    # walls on the beams that carry a storey above them, and beam self-weight
    for nm, bm in beams.items():
        m.add_member_dist_load(nm, "FY", -GAMMA_RCC * bw / 1000 * beam_D0 / 1000, -GAMMA_RCC * bw / 1000 * beam_D0 / 1000, case="D")
    for nm, bm in beams.items():  # the walls of the storey above stand on these beams
        k = bm["level"]
        if k + 1 < len(zl) and top_of[bm["p"]] > k and top_of[bm["q"]] > k:
            h_wall = (zl[k + 1] - zl[k]) - beam_D0 / 1000
            t = 0.23 if bm["outer"] else 0.115
            w = GAMMA_BRICK * t * h_wall
            m.add_member_dist_load(nm, "FY", -w, -w, case="D")
            level_w[k] += w * bm["span"] * 0.5  # half the storey's wall to the floor below it, half to the one above
            level_w[k + 1] += w * bm["span"] * 0.5
    for c in cols.values():
        level_w[c["storey"]] += GAMMA_RCC * c["b"] / 1000 * c["D"] / 1000 * c["h"]
    # lateral: IS 1893 equivalent static and IS 875-3 wind, each direction
    H = zl[-1]
    W_tot = sum(level_w.values())
    T = 0.075 * H ** 0.75  # RC moment frame without infill (IS 1893 cl. 7.6.2a)
    sa_g = 2.5 if T <= 0.55 else 1.36 / T  # medium soil (type II)
    ah = Z / 2 * 1.0 / 5.0 * sa_g  # I = 1.0 (ordinary building), R = 5 (special moment frame, IS 13920)
    vb = ah * W_tot
    denom = sum(level_w[k] * zl[k] ** 2 for k in level_w) or 1
    width_x, width_y = (xs[-1] - xs[0]) * FT, (ys[-1] - ys[0]) * FT
    pz = 0.6 * (Vb * 0.91) ** 2 / 1000  # kN/m2; k2 0.91 terrain category 3 at 10 m, k1 k3 k4 = 1
    lateral = {}
    for k in level_w:
        nodes_k = [node(x, y, k) for (x, y), kt in top_of.items() if kt >= k]
        q_eq = vb * level_w[k] * zl[k] ** 2 / denom
        trib = (zl[k] - zl[k - 1]) / 2 + ((zl[k + 1] - zl[k]) / 2 if k + 1 < len(zl) else 0)
        q_wx, q_wy = 1.2 * pz * width_y * trib, 1.2 * pz * width_x * trib  # wind on the face across each direction
        lateral[k] = {"seismic_kn": round(q_eq, 1), "wind_x_kn": round(q_wx, 1), "wind_y_kn": round(q_wy, 1)}
        for n in nodes_k:
            m.add_node_load(n, "FX", q_eq / len(nodes_k), case="EX")
            m.add_node_load(n, "FZ", q_eq / len(nodes_k), case="EY")
            m.add_node_load(n, "FX", q_wx / len(nodes_k), case="WX")
            m.add_node_load(n, "FZ", q_wy / len(nodes_k), case="WY")
    combos = {"1.5(D+L)": {"D": 1.5, "L": 1.5}}
    for e in ("EX", "EY", "WX", "WY"):
        for sgn in (1, -1):
            combos[f"1.2(D+L{'+' if sgn > 0 else '-'}{e})"] = {"D": 1.2, "L": 1.2, e: 1.2 * sgn}
            combos[f"1.5(D{'+' if sgn > 0 else '-'}{e})"] = {"D": 1.5, e: 1.5 * sgn}
            combos[f"0.9D{'+' if sgn > 0 else '-'}1.5{e}"] = {"D": 0.9, e: 1.5 * sgn}
    for n, f in combos.items():
        m.add_load_combo(n, f)
    m.add_load_combo("service", {"D": 1.0, "L": 1.0})
    m.analyze(check_statics=False)

    cb, cc, cf = covers["beam"], covers["column"], covers["footing"]
    beam_out, col_out, foot_out, slab_out = [], [], [], []
    for nm, bm in beams.items():
        mem = m.members[nm]
        hog = min(mem.min_moment("Mz", c) for c in combos)
        sag = max(mem.max_moment("Mz", c) for c in combos)
        v = max(max(abs(mem.max_shear("Fy", c)), abs(mem.min_shear("Fy", c))) for c in combos)
        d = design_beam(bm["span"], bw, beam_D0, abs(hog), max(sag, 0.0), v, fck, fy, cb)
        beam_out.append({"id": nm, "level": bm["level"], "from_ft": list(bm["p"]), "to_ft": list(bm["q"]), "span_m": round(bm["span"], 2), **d})
    for nm, c in cols.items():
        mem = m.members[nm]
        pu = max(max(abs(mem.max_axial(k)), abs(mem.min_axial(k))) for k in combos)
        mz = max(max(abs(mem.max_moment("Mz", k)), abs(mem.min_moment("Mz", k))) for k in combos)
        my = max(max(abs(mem.max_moment("My", k)), abs(mem.min_moment("My", k))) for k in combos)
        d = design_column(c["b"], c["D"], pu, mz, my, c["h"], fck, fy, cc)
        col_out.append({"id": nm, "at_ft": [c["x"], c["y"]], "storey": c["storey"], "height_m": round(c["h"], 2), **d})
    raft_area = 0.0
    for (x, y), kt in top_of.items():
        if kt == 0:
            continue
        n0 = m.nodes[node(x, y, 0)]
        ps = abs(n0.RxnFY["service"])
        pu = max(abs(n0.RxnFY[k]) for k in combos)
        top = next(c for c in col_out if c["at_ft"] == [x, y] and c["storey"] == 1)
        f = design_footing(ps, pu, top["b_mm"], top["D_mm"], sbc, fck, fy, cf)
        raft_area += f["side_m"] ** 2
        foot_out.append({"at_ft": [x, y], "p_service_kn": round(ps, 1), "pu_kn": round(pu, 1), **f})
    plan_area = width_x * width_y
    raft = raft_area > 0.5 * plan_area
    for s in slabs:
        w = 1.5 * (s["dl"] + s["ll"])
        slab_out.append({"level": s["level"], "panel": [s["i"], s["j"]], "roof": s["roof"], **design_slab(s["lx"], s["ly"], w, fck, fy, covers["slab"])})
    bbs = bar_schedule(beam_out, col_out, foot_out, slab_out, cb, cc)
    return _py({
        "status": "done", "method": "IS 456 limit state, IS 13920 detailing, IS 875 / IS 1893 loads; 3D frame (PyNite)",
        "materials": {"concrete": f"M{fck}", "steel": f"Fe {fy}D"},
        "loads": {"live_kn_m2": ll, "roof_live_or_snow_kn_m2": roof_ll, "floor_finish_kn_m2": ff, "seismic": {
            "Z": Z, "I": 1.0, "R": 5.0, "T_s": round(T, 3), "Sa_g": round(sa_g, 2), "Ah": round(ah, 4), "W_kn": round(W_tot), "Vb_kn": round(vb, 1)},
            "wind": {"Vb_ms": Vb, "pz_kn_m2": round(pz, 3)}, "by_level": lateral, "combinations": list(combos)},
        "soil": {"sbc_kn_m2": sbc, "assumed": sbc_assumed,
                 "note": "Assumed the weakest common soil: confirm with a soil test before construction." if sbc_assumed else "From the soil test entered."},
        "foundation": {"type": "raft" if raft else "isolated",
                       "why": (f"Footings would cover {raft_area / plan_area:.0%} of the plan, so one raft is simpler." if raft
                               else f"Isolated footings cover {raft_area / plan_area:.0%} of the plan.")},
        "beams": beam_out, "columns": col_out, "footings": foot_out, "slabs": slab_out, "bbs": bbs,
        "note": "Design for a licensed structural engineer to check and sign; not for construction until approved.",
    })


def _py(o):
    """Plain JSON types (the analysis returns numpy numbers)."""
    if isinstance(o, dict):
        return {k: _py(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_py(v) for v in o]
    if hasattr(o, "item"):
        return o.item()
    return o


def bar_schedule(beams, cols, foots, slabs, cb, cc) -> Dict[str, Any]:
    """Bar-bending schedule: one line per bar mark, with cut lengths and weights; totals by diameter (kg)."""
    rows: List[Dict[str, Any]] = []
    ld = lambda d: 48 * d / 1000  # development length, Fe 500 in M25 with deformed bars (IS 456 cl. 26.2.1), m

    def add(member, mark, n, d, cut_m):
        rows.append({"member": member, "mark": mark, "count": int(n), "dia_mm": d, "cut_length_m": round(cut_m, 2),
                     "total_m": round(n * cut_m, 1), "kg": round(n * cut_m * _kg_per_m(d), 1)})
    for b in beams:
        L = b["span_m"]
        nb, db = b["bottom_bars"]; nt, dt = b["top_bars"]
        add(b["id"], "bottom", nb, db, L + 2 * ld(db))
        add(b["id"], "top", nt, dt, L + 2 * ld(dt))
        se, sm = b["stirrup_spacing_mm"]
        d_mm = b["D_mm"] - cb - 8
        n_st = math.ceil(2 * 2 * d_mm / se) + math.ceil(max(L * 1000 - 4 * d_mm, 0) / sm) + 1
        add(b["id"], "stirrups", n_st, 8, 2 * ((b["b_mm"] - 2 * cb) + (b["D_mm"] - 2 * cb)) / 1000 + 0.24)
    for c in cols:
        n, d = c["main_bars"]
        add(c["id"], "vertical", n, d, c["height_m"] + 50 * d / 1000)  # with a 50 d lap (IS 13920 lap in the middle half)
        cs, ts = c["tie_spacing_mm"]
        conf = c["confining_length_mm"] / 1000
        n_t = math.ceil(2 * conf * 1000 / cs) + math.ceil(max(c["height_m"] - 2 * conf, 0) * 1000 / ts)
        add(c["id"], "ties", n_t, 8, 2 * ((c["b_mm"] - 2 * cc) + (c["D_mm"] - 2 * cc)) / 1000 + 0.24)
    for i, f in enumerate(foots):
        n = math.ceil(f["side_m"] * 1000 / f["spacing_mm"]) + 1
        add(f"F{i + 1}", "mesh", 2 * n, f["bar_dia"], f["side_m"] - 0.1 + 2 * 0.15)
    for s in slabs:
        for key, span, other in (("short_bottom", s["lx_m"], s["ly_m"]), ("long_bottom", s["ly_m"], s["lx_m"]),
                                 ("short_top", 0.6 * s["lx_m"], s["ly_m"]), ("long_top", 0.6 * s["ly_m"], s["lx_m"])):
            r = s[key]
            n = math.ceil(other * 1000 / r["spacing_mm"]) + 1
            add(f"S{s['level']}-{s['panel'][0]}{s['panel'][1]}", key, n, r["dia"], span + 0.2)
    totals: Dict[str, float] = {}
    for r in rows:
        totals[str(r["dia_mm"])] = round(totals.get(str(r["dia_mm"]), 0) + r["kg"], 1)
    return {"rows": rows, "kg_by_dia": totals, "total_kg": round(sum(totals.values()), 1)}


# ---- self-check against hand values: `python -m backend.app.services.engines.structure` ---------------------------
if __name__ == "__main__":
    # IS 456 worked example style: 230 x 450 beam, M25 / Fe 500, Mu 100 kN m, d = 400 mm
    a = ast_required(100, 230, 400, 25, 500)
    hand = 0.5 * 25 / 500 * (1 - math.sqrt(1 - 4.6 * 100e6 / (25 * 230 * 400 ** 2))) * 230 * 400
    assert abs(a - hand) < 1e-6 and 620 < a < 680, a  # about 650 mm2
    assert abs(mu_lim(230, 400, 25) - 122.4) < 0.5  # 0.133 x 25 x 230 x 400^2
    assert abs(tau_c(1.0, 25) - 0.64) < 0.03  # IS 456 Table 19: M25, pt 1.0% -> 0.64
    s = design_slab(3.5, 4.2, 1.5 * (25 * 0.135 + 1 + 2), 25, 500, 20)
    assert s["thickness_mm"] >= 125 and not s["one_way"]
    print("structure self-check ok", round(a), "mm2")
