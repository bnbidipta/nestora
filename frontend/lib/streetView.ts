/**
 * A street-view snapshot of a design's 3D model (1344x768 PNG): from across the road, a little above eye level,
 * 28 mm lens, golden-hour sun. It is the guide image the GPU service repaints into a photo, so it must show the
 * exact house: same geometry and finishes as the 3D view.
 */
import * as THREE from 'three';
import { Look, PlacedOpening, buildHouse, placedOpenings } from './house3d';
import { addHouse, materials } from './houseScene';
import type { HouseTwin } from './twin';

export interface SnapRoom { f: number; name: string; t: string; x: number; y: number; w: number; d: number }
const W = 1344, H = 768, FT = 3.28084;

/** Exact depth from the same camera: white = near, black = far (the convention depth ControlNets are trained on). */
const DEPTH = new THREE.ShaderMaterial({
  uniforms: { near: { value: 1 }, far: { value: 100 } },
  vertexShader: 'varying float vD; void main() { vec4 mv = modelViewMatrix * vec4(position, 1.0); vD = -mv.z; gl_Position = projectionMatrix * mv; }',
  fragmentShader: 'uniform float near; uniform float far; varying float vD; void main() { float t = clamp((vD - near) / (far - near), 0.0, 1.0); gl_FragColor = vec4(vec3(1.0 - t), 1.0); }',
  side: THREE.DoubleSide,
});

export interface StreetShot { color: string; depth?: string; windows?: string; scene?: THREE.Scene }

export function streetView(rooms: SnapRoom[], look: Look | undefined, plot?: [number, number, number, number], type = 'image/png',
  opts: { openings?: PlacedOpening[]; depth?: boolean; floorHeights?: Record<number, number> } = {}): StreetShot {
  const ex = look?.exterior;
  const elevation = ex?.photo_view === 'front_elevation', dusk = ex?.photo_time === 'dusk';
  const floorNos = Array.from(new Set(rooms.map((r) => r.f))).sort((a, b) => a - b);
  const house = buildHouse(floorNos.map((f) => ({
    floor_no: f, floor_height_ft: opts.floorHeights?.[f] ?? 10,
    rooms: rooms.filter((r) => r.f === f).map((r) => ({ name: r.name, type: r.t, x: r.x, y: r.y, length_ft: r.w, width_ft: r.d, exterior: true })),
  })), () => undefined, { look, plot, openings: opts.openings });
  const xs = rooms.flatMap((r) => [r.x, r.x + r.w]), ys = rooms.flatMap((r) => [r.y, r.y + r.d]);
  // frame the whole plot (compound wall included), as the Blender camera does
  const [minX, minY, maxX, maxY] = plot ?? [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
  const span = Math.max(maxX - minX, maxY - minY, house.roofTop * 1.4);
  const P = (x: number, y: number, z: number) => new THREE.Vector3(x - cx, z, cy - y);

  const gl = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
  gl.setSize(W, H, false);
  gl.shadowMap.enabled = true;
  gl.shadowMap.type = THREE.PCFSoftShadowMap;
  gl.toneMapping = THREE.NeutralToneMapping;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(dusk ? '#2E3E5E' : '#B9D3EA');
  scene.add(new THREE.HemisphereLight(dusk ? 0x7f8fb5 : 0xdfeaf5, 0x8a7f6a, dusk ? 0.85 : 1.0));
  const sun = new THREE.DirectionalLight(dusk ? 0xffb37a : 0xffd9a8, dusk ? 1.4 : 2.6);  // low warm sun from the front-right
  const R = span * 2;
  sun.position.set(R * 0.9, R * 0.45, R * 0.8);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -R, right: R, top: R, bottom: -R, near: 1, far: R * 5 });
  scene.add(sun);
  const disp: { dispose: () => void }[] = [];
  const plane = (w: number, d: number, colour: string, x: number, y: number, z: number) => {
    const g = new THREE.PlaneGeometry(w, d), m = new THREE.MeshStandardMaterial({ color: colour, roughness: 1 });
    const mesh = new THREE.Mesh(g, m);
    mesh.rotation.x = -Math.PI / 2;
    mesh.position.copy(P(x, y, z));
    mesh.receiveShadow = true;
    scene.add(mesh); disp.push(g, m);
  };
  plane(4000, 4000, '#7E9A5A', cx, cy, -0.55);  // ground to the horizon
  plane((plot ? plot[2] - plot[0] : maxX - minX) + 200, 24, '#55585C', cx, (plot ? plot[1] : minY) - 13, -0.5);  // the road
  const mats = materials(look, undefined);
  const geos = addHouse(scene, house, P, mats.byKind);
  landscape(scene, ex?.landscape, plot ?? [minX, minY, maxX, maxY], [Math.min(...xs), Math.max(...xs)], P, disp);

  const front = plot ? plot[1] : minY;
  const hx = (Math.min(...xs) + Math.max(...xs)) / 2, hy0 = Math.min(...ys);
  // street: 28 mm from across the road, three-quarter; front elevation: 50 mm, centred on the house front, eye level
  const camera = new THREE.PerspectiveCamera(elevation ? 27 : 46.4, W / H, 0.5, 5000);
  if (elevation) {
    camera.position.copy(P(hx, front - span * 1.05, house.roofTop * 0.38));
    camera.lookAt(P(hx, hy0, house.roofTop * 0.45));
  } else {
    camera.position.copy(P(cx + span * 0.42, front - span * 0.62, 1.8 * FT));
    camera.lookAt(P(cx, cy, house.roofTop * 0.42));
  }
  gl.render(scene, camera);
  const url = gl.domElement.toDataURL(type, 0.85);
  let depth: string | undefined, windows: string | undefined;
  if (opts.depth) {  // same scene and camera: depth aligns pixel for pixel with the colour guide
    const dist = camera.position.distanceTo(elevation ? P(hx, hy0, house.roofTop * 0.45) : P(cx, cy, house.roofTop * 0.42));
    // the range spans the house only (nearest corner to farthest), so walls, steps and setbacks read as depth
    DEPTH.uniforms.near.value = Math.max(0.5, dist - span * 0.55);
    DEPTH.uniforms.far.value = dist + span * 0.55;
    const bg = scene.background;
    scene.background = new THREE.Color('#000000');
    scene.overrideMaterial = DEPTH;
    gl.shadowMap.enabled = false;
    gl.toneMapping = THREE.NoToneMapping;
    gl.render(scene, camera);
    depth = gl.domElement.toDataURL('image/png');
    scene.overrideMaterial = null;
    // window mask, same camera: the design's own window glass white, everything else black (trees in front hide it,
    // as they do in the photo); the photo check matches each photo window to one of these
    const white = new THREE.MeshBasicMaterial({ color: '#ffffff' }), black = new THREE.MeshBasicMaterial({ color: '#000000' });
    const saved: [THREE.Mesh, THREE.Material | THREE.Material[]][] = [];
    scene.traverse((o) => { if ((o as THREE.Mesh).isMesh) { const m = o as THREE.Mesh; saved.push([m, m.material]); m.material = m.userData.kind === 'glass' ? white : black; } });
    gl.render(scene, camera);
    windows = gl.domElement.toDataURL('image/png');
    saved.forEach(([m, mat]) => { m.material = mat; });
    white.dispose(); black.dispose();
    scene.background = bg;
  }
  geos.forEach((g) => g.dispose());
  disp.forEach((d) => d.dispose());
  mats.dispose();
  gl.dispose();
  return { color: url, depth, windows };
}

