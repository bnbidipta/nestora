/* eslint-disable @typescript-eslint/no-explicit-any */
/**
 * Weather modes for the 3D house:
 * - rain: falling drops blown from the face that gets most wind-driven rain (EnergyPlus weather file); standing water up
 *   to the plinth when the street floods
 * - snow: a visual only (structural snow load is applied only where the code asks for it)
 * - heat: rooms tinted by hours above the comfort limit (EnergyPlus), or by the quick summer rating until it arrives
 * - air: arrows for air moving between rooms and through windows (EnergyPlus AirflowNetwork)
 */
import * as THREE from 'three';

export type Weather = 'clear' | 'rain' | 'snow' | 'heat' | 'air';
type P = (x: number, y: number, z: number) => THREE.Vector3;
type RoomBox = { floor: number; name: string; x: number; y: number; l: number; w: number; base: number; h: number };

const FACE_DIR: Record<string, [number, number]> = { front: [0, -1], back: [0, 1], left: [-1, 0], right: [1, 0] };

export function addWeather(scene: THREE.Scene, P: P, mode: Weather, t: any, rooms: RoomBox[], W: number, D: number, H: number) {
  const disposables: { dispose(): void }[] = [];
  let step = (_dt: number) => {};
  const sim = t.metadata?.sim?.status === 'done' ? t.metadata.sim : null;
  if (mode === 'rain' || mode === 'snow') {
    const n = mode === 'rain' ? 5000 : 2500, pos = new Float32Array(n * 3);
    const span = Math.max(W, D) * 1.6, top = H + 25;
    for (let i = 0; i < n; i++) { pos[i * 3] = (Math.random() - 0.5) * span + W / 2; pos[i * 3 + 1] = Math.random() * top; pos[i * 3 + 2] = (Math.random() - 0.5) * span + D / 2; }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    const m = new THREE.PointsMaterial({ color: mode === 'rain' ? 0x4f6f9a : 0xffffff, size: mode === 'rain' ? 0.7 : 1.1, transparent: true, opacity: mode === 'rain' ? 0.75 : 0.95 });
    const pts = new THREE.Points(g, m);
    // the points live in plan feet (x across, y height, z depth); P() places the plan origin in the scene
    const o = P(0, 0, 0);
    pts.position.copy(o);
    pts.scale.set(1, 1, -1);  // P() flips depth
    scene.add(pts);
    disposables.push(g, m, { dispose: () => scene.remove(pts) });
    const worst = sim?.rain?.available ? sim.rain.worst_face : 'front';
    const [wx, wz] = FACE_DIR[worst] ?? [0, -1];
    const fall = mode === 'rain' ? 45 : 4, drift = mode === 'rain' ? 9 : 1.5;
    step = (dt) => {
      for (let i = 0; i < n; i++) {
        pos[i * 3 + 1] -= fall * dt * (mode === 'snow' ? 0.6 + (i % 7) / 10 : 1);
        pos[i * 3] -= wx * drift * dt + (mode === 'snow' ? Math.sin((pos[i * 3 + 1] + i) * 0.3) * 0.02 : 0);
        pos[i * 3 + 2] -= wz * drift * dt;
        if (pos[i * 3 + 1] < 0) { pos[i * 3 + 1] = top; pos[i * 3] = (Math.random() - 0.5) * span + W / 2; pos[i * 3 + 2] = (Math.random() - 0.5) * span + D / 2; }
      }
      g.attributes.position.needsUpdate = true;
    };
    if (mode === 'rain' && t.metadata?.brief?.flood_prone) {  // monsoon waterlogging up to just under the raised plinth
      const wg = new THREE.PlaneGeometry(W * 2, D * 2), wm = new THREE.MeshStandardMaterial({ color: 0x5b7a8c, transparent: true, opacity: 0.55, roughness: 0.1 });
      const water = new THREE.Mesh(wg, wm);
      water.rotation.x = -Math.PI / 2;
      water.position.copy(P(W / 2, D / 2, -0.4));
      scene.add(water);
      disposables.push(wg, wm, { dispose: () => scene.remove(water) });
    }
  }
  if (mode === 'heat') {
    const zones: any[] = sim?.zones ?? [];
    const maxHot = Math.max(1, ...zones.map((z) => z.hot_hours ?? 0));
    const quick: Record<string, number> = { cool: 0.15, warm: 0.5, hot: 0.9, interior: 0.3 };
    for (const r of rooms) {
      const z = zones.find((q) => q.floor === r.floor && q.room === r.name);
      const v = z ? (z.hot_hours ?? 0) / maxHot : quick[t.climate?.rooms?.[r.name]?.rating] ?? 0.3;
      const c = new THREE.Color().setHSL(0.62 - 0.62 * v, 0.75, 0.5);
      const g = new THREE.BoxGeometry(r.l - 0.4, r.h - 0.6, r.w - 0.4), m = new THREE.MeshBasicMaterial({ color: c, transparent: true, opacity: 0.35, depthWrite: false });
      const box = new THREE.Mesh(g, m);
      box.position.copy(P(r.x + r.l / 2, r.y + r.w / 2, r.base + r.h / 2));
      scene.add(box);
      disposables.push(g, m, { dispose: () => scene.remove(box) });
    }
  }
  if (mode === 'air' && sim) {
    const at = (floor: number, name: string) => rooms.find((r) => r.floor === floor && r.name === name);
    const flows: any[] = sim.airflow ?? [];
    const big = Math.max(1, ...flows.map((f) => f.m3h ?? Math.max(f.in_m3h ?? 0, f.out_m3h ?? 0)));
    for (const f of flows) {
      if (f.kind === 'door') {
        const a = at(f.floor, f.from), b = at(f.floor, f.to);
        if (!a || !b || f.m3h < 1) continue;
        const pa = P(a.x + a.l / 2, a.y + a.w / 2, a.base + 4), pb = P(b.x + b.l / 2, b.y + b.w / 2, b.base + 4);
        const dir = pb.clone().sub(pa), len = dir.length();
        const arrow = new THREE.ArrowHelper(dir.normalize(), pa, len, 0x0ea5e9, Math.min(3, len * 0.3), 1.5);
        (arrow.line.material as THREE.LineBasicMaterial).linewidth = 1 + 3 * f.m3h / big;
        scene.add(arrow);
        disposables.push({ dispose: () => { scene.remove(arrow); arrow.dispose(); } });
      } else {
        const r = at(f.floor, f.room), d = FACE_DIR[f.face];
        if (!r || !d) continue;
        const inflow = (f.in_m3h ?? 0) >= (f.out_m3h ?? 0);
        const edge = P(r.x + r.l / 2 + d[0] * r.l / 2, r.y + r.w / 2 + d[1] * r.w / 2, r.base + 4);
        const out = P(r.x + r.l / 2 + d[0] * (r.l / 2 + 6), r.y + r.w / 2 + d[1] * (r.w / 2 + 6), r.base + 4);
        const [from, to] = inflow ? [out, edge] : [edge, out];
        const dir = to.clone().sub(from);
        const arrow = new THREE.ArrowHelper(dir.clone().normalize(), from, dir.length(), inflow ? 0x22c55e : 0xf97316, 2, 1.2);
        scene.add(arrow);
        disposables.push({ dispose: () => { scene.remove(arrow); arrow.dispose(); } });
      }
    }
  }
  return { disposables, step };
}

/** One line under the 3D view saying where the numbers come from. */
export function weatherNote(mode: Weather, t: any): string {
  const sim = t.metadata?.sim;
  const done = sim?.status === 'done';
  const pending = sim?.status === 'queued' ? ' EnergyPlus is simulating this design (results in 5–15 minutes).' : sim?.status === 'failed' ? ' The simulation could not run for this design.' : '';
  if (mode === 'rain') return done && sim.rain?.available ? `${sim.rain.annual_rain_mm} mm of rain a year. ${sim.rain.why}` : `Rain blown from the front until the simulation reports the wind.${pending}`;
  if (mode === 'snow') return 'Snow is shown for the look only. The structure carries a snow load only where IS 875 Part 4 asks for one (none in Mumbai).';
  if (mode === 'heat') return done ? `${sim.summary} Blue: comfortable all year; red: most hours above the ${sim.comfort_rule} limit.` : `Quick estimate from summer sun on the walls.${pending}`;
  if (mode === 'air') return done ? 'Blue arrows: air moving between rooms through doors. Green: fresh air in at a window; orange: air out. Yearly averages from EnergyPlus.' : `Airflow comes from the EnergyPlus simulation.${pending}`;
  return '';
}
