"""
Code packs, in layers: the national base (india.nbc.json: NBC 2016 and IS values, services and structure), then the
city pack on top (mumbai.draft.json: setbacks, FSI, heights and any local values), then the values worked out for this
plot (rows picked by plot area and road width), then the user's own sizes (Brief.room_sizes, only ever larger), then
overrides set by a verified professional with a recorded reason (never the values in "safety_locked").
Every threshold the generator, solver and Judge use comes from here, with its source. Only Mumbai exists as a city.
All values are unverified drafts until a licensed architect signs the pack off.
"""
import json
import math
import os
from functools import cache
from typing import Any, Dict, Optional

DATA = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "packs")
FT = 0.3048
FLOOR_HEIGHT_M = 3.0  # floor-to-floor; 2.75 m clear + slab
TALL_FLOOR_M = 3.66   # 12 ft floor-to-floor, as a practising architect's villa set: 9 ft doors under the beams


def floor_h(r: Dict[str, Any]) -> float:
    """This design's floor-to-floor height (m): rules from for_brief carry it; bare rule packs use the standard."""
    return r.get("floor_height_m", FLOOR_HEIGHT_M)


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    """Deep merge; a node with a "value" is a leaf (the city's value replaces the national one whole)."""
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) and "value" not in v else v
    return out


class UnsupportedCity(ValueError):
    """No rule pack for this city: nothing is evaluated (never substituted with another city's rules)."""
    def __init__(self, city: str):
        self.city = city
        super().__init__(f"No rule pack for {city!r}. Supported: {', '.join(cities())}.")

    def detail(self) -> Dict[str, Any]:
        return {"scope": "unsupported_jurisdiction", "city": self.city, "supported": cities(), "message": str(self)}


def cities():
    return sorted(f[:-len(".draft.json")] for f in os.listdir(DATA) if f.endswith(".draft.json") and not f.endswith(".rates.draft.json"))


@cache
def load(city: str = "mumbai") -> Dict[str, Any]:
    if city not in cities():
        raise UnsupportedCity(city)
    with open(os.path.join(DATA, "india.nbc.json"), encoding="utf-8") as f:
        base = json.load(f)
    with open(os.path.join(DATA, f"{city}.draft.json"), encoding="utf-8") as f:
        return _merge(base, json.load(f))


def version(city: str = "mumbai") -> str:
    """The exact rules a result was computed with: national base and city pack versions."""
    with open(os.path.join(DATA, "india.nbc.json"), encoding="utf-8") as f:
        nbc = json.load(f)["pack_version"]
    return f"india.nbc@{nbc}+{city}@{load(city)['pack_version']}"


def _band(rows, area: float, road: float, by_area: bool):
    """First row with area_min < area <= area_max and road_min <= road < road_max; else the nearest row, flagged."""
    def fits(r):
        a_ok = not by_area or r.get("plot_area_min_m2", 0) < area <= r["plot_area_max_m2"]
        return a_ok and r.get("road_width_min_m", 0) <= road < r.get("road_width_max_m", math.inf)
    hit = next((r for r in rows if fits(r)), None)
    if hit:
        return hit, True
    near = min(rows, key=lambda r: (abs(area - r["plot_area_max_m2"]) if by_area else 0) + abs(road - r.get("road_width_max_m", road)))
    return near, False


def services(city: str = "mumbai") -> Dict[str, Any]:
    """Plumbing and electrical values for the services engine, flattened."""
    return {k: _v(v) for k, v in load(city)["services"].items()}


def structural(city: str = "mumbai") -> Dict[str, Any]:
    """Structural design values (loads, materials, covers, seismic and wind), flattened."""
    return {k: _v(v) for k, v in load(city)["structural"].items()}


SAFETY_LOCKED = frozenset(json.load(open(os.path.join(DATA, "india.nbc.json"), encoding="utf-8"))["safety_locked"])


