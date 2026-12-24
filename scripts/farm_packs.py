"""
Builds the farmhouse rule packs (backend/app/data/packs/<state>_farmhouse.draft.json) from one table, each value with
the official text it was read from. Building standards (room sizes, stairs, doors) stay the NBC 2016 values of the
Mumbai pack this starts from, with the Mumbai-only citations taken out. Run: python scripts/farm_packs.py
ponytail: a state whose farmhouse rule isn't codified (Karnataka: KLR Act s.95 farm buildings, conversion otherwise)
gets no pack and falls back to the generic one; add a row when a notified rule is found.
"""
import copy
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKS = os.path.join(ROOT, "backend", "app", "data", "packs")
CHECKED = "checked against the notified text on 2026-12-24; not yet reviewed by a licensed professional"

STATES = {
    "haryana": {
        "city": "Haryana (farmhouse, agriculture zone)", "authority": "Town & Country Planning Department, Haryana",
        "src": "Haryana Govt Gazette, Final Development Plan 2041 Gohana, zoning regulation XIX (eco-friendly farmhouse; "
               "DTCP policy of 17 Sep 2021)",
        "front": 15.0, "side": 6.0, "rear": 6.0, "far": 0.12, "coverage": 0.08, "height": 11.0, "floors": None,
        "min_plot": 4047.0, "cap_from": 8094.0, "z": (0.24, "IV"), "wind": 47.0, "coverage_cap": 800.0, "far_cap": 1000.0,
        "notes": "1-2 acres: 8% coverage, FAR 0.12, 11 m; above 2 acres: 800 m2 coverage, 1000 m2 FAR. Ancillary building "
                 "1% of the farm (max 150 m2, single storey, 4 m). One dwelling unit. Approach: 6 karam (33 ft) rasta. "
                 "Beyond 500 m of the urbanisable zone.", "verified": True,
        "checklist": ["Change of land use (CLU) for an eco-friendly farmhouse from DTCP Haryana",
                      "Jamabandi / ownership record; 1 acre or more", "Approach by a 6 karam (33 ft) revenue or donated rasta",
                      "Site 500 m or more beyond the urbanisable zone of the development plan"],
    },
    "punjab": {
        "city": "Punjab (farm house)", "authority": "Department of Housing & Urban Development, Punjab (PUDA)",
        "src": "Punjab Urban Planning and Development Building Rules 2021, Punjab Govt Gazette 10 Sep 2021, p. 2318-19, "
               "(5) Farm House",
        "front": 15.0, "side": 6.0, "rear": 6.0, "far": 0.05, "coverage": 0.05, "height": 9.0, "floors": 2,
        "min_plot": 10117.0, "z": (0.24, "IV"), "wind": 47.0, "coverage_cap": None, "far_cap": None,
        "notes": "Minimum 2.5 acres; FAR 1:0.05; 5% coverage; 9 m, G+1; plinth 450 mm.", "verified": True,
        "checklist": ["Farm house approval from the competent authority (PUDA / development authority)",
                      "Revenue record; 2.5 acres or more"],
    },
    "maharashtra": {
        "city": "Maharashtra (farm house, agricultural zone)", "authority": "Urban Development Department, Maharashtra",
        "src": "UDCPR 2020, Regulation 4.11 (ix) Agricultural Zone; margins Table 6-D, Sr. 2 (Regional Plan area)",
        "front": 4.5, "side": 3.0, "rear": 3.0, "far": 0.04, "coverage": 0.04, "height": 9.0, "floors": 2,
        "min_plot": 4000.0, "z": (0.16, "III"), "wind": 44.0, "coverage_cap": 400.0, "far_cap": 400.0,
        "notes": "Minimum 0.4 ha (one farmhouse per holding whatever its size); FSI 0.04 up to 400 m2 built-up; G+1, 9 m. "
                 "Front margin 4.5 m, or the highway rule on an NH/SH. Conservation-zone buffers allow less "
                 "(FSI 0.0375, 160 m2, ground floor only).", "verified": True,
        "checklist": ["Farm house permission from the Authority / Collector under the Maharashtra Land Revenue Code 1966",
                      "7/12 extract; 0.4 ha or more", "Building permission under s.44 MR&TP Act 1966"],
    },
    "india": {
        "city": "India (farmhouse, generic fallback)", "authority": "None: a generic set for states without a pack",
        "src": "Generic assumption, not a state rule: check the state's farmhouse or agricultural-zone rule",
        "front": 6.0, "side": 3.0, "rear": 3.0, "far": 0.5, "coverage": 0.25, "height": 11.0, "floors": None,
        "min_plot": 0.0, "z": (0.24, "IV"), "wind": 47.0, "coverage_cap": None, "far_cap": None,
        "notes": "Used where no notified farmhouse rule is in Nestora yet (Karnataka included: farm buildings under KLR Act "
                 "s.95, a house otherwise needs conversion).", "verified": False,
        "checklist": ["The state's farmhouse / agricultural-zone building rule and any conversion (NA) order"],
    },
}


