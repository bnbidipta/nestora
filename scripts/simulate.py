"""
Engineering simulation of a chosen design, run by .github/workflows/simulate.yml every 15 minutes (free GitHub runner):
  1. fetch houses whose metadata.sim.status is "queued" from Supabase
  2. write an EnergyPlus model (one zone per room; shared walls paired; doors between rooms; windows on outside walls;
     AirflowNetwork for wind- and buoyancy-driven air between rooms and through windows) and run it twice against the
     city weather file: free-running (how hot each room gets, hours above the ASHRAE 55 adaptive limit, air between
     rooms) and cooled to 26 C (cooling energy per room)
  3. wind-driven rain on each face from the weather file (ISO 15927-3 driving-rain formula)
  4. store the results on the house, only if the design was not changed meanwhile (same run key)
EnergyPlus (BSD licence) stands in for CONTAM: its AirflowNetwork is the same multizone pressure-network method, on the
same geometry, so one engine covers heat and airflow.
ponytail: floors between storeys are adiabatic (no heat or air through them); stairs are not modelled as open shafts;
windows open by a temperature rule, not by occupants; one internal-gain profile for all rooms.

Local use:  python scripts/simulate.py --twin house.json --epw city.epw [--idf-only out.idf]
Queue use:  python scripts/simulate.py --queue [--limit 5]   (AWS credentials in the environment; energyplus on PATH)
"""
import argparse
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Tuple

FT = 0.3048
WIN_H, SILL = 1.2, 0.9  # m
DOOR_W, DOOR_H = 0.9, 2.1
BEARING = {"North": 0, "East": 90, "South": 180, "West": 270}

HEAD = """Version, 26.2;
SimulationControl, No, No, No, No, Yes, No, 1;
Building, Nestora house, {north:.1f}, Suburbs, 0.04, 0.4, FullExterior, 25, 6;
Timestep, 4;
GlobalGeometryRules, UpperLeftCorner, Counterclockwise, World;
RunPeriod, Year, 1, 1, , 12, 31, ;
Site:GroundTemperature:BuildingSurface, 26, 26, 27, 28, 29, 28, 27, 27, 27, 27, 27, 26;
ScheduleTypeLimits, Fraction, 0, 1, Continuous;
ScheduleTypeLimits, Temperature, -60, 200, Continuous;
Schedule:Constant, Always, Fraction, 1;
Schedule:Constant, Gains, Fraction, 0.5;
Schedule:Constant, VentSetpoint, Temperature, 24;
Material, Plaster, MediumSmooth, 0.012, 0.72, 1860, 840;
Material, Brick230, Rough, 0.23, 0.81, 1820, 880;
Material, Brick115, Rough, 0.115, 0.81, 1820, 880;
Material, RCC150, MediumRough, 0.15, 1.58, 2300, 880;
Material, Tile, Smooth, 0.02, 1.1, 2000, 800;
Material, Wood35, MediumSmooth, 0.035, 0.15, 600, 1630;
WindowMaterial:SimpleGlazingSystem, ClearSingle, 5.8, 0.7, 0.8;
Construction, ExtWall, Plaster, Brick230, Plaster;
Construction, IntWall, Plaster, Brick115, Plaster;
Construction, Roof, RCC150, Plaster;
Construction, Slab, Tile, RCC150, Plaster;
Construction, Door, Wood35;
Construction, Glass, ClearSingle;
"""
AFN_HEAD = """AirflowNetwork:SimulationControl, AFN, MultizoneWithoutDistribution, SurfaceAverageCalculation, OpeningHeight, LowRise,
  500, ZeroNodePressures, 1.0E-4, 1.0E-6, -0.5, {azimuth:.1f}, {ratio:.3f};
AirflowNetwork:MultiZone:Component:SimpleOpening, WinOpening, 0.001, 0.65, 0.0001, 0.6;
AirflowNetwork:MultiZone:Component:SimpleOpening, DoorOpening, 0.002, 0.65, 0.0001, 0.6;
AirflowNetwork:MultiZone:Surface:Crack, WallCrack, 0.0005, 0.65;
"""


def _v(pts: List[Tuple[float, float, float]]) -> str:
    return ",\n  ".join(f"{x:.3f}, {y:.3f}, {z:.3f}" for x, y, z in pts)