def apply_overrides(r: Dict[str, Any], overrides: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """A verified professional's overrides ({rule: {value, reason, by}}), never on a safety-locked value."""
    if not overrides:
        return r
    r = dict(r)
    for k, o in overrides.items():
        v = o.get("value") if isinstance(o, dict) else None
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 3 * abs(r.get(k) or 0)
        if k in r and k not in SAFETY_LOCKED and ok:  # finite, not negative, at most 3x the code value
            r[k] = o["value"]
            r.setdefault("overridden", {})[k] = {"value": o["value"], "reason": o.get("reason", ""), "by": o.get("by", "")}
    return r


@cache
def rates(city: str = "mumbai") -> Dict[str, Any]:
    p = os.path.join(DATA, f"{city}.rates.draft.json")
    if not os.path.exists(p):  # ponytail: Mumbai rates until a city or rural rate pack exists
        p = os.path.join(DATA, "mumbai.rates.draft.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _v(node: Dict[str, Any]) -> Any:
    return node["value"]


def rules(plot_w_m: float, plot_d_m: float, road_m: float, city: str = "mumbai", overrides: Optional[Dict[str, Any]] = None,
          corner: Optional[str] = None) -> Dict[str, Any]:
    """Flattened thresholds for one plot. Setback rows are picked by plot area and road width, FSI rows by road width.
    corner: "left" or "right" when that side also faces a road (it then takes the front setback)."""
    return apply_overrides(_rules(plot_w_m, plot_d_m, road_m, city, corner), overrides)


@cache
def _rules(plot_w_m: float, plot_d_m: float, road_m: float, city: str, corner: Optional[str] = None) -> Dict[str, Any]:
    p = load(city)
    area = plot_w_m * plot_d_m
    sb, sb_ok = _band(p["setbacks"]["by_plot_and_road"], area, road_m, True)
    fsi_rows = p["fsi"]["base_by_road_width"]
    fsi_row, fsi_ok = _band(fsi_rows, area, road_m, False)
    mr, st = p["min_room"], p["stair"]
    side, front = _v(sb["side"]), _v(sb["front"])
    assumptions = [] if sb_ok else [f"No setback row in the {p['city']} draft for {area:.0f} m² on a {road_m:g} m road; the nearest row is used."]
    if not fsi_ok:
        assumptions.append(f"No FSI row for a {road_m:g} m road; the nearest row is used.")
    if corner:
        assumptions.append(f"Corner plot: the {corner} side takes the front setback ({p['setbacks']['corner_plot']['source']}, unverified).")
    return {
        "city": p["city"],
        "rules_version": version(city),
        "band_assumptions": assumptions,
        "setback_band": {k: sb.get(k) for k in ("plot_area_min_m2", "plot_area_max_m2", "road_width_min_m", "road_width_max_m")} | {"matched": sb_ok},
        "fsi_band": {k: fsi_row.get(k) for k in ("road_width_min_m", "road_width_max_m")} | {"matched": fsi_ok},
        "fsi_allowances": p["fsi"].get("allowances", []),
        "setback_left_m": front if corner == "left" else side,
        "setback_right_m": front if corner == "right" else side,
        "corner": corner,
        "verified": p.get("verified", False),
        "setback_front_m": _v(sb["front"]),
        "setback_side_m": _v(sb["side"]),
        "setback_rear_m": _v(sb["rear"]),
        "setback_source": sb["front"]["source"],
        "fsi_base": _v(fsi_rows[0]["fsi"]),
        "fsi_max": _v(fsi_row["fsi"]),
        "fsi_source": fsi_row["fsi"]["source"],
        "max_height_m": _v(p["max_height"]),
        "habitable_min_m2": _v(mr["habitable_area_m2"]),
        "habitable_min_width_m": _v(mr["habitable_min_width_m"]),
        "habitable_other_m2": _v(mr.get("habitable_other_area_m2", mr["habitable_area_m2"])),
        "habitable_other_width_m": _v(mr.get("habitable_other_min_width_m", mr["habitable_min_width_m"])),
        "kitchen_min_m2": _v(mr["kitchen_area_m2"]),
        "toilet_min_m2": _v(mr["toilet_area_m2"]),
        "window_ratio": _v(p["ventilation"]["window_to_floor_ratio"]),
        "door_main_mm": _v(p["doors_mm"]["main"]),
        "door_habitable_mm": _v(p["doors_mm"]["habitable"]),
        "door_toilet_mm": _v(p["doors_mm"]["toilet"]),
        "stair_min_width_m": _v(st["min_width_m"]),
        "stair_max_riser_mm": _v(st["max_riser_mm"]),
        "stair_min_tread_mm": _v(st["min_tread_mm"]),
        "stair_min_headroom_m": _v(st["min_headroom_m"]),
        "stair_landing_ratio": _v(st["min_landing_ratio"]),
        "court_min_m": _v(p["ventilation"]["interior_open_space_min_m"]),
        "access_door_clear_mm": _v(p["accessibility"]["door_clear_mm"]),
        "access_threshold_mm": _v(p["accessibility"]["threshold_max_mm"]),
        "egress_travel_m": _v(p["egress"]["travel_distance_m"]),
        "wall_ext_m": _v(p["walls"]["exterior_m"]),
        "wall_int_m": _v(p["walls"]["interior_m"]),
        "sources": {"window_ratio": p["ventilation"]["window_to_floor_ratio"]["source"], "stair": st["max_riser_mm"]["source"],
                    "headroom": st["min_headroom_m"]["source"], "court": p["ventilation"]["interior_open_space_min_m"]["source"],
                    "access": p["accessibility"]["door_clear_mm"]["source"], "egress": p["egress"]["travel_distance_m"]["source"],
                    "doors": p["doors_mm"]["main"]["source"], "max_height": p["max_height"]["source"]},
        "car_stall_m": _v(p["parking"]["car_stall_size_m"]),
        "min_column_mm": _v(p["structural"]["min_column_mm"]),
        "span_depth_ratio": _v(p["structural"]["span_depth_ratio"]),
        "soil_bearing_kn_m2": _v(p["site_defaults"]["soil_bearing_kn_m2"]),
        "seismic_zone_factor": _v(p["structural"]["seismic_zone_factor"]),
        "basic_wind_speed_ms": _v(p["structural"]["basic_wind_speed_ms"]),
        "snow_load_kn_m2": _v(p["structural"]["snow_load_kn_m2"]),
        "max_beam_span_m": 6.0,  # IS 456 practice for residential frames without a deeper design
        "min_safety_factor": 1.5,
        **_farm(p, area, assumptions),
    }


def _farm(p: Dict[str, Any], area: float, assumptions: list) -> Dict[str, Any]:
    """Farmhouse packs: ground coverage and FAR as ratios, each with an optional flat cap; storeys; the minimum plot noted."""
    fh = p.get("farmhouse")
    if not fh:
        return {}
    cov = _v(p["ground_coverage"]) * area
    far = _v(p["fsi"]["base_by_road_width"][0]["fsi"]) * area
    big = "cap_from_m2" in fh and area > _v(fh["cap_from_m2"])  # flat limits replace the ratios (Haryana above 2 acres)
    if "coverage_cap_m2" in fh:  # otherwise a flat limit caps the ratio (Maharashtra: FSI 0.04 up to 400 m2)
        cov = _v(fh["coverage_cap_m2"]) if big else min(cov, _v(fh["coverage_cap_m2"]))
    if "far_cap_m2" in fh:
        far = _v(fh["far_cap_m2"]) if big else min(far, _v(fh["far_cap_m2"]))
    if area < _v(fh["min_plot_m2"]):
        assumptions.append(f"The plot ({area:.0f} m²) is under the {_v(fh['min_plot_m2']):.0f} m² minimum for a farmhouse here "
                           f"({fh['min_plot_m2']['source']}); permission may need a change of land use.")
    out = {"coverage_max_m2": round(cov, 1), "fsi_max": far / area if area else 0.0, "farmhouse": True}  # full precision; rounded at display
    if "max_floors" in fh:
        out["max_floors"] = int(_v(fh["max_floors"]))
    return out


def envelope(plot_w_m: float, plot_d_m: float, r: Dict[str, Any]) -> Dict[str, float]:
    """Buildable rectangle after setbacks: width along the frontage, depth away from the road."""
    w = plot_w_m - r.get("setback_left_m", r["setback_side_m"]) - r.get("setback_right_m", r["setback_side_m"])
    d = plot_d_m - r["setback_front_m"] - r["setback_rear_m"]
    w, d = max(w, 0.0), max(d, 0.0)
    cap = r.get("coverage_max_m2")
    if cap and w * d > cap:  # ground coverage: a footprint near square within the setbacks, front edge kept
        side = cap ** 0.5
        w, d = (min(w, side), cap / min(w, side)) if d * min(w, side) >= cap else (cap / d, d)
    return {"width_m": w, "depth_m": d, "area_m2": w * d}


def stair_box(r: Dict[str, Any]) -> Dict[str, float]:
    """Dog-leg stair for one floor: two flights side by side plus a landing."""
    risers = -(-int(floor_h(r) * 1000) // int(r["stair_max_riser_mm"]))  # ceil
    flight_run = -(-risers // 2) * r["stair_min_tread_mm"] / 1000  # the longer flight when the count is odd
    landing = max(r["stair_min_width_m"], r.get("stair_landing_ratio", 1.0) * r["stair_min_width_m"])  # as checks.py asks; +0.1 for the solver grid
    return {"width_m": 2 * r["stair_min_width_m"] + 0.1, "length_m": round(flight_run + landing + 0.1, 2), "risers": risers}


def pack_for(brief) -> str:
    """Which pack: the city's for a town plot; for a farmhouse the state's farmhouse rules, else the generic fallback."""
    if getattr(brief, "plot_kind", "urban") != "farmhouse":
        return brief.city
    state = (getattr(brief, "state", "") or "").strip().lower().replace(" ", "_")
    return f"{state}_farmhouse" if f"{state}_farmhouse" in cities() else "india_farmhouse"


def for_brief(brief) -> Dict[str, Any]:
    """The rules for a family's plot: their road, city (or state, for a farmhouse), corner side and any professional overrides."""
    corner = (getattr(brief, "corner_side", None) or "right") if getattr(brief, "corner_plot", False) else None
    r = dict(rules(brief.plot_width_ft * FT, brief.plot_depth_ft * FT, brief.road_width_m, pack_for(brief), brief.overrides, corner))
    tall = getattr(brief, "tall_openings", False)
    # openings: (door head, window sill, window head) in m; tall ones rise to the 9 ft door head
    r.update(floor_height_m=TALL_FLOOR_M if tall else FLOOR_HEIGHT_M, door_h_m=2.74 if tall else 2.1,
             win_sill_m=0.6 if tall else 0.9, win_head_m=2.74 if tall else 2.1)
    return r
