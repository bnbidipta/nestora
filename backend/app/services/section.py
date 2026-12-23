"""
A building section from the twin's geometry (HANDOFF PR 4): one cut along the plot's depth (road to rear) through the
courtyard or void the design is organised around, else through the stair. Returns drawing lines (metres: y along the
depth from the front setback line, z above the road) for the app's SVG and the DXF, the floor levels, and the noon sun at
the solstices and equinox, so the drawing explains how the house answers its site.
"""
import math
from typing import Any, Dict, List

from backend.app.models.twin import Geometry
from backend.app.services import pack
from backend.app.services.names import display

LAT = {"mumbai": 19.07}
DECL = {"summer": 23.44, "equinox": 0.0, "winter": -23.44}
SLAB, PARAPET, SKY = 0.15, 1.05, 0.3


def noon_sun(lat: float, facing: str) -> List[Dict[str, Any]]:
    """Noon altitude per season and the side of the section it comes from: 'front' (road side), 'rear' or 'across'."""
    out = []
    for season, d in DECL.items():
        alt = 90 - abs(lat - d)
        south = lat > d  # the sun stands south of the zenith
        if facing in ("E", "W"):
            side = "across"
        else:  # +y runs from the road into the plot, away from the facing direction
            side = "front" if (facing == "S") == south else "rear"
        out.append({"season": season, "altitude_deg": round(alt, 1), "from": side})
    return out