def _surface(name, kind, cons, zone, bc, bc_obj, pts) -> str:
    sun = "SunExposed" if bc == "Outdoors" else "NoSun"
    wind = "WindExposed" if bc == "Outdoors" else "NoWind"
    return (f"BuildingSurface:Detailed, {name}, {kind}, {cons}, {zone}, , {bc}, {bc_obj}, {sun}, {wind}, autocalculate, {len(pts)},\n  "
            + _v(pts) + ";\n")


def _fen(name, kind, cons, host, bc_obj, pts) -> str:
    return f"FenestrationSurface:Detailed, {name}, {kind}, {cons}, {host}, {bc_obj}, autocalculate, , 1, {len(pts)},\n  " + _v(pts) + ";\n"


def _rooms(twin: Dict[str, Any]):
    """Rooms per floor in metres: (zone name, x0, y0, x1, y1, z0, z1, room)."""
    out, z = {}, 0.0
    for f in twin["floors"]:
        h = f.get("floor_height_ft", 10.5) * FT
        out[f["floor_no"]] = [(f"F{f['floor_no']}_{r['name']}"[:90], r["x"] * FT, r["y"] * FT, (r["x"] + r["length_ft"]) * FT,
                               (r["y"] + r["width_ft"]) * FT, z, z + h, r) for r in f["rooms"]]
        z += h
    return out


def _edges(x0, y0, x1, y1):
    """Room outline walked counterclockwise from above: (start, end, axis, fixed coordinate, outward sign)."""
    return [((x0, y0), (x1, y0), "y", y0, -1), ((x1, y0), (x1, y1), "x", x1, 1),
            ((x1, y1), (x0, y1), "y", y1, 1), ((x0, y1), (x0, y0), "x", x0, -1)]


def _split(edge, others, tol=0.06):
    """Pieces of one room edge: (s0, s1, neighbour zone or None), s along the edge from its start."""
    (ax, ay), (bx, by), axis, c, sign = edge
    lo, hi = (ax, bx) if axis == "y" else (ay, by)
    a, b = min(lo, hi), max(lo, hi)
    cuts = []
    for name, ox0, oy0, ox1, oy1 in others:
        for _, _, ax2, c2, sign2 in _edges(ox0, oy0, ox1, oy1):
            if ax2 != axis or sign2 != -sign or abs(c2 - c) > tol:
                continue
            olo, ohi = (ox0, ox1) if axis == "y" else (oy0, oy1)
            s, e = max(a, olo), min(b, ohi)
            if e - s > 0.1:
                cuts.append((s, e, name))
    cuts.sort()
    pieces, pos = [], a
    for s, e, name in cuts:
        if s > pos + 0.05:
            pieces.append((pos, s, None))
        s = max(s, pos)
        if e > s + 0.05:
            pieces.append((s, e, name))
        pos = max(pos, e)
    if b > pos + 0.05:
        pieces.append((pos, b, None))
    return pieces  # ascending coordinates along the edge's axis


def _pt(edge, s):
    return (s, edge[3]) if edge[2] == "y" else (edge[3], s)


