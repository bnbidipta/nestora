/* eslint-disable @typescript-eslint/no-explicit-any */
/**
 * Services and structure inside the 3D house: water lines in the walls, drains under the floors, wiring in the ceiling,
 * stacks and vents, tanks, the sump and the site drains; and the frame (footings, columns, plinth and floor beams).
 * Everything comes from the backend (twin.mep_routes with heights z_ft per run, twin.structure); plan feet.
 */
import * as THREE from 'three';

export type XLayer = 'water' | 'drain' | 'power' | 'structure';
type P3 = (x: number, y: number, z: number) => THREE.Vector3;

const COL = { water: '#0891B2', hot: '#DC2626', waste: '#2563EB', soil: '#1E3A8A', power: '#EAB308', point: '#F59E0B', site: '#64748B', rain: '#0EA5E9', frame: '#9CA3AF', footing: '#6B7280' };

/** The house's own materials made see-through, so the services inside show. */
export function xrayMaterials(byKind: (k: any, c?: string, up?: boolean) => THREE.Material) {
  const cache = new Map<THREE.Material, THREE.Material>();
  const made: THREE.Material[] = [];
  const fn = (k: any, c?: string, up?: boolean) => {
    const m = byKind(k, c, up);
    if (!cache.has(m)) {
      const x = m.clone();
      x.transparent = true; x.opacity = k === 'glass' ? 0.1 : 0.14; x.depthWrite = false;
      cache.set(m, x); made.push(x);
    }
    return cache.get(m)!;
  };
  return { byKind: fn, dispose: () => made.forEach((m) => m.dispose()) };
}