def build(geo: Geometry, city: str = "mumbai", facing: str = "E") -> Dict[str, Any]:
    lv = {}  # this design's floor-to-floor height, from its own floor levels (a tall-openings design is 3.66 m)
    for sp in geo.spaces:
        if sp.type not in ("porch", "living"):  # the porch sits at ground level, a sunken living room below its floor
            lv[sp.floor] = max(lv.get(sp.floor, sp.level_m), sp.level_m)
    fs = sorted(lv)
    h = round(lv[fs[1]] - lv[fs[0]], 3) if len(fs) > 1 else pack.FLOOR_HEIGHT_M
    feat = next((f for f in geo.features if f.kind in ("courtyard", "void")), None)
    stair = next((s for s in geo.spaces if s.type == "stair"), None)
    host = feat or stair
    cut_x = round(host.x + host.w / 2, 3) if host else round(max(s.x + s.w for s in geo.spaces) / 2, 3)
    floors = sorted({s.floor for s in geo.spaces})
    base = {f: next(s.level_m for s in geo.spaces if s.floor == f and s.type not in ("porch",)) for f in floors}
    lines: List[List[Any]] = []
    spans = {}
    for f in floors:
        cut = sorted((s for s in geo.spaces if s.floor == f and s.x - 1e-6 <= cut_x <= s.x + s.w + 1e-6 and s.type != "terrace"),
                     key=lambda s: s.y)
        spans[f] = [{"id": s.id, "type": s.type, "y0": s.y, "y1": s.y + s.d} for s in cut]
    open_above = {}  # floor -> y ranges with no slab on top (courtyard, or the floor below a void)
    for ft in geo.features:
        if ft.kind == "courtyard" and ft.x - 1e-6 <= cut_x <= ft.x + ft.w + 1e-6:
            for f in ft.floors:
                open_above.setdefault(f, []).append((ft.y, ft.y + ft.d))
        if ft.kind == "void" and ft.x - 1e-6 <= cut_x <= ft.x + ft.w + 1e-6:
            open_above.setdefault(ft.floors[0], []).append((ft.y, ft.y + ft.d))
            open_above.setdefault(ft.floors[1], []).append((ft.y, ft.y + ft.d))  # a skylight above it
    top = max(floors) if floors else 0
    for f in floors:
        z0, z1 = base[f], base[f] + h
        for sp in spans[f]:
            open_space = sp["type"] in ("courtyard",) or (sp["type"] == "void" and feat and feat.open_to_sky)
            if sp["type"] == "void" and not open_space:
                continue  # the double-height room below shows through
            # walls at both ends of the cut room (skipped where an open space meets the outside)
            for y in (sp["y0"], sp["y1"]):
                lines.append([y, z0, y, z1, "wall" if not open_space else "edge"])
            gaps = open_above.get(f, [])
            pieces = [(sp["y0"], sp["y1"])]
            for g0, g1 in gaps:
                pieces = [p for a, b in pieces for p in ((a, min(b, g0)), (max(a, g1), b)) if p[1] - p[0] > 1e-3]
            for a, b in pieces:
                if not open_space:
                    lines.append([a, z1 - SLAB, b, z1 - SLAB, "slab"])
                    lines.append([a, z1, b, z1, "slab"])
            if f == top:
                for g0, g1 in gaps if sp["type"] == "void" or (feat and feat.kind == "void") else []:
                    if feat and feat.kind == "void":
                        lines.append([max(g0, sp["y0"]), z1 + SKY, min(g1, sp["y1"]), z1 + SKY, "skylight"])
        if f == 0 or f == floors[0]:
            ys = [sp["y0"] for sp in spans[f]] + [sp["y1"] for sp in spans[f]]
            if ys:
                lines.append([min(ys), z0, max(ys), z0, "floor"])
    ys_top = [sp["y0"] for sp in spans.get(top, [])] + [sp["y1"] for sp in spans.get(top, [])]
    if ys_top:
        zt = base[top] + h
        for y in (min(ys_top), max(ys_top)):
            lines.append([y, zt, y, zt + PARAPET, "parapet"])
    sb = geo.site.setbacks_m
    depth = max((s.y + s.d for s in geo.spaces), default=0)
    ground = geo.site.levels_m["ground"]
    lines.append([-sb["front"], ground, depth + sb["rear"], ground, "ground"])
    lines.append([-sb["front"] - 3, 0.0, -sb["front"], 0.0, "road"])
    sun = noon_sun(LAT.get(city, 19.07), facing)
    notes = []
    if feat and feat.kind == "courtyard":
        walls_h = h * len(feat.floors)
        for s_ in sun:
            reach = feat.d - walls_h / math.tan(math.radians(s_["altitude_deg"])) if s_["from"] != "across" else None
            if reach is not None:
                notes.append(f"{s_['season'].title()} noon sun at {s_['altitude_deg']}° "
                             + (f"lights {min(reach, feat.d):.1f} m of the courtyard floor." if reach > 0 else "leaves the courtyard floor in shade."))
        notes.append(f"Open courtyard {feat.w:.1f} × {feat.d:.1f} m through {len(feat.floors)} floor(s); "
                     f"{', '.join(display(x) for x in feat.access) or 'no room'} open onto it.")
    if any(x["from"] == "across" for x in sun):
        notes.append("The plot faces east or west: the noon sun crosses this section side to side (south side in winter).")
    if not feat:
        elder = next((sp for sp in geo.spaces if sp.type == "bedroom_elder"), None)
        notes.append(f"Cut through the stair. " + (f"The elders' room is on floor {elder.floor}, " if elder else "")
                     + "bedrooms open off passages; the floors are linked only by the stair.")
    elif feat.kind == "void":
        notes.append(f"Double-height void {feat.w:.1f} × {feat.d:.1f} m over the living room, lit by a skylight; overlooked from "
                     + (", ".join(display(x) for x in feat.sees if 'living' not in x) or "the floor above") + ".")
    return {"axis": "y", "cut_x_m": cut_x, "through": host.id if host else None, "floor_height_m": h,
            "levels": {str(f): round(base[f], 3) for f in floors}, "spans": {str(f): v for f, v in spans.items()},
            "lines": [[round(v, 3) if isinstance(v, float) else v for v in ln] for ln in lines], "sun": sun, "notes": notes,
            "extent": {"y0": -sb["front"] - 3, "y1": depth + sb["rear"], "z1": base[top] + h + PARAPET + SKY if floors else h}}