def build_idf(twin: Dict[str, Any], cooled: bool = False) -> Tuple[str, Dict[str, Any]]:
    """EnergyPlus input for a twin (JSON form). Returns the IDF text and a map of names back to rooms and faces."""
    front = twin.get("plot", {}).get("orientation", "East")
    north = (BEARING.get(front, 90) + 180) % 360  # +y points away from the road
    floors = _rooms(twin)
    allx = [v for fl in floors.values() for r in fl for v in (r[1], r[3])]
    ally = [v for fl in floors.values() for r in fl for v in (r[2], r[4])]
    w, d = max(allx) - min(allx), max(ally) - min(ally)
    out = [HEAD.format(north=north)]
    if not cooled:
        out.append(AFN_HEAD.format(azimuth=(north + (0 if d >= w else 90)) % 180, ratio=min(w, d) / max(w, d)))
    names: Dict[str, Any] = {"zones": {}, "windows": {}, "doors": {}}
    pair_ids: Dict[Tuple[str, str, str], int] = {}
    top = max(floors)
    for fno, rooms in floors.items():
        above = floors.get(fno + 1, [])
        for zone, x0, y0, x1, y1, z0, z1, r in rooms:
            names["zones"][zone.upper()] = {"floor": fno, "room": r["name"], "type": r.get("type")}
            out.append(f"Zone, {zone};\n")
            others = [(o[0], o[1], o[2], o[3], o[4]) for o in rooms if o[0] != zone]
            ext_len, ext_walls = 0.0, []
            for edge in _edges(x0, y0, x1, y1):
                for s0, s1, nb in _split(edge, others):
                    p0, p1 = _pt(edge, s0), _pt(edge, s1)
                    if edge[0][0] > edge[1][0] or edge[0][1] > edge[1][1]:  # walking backwards along the axis
                        p0, p1 = p1, p0
                    pts = [(p0[0], p0[1], z1), (p0[0], p0[1], z0), (p1[0], p1[1], z0), (p1[0], p1[1], z1)]
                    if nb:
                        n = pair_ids.setdefault((min(zone, nb), max(zone, nb), _seg_key(p0, p1)), len(pair_ids))
                        me, other = (f"IZ{n}a", f"IZ{n}b") if zone < nb else (f"IZ{n}b", f"IZ{n}a")
                        out.append(_surface(me, "Wall", "IntWall", zone, "Surface", other, pts))
                        if not cooled and zone < nb:  # leakage through the wall, so every room has two air paths
                            out.append(f"AirflowNetwork:MultiZone:Surface, {me}, WallCrack;\n")
                        L = math.dist(p0, p1)
                        if L >= DOOR_W + 0.3 and zone < nb and _first_pair(names, zone, nb):
                            q0, q1 = _lerp(p0, p1, (L - DOOR_W) / 2 / L), _lerp(p0, p1, (L + DOOR_W) / 2 / L)
                            dpts = [(q0[0], q0[1], z0 + DOOR_H), (q0[0], q0[1], z0), (q1[0], q1[1], z0), (q1[0], q1[1], z0 + DOOR_H)]
                            dn, dother = f"D{n}a", f"D{n}b"
                            out.append(_fen(dn, "Door", "Door", me, dother, dpts))
                            out.append(_fen(dother, "Door", "Door", other, dn, _reverse_wall(dpts)))
                            names["doors"][dn.upper()] = {"floor": fno, "from": r["name"], "to": names["zones"][nb.upper()]["room"] if nb.upper() in names["zones"] else nb.split("_", 1)[1]}
                            if not cooled:
                                out.append(f"AirflowNetwork:MultiZone:Surface, {dn}, DoorOpening, , 1.0;\n")
                    else:
                        wn = f"X{len(names['windows']) + sum(1 for _ in ext_walls)}_{zone}"[:95]
                        out.append(_surface(wn, "Wall", "ExtWall", zone, "Outdoors", "", pts))
                        if not cooled:
                            out.append(f"AirflowNetwork:MultiZone:Surface, {wn}, WallCrack;\n")
                        ext_walls.append((wn, p0, p1, edge[4], edge[2]))
                        ext_len += math.dist(p0, p1)
            # windows: the room's window area spread over its outside walls, 1.2 m tall from a 0.9 m sill
            area = (r.get("window_area_sqft") or 0) * FT * FT
            for wn, p0, p1, sign, axis in ext_walls:
                L = math.dist(p0, p1)
                if area <= 0 or L < 0.8 or z1 - z0 < SILL + WIN_H + 0.1:
                    continue
                ww = min(area * L / ext_len / WIN_H, L - 0.4)
                if ww < 0.3:
                    continue
                q0, q1 = _lerp(p0, p1, (L - ww) / 2 / L), _lerp(p0, p1, (L + ww) / 2 / L)
                zb = z0 + SILL
                gn = f"W{len(names['windows'])}"
                out.append(_fen(gn, "Window", "Glass", wn, "", [(q0[0], q0[1], zb + WIN_H), (q0[0], q0[1], zb), (q1[0], q1[1], zb), (q1[0], q1[1], zb + WIN_H)]))
                face = _face(front, axis, sign)
                names["windows"][gn.upper()] = {"floor": fno, "room": r["name"], "face": face}
                if not cooled:
                    out.append(f"AirflowNetwork:MultiZone:Surface, {gn}, WinOpening, , 0.5, ZoneLevel;\n")
            fl = [(x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0)]  # clockwise from above: faces down
            ce = [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
            out.append(_surface(f"{zone}:floor", "Floor", "Slab", zone, "Ground" if fno == min(floors) else "Adiabatic", "", fl))
            covered = any(min(x1, a[3]) - max(x0, a[1]) > 0.5 and min(y1, a[4]) - max(y0, a[2]) > 0.5 for a in above)
            if fno == top or not covered:
                out.append(_surface(f"{zone}:roof", "Roof", "Roof", zone, "Outdoors", "", ce))
            else:
                out.append(_surface(f"{zone}:ceiling", "Ceiling", "Slab", zone, "Adiabatic", "", ce))
            out.append(f"ElectricEquipment, {zone}:gains, {zone}, Gains, Watts/Area, , 8, , 0, 0.5, 0;\n")
            if cooled:
                out.append(f"HVACTemplate:Zone:IdealLoadsAirSystem, {zone}, Cool26;\n")
                out.append(f"ZoneInfiltration:DesignFlowRate, {zone}:inf, {zone}, Always, AirChanges/Hour, , , , 0.5;\n")
            else:
                out.append(f"AirflowNetwork:MultiZone:Zone, {zone}, Temperature, VentSetpoint, 0.0, 0.0, 100.0, 0.0, 300000.0, Always;\n")
    if cooled:
        out.append("HVACTemplate:Thermostat, Cool26, , 10, , 26;\n")
        out.append("Output:Variable, *, Zone Ideal Loads Supply Air Total Cooling Energy, RunPeriod;\n")
    else:
        out.append("Output:Variable, *, Zone Mean Air Temperature, Hourly;\n")
        out.append("Output:Variable, Environment, Site Outdoor Air Drybulb Temperature, Hourly;\n")
        out.append("Output:Variable, *, AFN Linkage Node 1 to Node 2 Volume Flow Rate, RunPeriod;\n")
        out.append("Output:Variable, *, AFN Linkage Node 2 to Node 1 Volume Flow Rate, RunPeriod;\n")
    return "".join(out), names


def _seg_key(p0, p1) -> str:
    a, b = sorted([(round(p0[0], 2), round(p0[1], 2)), (round(p1[0], 2), round(p1[1], 2))])
    return f"{a[0]:.2f}_{a[1]:.2f}_{b[0]:.2f}_{b[1]:.2f}"


def _first_pair(names, a, b) -> bool:
    """One door per pair of rooms (on the first long enough shared wall)."""
    k = tuple(sorted((a, b)))
    seen = names.setdefault("_pairs", set())
    if k in seen:
        return False
    seen.add(k)
    return True


def _lerp(p, q, t):
    return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)