/** Front-garden planting from the garden choice, in the setback in front of the house (feet): palms with crowns, round
 * shrubs, or a few plants on gravel. Simple shapes in the right places, so the photo model draws the same garden. */
function landscape(scene: THREE.Scene, kind: string | undefined, plot: [number, number, number, number], house: [number, number],
  P: (x: number, y: number, z: number) => THREE.Vector3, disp: { dispose: () => void }[]) {
  const [p0, q0, p1] = plot, [h0, h1] = house, yMid = q0 + 4;
  const add = (g: THREE.BufferGeometry, colour: string, x: number, y: number, z: number) => {
    const m = new THREE.MeshStandardMaterial({ color: colour, roughness: 0.9 });
    const mesh = new THREE.Mesh(g, m);
    mesh.position.copy(P(x, y, z));
    mesh.castShadow = true;
    scene.add(mesh); disp.push(g, m);
  };
  const shrub = (x: number, y: number, r = 1.4) => add(new THREE.SphereGeometry(r, 12, 8), '#4F7A3A', x, y, r * 0.6 - 0.5);
  if (kind === 'palms_lawn' || kind === 'tropical') {
    for (const x of [Math.max(p0 + 3, h0 - 2), Math.min(p1 - 3, h1 + 2)]) {  // a palm at each front corner
      const h = 26;
      add(new THREE.CylinderGeometry(0.45, 0.7, h, 10), '#8C7A62', x, yMid, h / 2 - 0.5);
      for (let i = 0; i < 9; i++) {  // fronds: flattened cones fanned out round the crown
        const g = new THREE.ConeGeometry(0.6, 8, 6);
        g.rotateZ(Math.PI / 2.6);
        g.rotateY((i / 9) * Math.PI * 2);
        g.translate(Math.cos((i / 9) * Math.PI * 2) * 3, 0, -Math.sin((i / 9) * Math.PI * 2) * 3);
        add(g, '#3F6B2E', x, yMid, h - 0.5);
      }
    }
    if (kind === 'tropical') for (let x = p0 + 4; x < p1 - 3; x += 4) shrub(x, q0 + 2.5, 1.6);
    else for (const x of [h0 + 2, h1 - 2]) shrub(x, q0 + 2.2, 1.2);
  } else if (kind === 'minimal') {
    for (const x of [h0 + 3, h1 - 3]) shrub(x, q0 + 2.5, 0.9);
  } else {
    for (let x = p0 + 3; x < p1 - 2; x += 7) shrub(x, q0 + 2.2, 1.3);
  }
}

/** The street view of a stored design (rooms, look, plot and placed doors and windows from its twin). */
export function snapTwin(twin: HouseTwin, type = 'image/png'): string {
  return shootTwin(twin, type).color;
}

/** Colour guide plus exact depth map of a stored design, from the same camera. */
export function shootTwin(twin: HouseTwin, type = 'image/png', depth = false): StreetShot {
  const md = (twin.metadata ?? {}) as Record<string, any>;  // eslint-disable-line @typescript-eslint/no-explicit-any
  const sbSide = Number(md.setback_side_m ?? 0) * FT, sbFront = Number(md.setback_front_m ?? 0) * FT;
  const rooms: SnapRoom[] = twin.floors.flatMap((f) => f.rooms.map((r) => ({ f: f.floor_no, name: r.name, t: r.type ?? '', x: r.x ?? 0, y: r.y ?? 0, w: r.length_ft, d: r.width_ft })));
  return streetView(rooms, md.look as Look | undefined, [-sbSide, -sbFront, -sbSide + twin.plot.plot_width_ft, -sbFront + twin.plot.plot_depth_ft], type,
    { openings: placedOpenings(twin.geometry), depth, floorHeights: Object.fromEntries(twin.floors.map((f) => [f.floor_no, f.floor_height_ft])) });
}