def val(v, unit, s):
    return {"value": v, "unit": unit, "source": s["src"], "verified": s["verified"], "confidence": "high" if s["verified"] else "low",
            "notes": CHECKED if s["verified"] else "Assumption"}


def clean(node):
    """Mumbai-only citations out of the building standards: keep the NBC reference, drop Mumbai notes."""
    if isinstance(node, dict):
        if isinstance(node.get("source"), str):
            src = re.sub(r"DCPR 2034,?[^&]*&\s*", "", node["source"])
            node["source"] = src if "DCPR" not in src else "NBC 2016 Part 3 (general practice; check the state's building rules)"
            if re.search(r"Mumbai|MCGM|DCPR", node.get("notes") or ""):
                node["notes"] = ""
        for v in node.values():
            clean(v)
    elif isinstance(node, list):
        for v in node:
            clean(v)


def build(key, s, base):
    p = copy.deepcopy(base)
    clean(p)
    p.update(city=s["city"], authority=s["authority"], verified=s["verified"], pack_version="1.0" if s["verified"] else "0.1-draft",
             bands_note="One band for every plot: farmhouse rules are not banded by road width.", open_questions=[],
             approval_checklist=s["checklist"], max_floors_note=s["notes"])
    p["fsi"] = {"base_by_road_width": [{"road_width_min_m": 0.0, "road_width_max_m": 1e9, "fsi": val(s["far"], "ratio", s)}]}
    band = p["setbacks"]["by_plot_and_road"][0]
    band.update(front=val(s["front"], "m", s), side=val(s["side"], "m", s), rear=val(s["rear"], "m", s))
    p["setbacks"]["by_plot_and_road"] = [band]
    p["max_height"] = val(s["height"], "m", s)
    p["ground_coverage"] = val(s["coverage"], "ratio", s)
    fh = {"min_plot_m2": val(s["min_plot"], "m2", s)}
    if s["floors"]:
        fh["max_floors"] = val(s["floors"], "floors", s)
    if s.get("cap_from"):  # above this size the flat limits replace the ratios (Haryana, above 2 acres)
        fh["cap_from_m2"] = val(s["cap_from"], "m2", s)
    if s["coverage_cap"]:
        fh["coverage_cap_m2"] = val(s["coverage_cap"], "m2", s)
    if s["far_cap"]:
        fh["far_cap_m2"] = val(s["far_cap"], "m2", s)
    p["farmhouse"] = fh
    z, zone = s["z"]
    p["structural"]["seismic_zone_factor"].update(value=z, source=f"IS 1893 (Part 1):2016, Table 3 & Annex E: most of the state is "
                                                  f"Zone {zone}; check the site's district", notes=f"Zone {zone}, Z = {z}.")
    p["structural"]["basic_wind_speed_ms"].update(value=s["wind"], source="IS 875 (Part 3):2015, Annex A: the state's usual basic "
                                                  "wind speed; check the site's district")
    for k in ("soil_bearing_kn_m2", "annual_rainfall_mm"):  # Mumbai's ground and rain are not the farm's
        if k in p.get("site_defaults", {}):
            p["site_defaults"][k].update(source="Conservative placeholder until a site survey", verified=False, confidence="low", notes="")
    return p


if __name__ == "__main__":
    base = json.load(open(os.path.join(PACKS, "haryana_farmhouse.draft.json"), encoding="utf-8"))
    for key, s in STATES.items():
        p = build(key, s, base)
        assert "MCGM" not in json.dumps(p) and "Mumbai" not in json.dumps(p), key
        json.dump(p, open(os.path.join(PACKS, f"{key}_farmhouse.draft.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        print(key, "written")