def _reverse_wall(pts):
    """The same rectangle seen from the other side: upper-left first, counterclockwise from that side."""
    (ax, ay, zt), (_, _, zb), (bx, by, _), _ = pts
    return [(bx, by, zt), (bx, by, zb), (ax, ay, zb), (ax, ay, zt)]


def _face(front: str, axis: str, sign: int) -> str:
    """Which side of the house a wall faces: front (road), back, left or right."""
    if axis == "y":
        return "front" if sign < 0 else "back"
    return "right" if sign > 0 else "left"


# ---- results ---------------------------------------------------------------------------------------------------
def adaptive_upper(t_out_hourly: List[float]) -> List[float]:
    """ASHRAE 55 adaptive comfort, 80% acceptability upper limit, from the 7-day running mean outdoor temperature."""
    out, daily = [], []
    for i in range(0, len(t_out_hourly), 24):
        daily.append(sum(t_out_hourly[i:i + 24]) / max(len(t_out_hourly[i:i + 24]), 1))
    for h in range(len(t_out_hourly)):
        dd = h // 24
        prev = daily[max(0, dd - 7):dd] or daily[:1]
        tpma = min(max(sum(prev) / len(prev), 10), 33.5)
        out.append(0.31 * tpma + 17.8 + 3.5)
    return out


