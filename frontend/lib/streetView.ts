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

export interface StreetShot { color: string; depth?: string; scene?: THREE.Scene }

export function streetView(rooms: SnapRoom[], look: Look | undefined, plot?: [number, number, number, number], type = 'image/png',
  opts: { openings?: PlacedOpening[]; depth?: boolean } = {}): StreetShot {
  const floorNos = Array.from(new Set(rooms.map((r) => r.f))).sort((a, b) => a - b);
  const house = buildHouse(floorNos.map((f) => ({
    floor_no: f, floor_height_ft: 10,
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
  scene.background = new THREE.Color('#B9D3EA');
  scene.add(new THREE.HemisphereLight(0xdfeaf5, 0x8a7f6a, 1.0));
  const sun = new THREE.DirectionalLight(0xffd9a8, 2.6);  // low warm sun from the front-right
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

  const camera = new THREE.PerspectiveCamera(46.4, W / H, 0.5, 5000);  // 28 mm on full frame
  const front = plot ? plot[1] : minY;
  camera.position.copy(P(cx + span * 0.42, front - span * 0.62, 1.8 * FT));
  camera.lookAt(P(cx, cy, house.roofTop * 0.42));
  gl.render(scene, camera);
  const url = gl.domElement.toDataURL(type, 0.85);
  let depth: string | undefined;
  if (opts.depth) {  // same scene and camera: depth aligns pixel for pixel with the colour guide
    const dist = camera.position.distanceTo(P(cx, cy, house.roofTop * 0.42));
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
    scene.background = bg;
  }
  geos.forEach((g) => g.dispose());
  disp.forEach((d) => d.dispose());
  mats.dispose();
  gl.dispose();
  return { color: url, depth };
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
    { openings: placedOpenings(twin.geometry), depth });
}