export function addServices(scene: THREE.Scene, P: P3, routes: any, structure: any, floorBase: (floorNo: number) => number,
  floorHeight: (floorNo: number) => number, roofZ: number, layers: Set<XLayer>,
  topAt: (x: number, y: number) => number = () => roofZ): { dispose(): void }[] {
  const out: { dispose(): void }[] = [];
  const mats = new Map<string, THREE.MeshStandardMaterial>();
  const mat = (c: string) => {
    if (!mats.has(c)) { const m = new THREE.MeshStandardMaterial({ color: c, roughness: 0.5, emissive: c, emissiveIntensity: 0.25 }); mats.set(c, m); out.push(m); }
    return mats.get(c)!;
  };
  const up = new THREE.Vector3(0, 1, 0);
  // one straight piece of pipe between two scene points
  const pipe = (a: THREE.Vector3, b: THREE.Vector3, r: number, c: string) => {
    const len = a.distanceTo(b);
    if (len < 0.05) return;
    const g = new THREE.CylinderGeometry(r, r, len, 8);
    out.push(g);
    const m = new THREE.Mesh(g, mat(c));
    m.position.copy(a).add(b).multiplyScalar(0.5);
    m.quaternion.setFromUnitVectors(up, b.clone().sub(a).normalize());
    scene.add(m);
  };
  const box = (x: number, y: number, z0: number, w: number, d: number, h: number, c: string) => {
    const g = new THREE.BoxGeometry(w, h, d);
    out.push(g);
    const m = new THREE.Mesh(g, mat(c));
    m.position.copy(P(x, y, z0 + h / 2));
    scene.add(m);
  };
  /** A run: up/down from its start fixture, along the path at its height, then up/down to its end fixture. */
  const run = (path: number[][], base: number, z: number, r: number, c: string, zFrom?: number | null, zTo?: number | null) => {
    if (!path?.length) return;
    const pts = path.map(([x, y]) => P(x, y, base + z));
    if (zFrom != null) pipe(P(path[0][0], path[0][1], base + zFrom), pts[0], r, c);
    for (let i = 1; i < pts.length; i++) pipe(pts[i - 1], pts[i], r, c);
    const e = path[path.length - 1];
    if (zTo != null) pipe(pts[pts.length - 1], P(e[0], e[1], base + zTo), r, c);
  };
  const m = routes ?? {};
  const mm = (d: number) => Math.max(0.06, d / 304.8 / 2);  // pipe radius in ft from diameter (mm), drawn at least visible

  for (const [fk, fl] of Object.entries<any>(m.floors ?? {})) {
    const fno = Number(fk), base = floorBase(fno);
    if (layers.has('water')) for (const w of fl.water ?? []) run(w.path, base, w.z_ft ?? 1, mm(w.dia_mm ?? 20), w.hot ? COL.hot : COL.water, w.z_from, w.z_to);
    if (layers.has('drain')) for (const d of fl.drains ?? []) run(d.path, base, d.z_ft ?? -0.75, mm(d.dia_mm ?? 75), d.kind === 'soil' ? COL.soil : COL.waste, d.z_from, null);
    if (layers.has('power')) for (const c of fl.conduits ?? []) run(c.path, base, c.z_ft ?? floorHeight(fno) - 1, 0.05, c.kind === 'circuit' ? COL.power : COL.point, c.z_from, c.z_to);
    if (layers.has('power')) for (const x of fl.fixtures ?? []) {
      if (!['switchboard', 'socket', 'light', 'fan', 'ac'].includes(x.kind)) continue;
      const z = x.z_ft ?? floorHeight(fno) - 0.9;
      box(x.x, x.y, base + z - 0.2, 0.5, 0.5, 0.4, x.kind === 'switchboard' ? COL.power : COL.point);
    }
  }
  const ground = floorBase(0);
  if (layers.has('drain')) {
    for (const s of m.stacks ?? []) {  // soil/waste stack: from below the ground floor to its vent above the roof
      const v = (m.vents ?? []).find((q: any) => Math.abs(q.at[0] - s[0]) < 0.01 && Math.abs(q.at[1] - s[1]) < 0.01);
      pipe(P(s[0], s[1], ground - 2), P(s[0], s[1], v ? v.top_ft : roofZ + 5), mm(110), COL.soil);
    }
    for (const u of m.underground ?? []) run(u, ground, -2, mm(110), COL.site);
    for (const sw of m.sewer_runs ?? [m.sewer ?? []]) run(sw, ground, -2.5, mm(150), COL.site);
    for (const c of m.inspection_chambers ?? []) box(c[0], c[1], ground - 2.8, 2, 2, 2.9, COL.site);
    for (const g of m.gully_traps ?? []) box(g[0], g[1], ground - 1.5, 1, 1, 1.6, COL.waste);
    if (m.septic) {  // no sewer: septic tank and soak pit underground in the front open space
      box(m.septic.at[0], m.septic.at[1], ground - 1 - m.septic.liquid_depth_m / 0.3048, m.septic.breadth_m / 0.3048, m.septic.length_m / 0.3048,
        (m.septic.liquid_depth_m + m.septic.freeboard_m) / 0.3048, COL.site);
      const r = m.septic.soak_pit_dia_m / 0.3048 / 2, h = m.septic.soak_pit_depth_m / 0.3048;
      const g = new THREE.CylinderGeometry(r, r, h, 16); out.push(g);
      const pit = new THREE.Mesh(g, mat(COL.site)); pit.position.copy(P(m.septic.soak_pit_at[0], m.septic.soak_pit_at[1], ground - 1 - h / 2)); scene.add(pit);
    }
    for (const c of m.clashes ?? []) {  // a drain crossing a beam: red ring where the sleeve goes
      const g = new THREE.TorusGeometry(0.6, 0.12, 8, 24); out.push(g);
      const t = new THREE.Mesh(g, mat('#DC2626')); t.position.copy(P(c.at[0], c.at[1], floorBase(c.floor) - 0.75)); t.rotation.x = Math.PI / 2; scene.add(t);
    }
    for (const d of m.downpipes ?? []) {  // {at, top_ft} per roof level; older designs store bare points
      const [x, y] = Array.isArray(d) ? d : d.at;
      pipe(P(x, y, Array.isArray(d) ? roofZ : ground + d.top_ft), P(x, y, d.bottom_ft ? ground + d.bottom_ft : ground - 1), mm(100), COL.rain);
    }
  }
  if (layers.has('water')) {
    if (m.overhead_tank) {  // tank on the roof, sized by the storage rule
      const litres = m.storage?.overhead_tank_l ?? 1000, h = 4, rad = Math.sqrt(litres / 1000 / (Math.PI * h * 0.3048)) / 0.3048;
      const g = new THREE.CylinderGeometry(rad, rad, h, 16); out.push(g);
      const t = new THREE.Mesh(g, mat(COL.water)); t.position.copy(P(m.overhead_tank[0], m.overhead_tank[1], roofZ + h / 2)); scene.add(t);
    }
    if (m.sump) box(m.sump[0], m.sump[1], ground - 5, 5, 5, 4.5, COL.water);
    if (m.pump_line) run(m.pump_line, ground, -0.5, mm(25), COL.water, null, roofZ - ground);
  }
  if (layers.has('power')) {
    for (const b of m.boards ?? (m.distribution_board ? [{ floor: 0, at: m.distribution_board }] : []))
      box(b.at[0], b.at[1], floorBase(b.floor) + 4, 1.2, 0.5, 1.6, COL.power);
    if (m.meter) box(m.meter[0], m.meter[1], ground + 3, 1, 0.5, 1.2, COL.power);
  }
  if (layers.has('structure') && structure?.columns?.length) {
    const cols = structure.columns;
    const depth = structure.foundation?.depth_ft ?? 5, sbc = structure.foundation?.bearing_capacity_kn_m2 ?? 150;
    const raft = structure.foundation?.type === 'raft';
    const des = structure.design?.status === 'done' ? structure.design : null;  // the full design, once it has run
    const key = (x: number, y: number) => `${x.toFixed(2)},${y.toFixed(2)}`;
    const dCol = new Map<string, any>(), dFoot = new Map<string, any>();
    for (const c of des?.columns ?? []) if (c.storey === 1) dCol.set(key(c.at_ft[0], c.at_ft[1]), c);
    for (const f of des?.footings ?? []) dFoot.set(key(f.at_ft[0], f.at_ft[1]), f);
    const beamD = Math.max(...(des ? des.beams.map((b: any) => b.D_mm) : (structure.beams ?? [{ depth_mm: 450 }]).map((b: any) => b.depth_mm ?? 450))) / 304.8;
    for (const c of cols) {
      const dc = dCol.get(key(c.x, c.y));
      const w = (dc?.b_mm ?? c.size_mm ?? 300) / 304.8, d = (dc?.D_mm ?? c.size_y_mm ?? c.size_mm ?? 300) / 304.8;
      box(c.x, c.y, ground - depth, w, d, topAt(c.x, c.y) - ground + depth, COL.frame);  // up to the roof it holds
      if (!raft) {  // isolated footing sized from the column load and the soil
        const df = dFoot.get(key(c.x, c.y));
        const side = df ? df.side_m / 0.3048 : Math.sqrt(((c.load_tons ?? 10) * 9.81 * 1.1) / sbc) / 0.3048;
        box(c.x, c.y, ground - depth, side, side, df ? df.depth_mm / 304.8 : 1.2, COL.footing);
      }
    }
    if (raft) {
      const xs0 = cols.map((c: any) => c.x), ys0 = cols.map((c: any) => c.y);
      const x0 = Math.min(...xs0), x1 = Math.max(...xs0), y0 = Math.min(...ys0), y1 = Math.max(...ys0);
      box((x0 + x1) / 2, (y0 + y1) / 2, ground - depth, x1 - x0 + 3, y1 - y0 + 3, 1.5, COL.footing);
    }
    // beams on the column grid: the plinth beam at ground level and one at every floor slab and the roof
    const xs = [...new Set(cols.map((c: any) => c.x))].sort((a: any, b: any) => a - b) as number[];
    const ys = [...new Set(cols.map((c: any) => c.y))].sort((a: any, b: any) => a - b) as number[];
    const levels = [ground, ...Object.keys(m.floors ?? { 0: 1 }).map(Number).map((f) => floorBase(f) + floorHeight(f))];
    const t = 0.75;
    for (const z of levels) {
      const reach = (x: number, y: number) => topAt(x, y) >= z - 0.1;  // a beam only where both columns go up to it
      for (const y of ys) for (let i = 1; i < xs.length; i++) if (reach(xs[i - 1], y) && reach(xs[i], y)) box((xs[i - 1] + xs[i]) / 2, y, z - beamD, xs[i] - xs[i - 1], t, beamD, COL.frame);
      for (const x of xs) for (let i = 1; i < ys.length; i++) if (reach(x, ys[i - 1]) && reach(x, ys[i])) box(x, (ys[i - 1] + ys[i]) / 2, z - beamD, t, ys[i] - ys[i - 1], beamD, COL.frame);
    }
  }
  return out;
}