def driving_rain(epw_path: str, front: str) -> Dict[str, Any]:
    """ISO 15927-3 annual wind-driven rain on each face (litres per m2 of wall, open-site airfield index)."""
    face_bearing = {"front": BEARING.get(front, 90)}
    face_bearing["back"] = (face_bearing["front"] + 180) % 360
    face_bearing["right"] = (face_bearing["front"] + 90) % 360
    face_bearing["left"] = (face_bearing["front"] + 270) % 360
    tot = {k: 0.0 for k in face_bearing}
    rain_h, rain_mm = 0, 0.0
    with open(epw_path, encoding="latin-1") as f:
        for i, row in enumerate(csv.reader(f)):
            if i < 8 or len(row) < 35:
                continue
            try:
                wd, ws, r = float(row[20]), float(row[21]), float(row[33])
            except ValueError:
                continue
            if r <= 0 or r >= 999:
                continue
            rain_h += 1
            rain_mm += r
            for k, b in face_bearing.items():
                c = math.cos(math.radians(wd - b))
                if c > 0:
                    tot[k] += 2 / 9 * ws * r ** (8 / 9) * c
    if rain_h == 0:
        return {"available": False, "why": "The weather file has no hourly rain."}
    worst = max(tot, key=tot.get)
    return {"available": True, "annual_rain_mm": round(rain_mm), "faces_l_m2": {k: round(v, 1) for k, v in tot.items()},
            "worst_face": worst, "why": f"Most wind-driven rain hits the {worst} face: give it deeper chhajjas and waterproof plaster."}


def _read_csv(path: str) -> Tuple[List[str], List[List[float]]]:
    with open(path, encoding="utf-8", errors="replace") as f:
        rows = list(csv.reader(f))
    head, data = rows[0], []
    for r in rows[1:]:
        try:
            data.append([float(x) if x.strip() else math.nan for x in r[1:]])
        except ValueError:
            continue
    return head[1:], data


def run_energyplus(idf: str, epw: str, workdir: str, expand: bool) -> str:
    os.makedirs(workdir, exist_ok=True)
    path = os.path.join(workdir, "in.idf")
    open(path, "w", encoding="utf-8").write(idf)
    cmd = ["energyplus", "-w", epw, "-d", workdir, "-r"] + (["-x"] if expand else []) + [path]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    err = os.path.join(workdir, "eplusout.err")
    if p.returncode != 0 or not os.path.exists(os.path.join(workdir, "eplusout.csv")):
        tail = open(err, encoding="utf-8", errors="replace").read()[-3000:] if os.path.exists(err) else p.stderr[-3000:]
        raise RuntimeError("EnergyPlus failed:\n" + tail)
    return os.path.join(workdir, "eplusout.csv")


def simulate(twin: Dict[str, Any], epw: str, workdir: str) -> Dict[str, Any]:
    t0 = time.time()
    front = twin.get("plot", {}).get("orientation", "East")
    idf, names = build_idf(twin, cooled=False)
    head, data = _read_csv(run_energyplus(idf, epw, os.path.join(workdir, "free"), expand=False))
    tout_col = next(i for i, h in enumerate(head) if "Site Outdoor Air Drybulb" in h)
    hourly = [r for r in data if not math.isnan(r[tout_col])]
    tout = [r[tout_col] for r in hourly]
    upper = adaptive_upper(tout)
    zones: Dict[str, Dict[str, Any]] = {}
    for i, h in enumerate(head):
        if "Zone Mean Air Temperature" not in h:
            continue
        zn = h.split(":Zone Mean")[0].strip().upper()
        meta = names["zones"].get(zn)
        if not meta:
            continue
        ts = [r[i] for r in hourly]
        zones[zn] = {**meta, "max_c": round(max(ts), 1), "mean_c": round(sum(ts) / len(ts), 1),
                     "hot_hours": sum(1 for t, u in zip(ts, upper) if t > u)}
    # average air between rooms over the year (m3/h), net direction from the larger of the two flows
    flows = []
    last = data[-1]
    for i, h in enumerate(head):
        if "Node 1 to Node 2 Volume Flow Rate" not in h:
            continue
        key = h.split(":AFN Linkage")[0].strip().upper()
        j = next((k for k, h2 in enumerate(head) if h2.startswith(key + ":AFN Linkage Node 2 to Node 1")), None)
        f12, f21 = last[i] * 3600, (last[j] * 3600 if j is not None else 0)
        if key in names["doors"]:
            dd = names["doors"][key]
            src, dst = (dd["from"], dd["to"]) if f12 >= f21 else (dd["to"], dd["from"])
            flows.append({"floor": dd["floor"], "from": src, "to": dst, "m3h": round(abs(f12 - f21), 1), "kind": "door"})
        elif key in names["windows"]:
            ww = names["windows"][key]
            flows.append({"floor": ww["floor"], "room": ww["room"], "face": ww["face"], "in_m3h": round(f12, 1), "out_m3h": round(f21, 1), "kind": "window"})
    # cooled run
    idf2, _ = build_idf(twin, cooled=True)
    head2, data2 = _read_csv(run_energyplus(idf2, epw, os.path.join(workdir, "cooled"), expand=True))
    cool_total = 0.0
    for i, h in enumerate(head2):
        if "Ideal Loads Supply Air Total Cooling Energy" not in h:
            continue
        zn = h.split(" IDEAL LOADS AIR SYSTEM")[0].strip().upper()
        kwh = data2[-1][i] / 3.6e6
        cool_total += kwh
        if zn in zones:
            zones[zn]["cooling_kwh_year"] = round(kwh)
    hot = sorted(zones.values(), key=lambda z: -z["hot_hours"])
    return {
        "status": "done", "engine": "EnergyPlus 26.2 (AirflowNetwork)", "seconds": round(time.time() - t0),
        "weather": os.path.basename(epw), "comfort_rule": "ASHRAE 55 adaptive, 80% acceptability upper limit",
        "zones": list(zones.values()), "airflow": flows, "cooling_kwh_year": round(cool_total),
        "rain": driving_rain(epw, front),
        "summary": (f"Hottest room: {hot[0]['room']} (floor {hot[0]['floor']}), {hot[0]['hot_hours']} hours a year above the comfort limit, "
                    f"up to {hot[0]['max_c']} C. Cooling all rooms to 26 C: about {round(cool_total):,} kWh a year.") if hot else "",
    }


# ---- queue -----------------------------------------------------------------------------------------------------
def queue(limit: int, epw: str) -> None:
    """Simulates the houses waiting in the AWS store (metadata.sim.status "queued")."""
    for k, v in {"NESTORA_TABLE": "nestora-houses", "NESTORA_BODIES": "nestora-bodies-321321189253", "AWS_DEFAULT_REGION": "ap-south-1"}.items():
        os.environ.setdefault(k, v)
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from backend.app.services.repository import HouseTwinRepository as R
    ids = R.queued("sim")[:limit]
    if not ids:
        print("nothing queued")
        return
    for hid in ids:
        t = R.get(hid)
        if not t:
            continue
        twin = json.loads(t.model_dump_json())
        run = twin["metadata"]["sim"]["key"]
        work = tempfile.mkdtemp(prefix="sim_")
        try:
            res = simulate(twin, epw, work)
        except Exception as e:  # noqa: BLE001 - record the failure on the house, keep going with the rest
            res = {"status": "failed", "why": str(e)[-1500:]}
        finally:
            shutil.rmtree(work, ignore_errors=True)

        def put(cur, res=res, run=run):
            if (cur.metadata.get("sim") or {}).get("key") != run:
                return False
            cur.metadata["sim"] = {**res, "key": run, "at": time.time()}
        if R.update(hid, put) is None:
            print(hid, "changed meanwhile; dropped")
            continue
        print(hid, res["status"], res.get("seconds", ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--twin")
    ap.add_argument("--epw", default=os.environ.get("NESTORA_EPW", ""))
    ap.add_argument("--idf-only")
    ap.add_argument("--queue", action="store_true")
    ap.add_argument("--limit", type=int, default=5)
    a = ap.parse_args()
    if a.queue:
        return queue(a.limit, a.epw)
    twin = json.load(open(a.twin, encoding="utf-8"))
    if a.idf_only:
        open(a.idf_only, "w", encoding="utf-8").write(build_idf(twin)[0])
        open(a.idf_only.replace(".idf", "_cooled.idf"), "w", encoding="utf-8").write(build_idf(twin, cooled=True)[0])
        return
    res = simulate(twin, a.epw, tempfile.mkdtemp(prefix="sim_"))
    print(json.dumps(res, indent=1)[:4000])
    if res["status"] != "done" or not res["zones"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
