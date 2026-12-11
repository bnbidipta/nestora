/**
 * The exact house as a GLB (binary glTF), in metres, Y up, origin at the front-left corner of the buildable area:
 * the same walls, openings, slabs, stair and roof as the 3D view, for an architect's or renderer's own tools.
 */
import * as THREE from 'three';
import { GLTFExporter } from 'three/examples/jsm/exporters/GLTFExporter.js';
import { Look, buildHouse, placedOpenings } from './house3d';
import { addHouse, materials } from './houseScene';
import type { HouseTwin } from './twin';

const FT = 0.3048;

export async function houseGlb(twin: HouseTwin): Promise<Blob> {
  const md = (twin.metadata ?? {}) as Record<string, any>;  // eslint-disable-line @typescript-eslint/no-explicit-any
  const house = buildHouse(twin.floors.map((f) => ({ floor_no: f.floor_no, floor_height_ft: f.floor_height_ft, rooms: f.rooms as any })),  // eslint-disable-line @typescript-eslint/no-explicit-any
    () => undefined, { look: md.look as Look | undefined, openings: placedOpenings(twin.geometry) });
  const scene = new THREE.Scene();
  const P = (x: number, y: number, z: number) => new THREE.Vector3(x * FT, z * FT, -y * FT);  // plan feet -> metres, Y up
  const mats = materials(md.look as Look | undefined, undefined);
  // addHouse sizes boxes in feet (roof vertices go through P, already metres): scale each box about its centre
  const geos = addHouse(scene, house, P, mats.byKind, { shadows: false });
  scene.traverse((o) => { if ((o as THREE.Mesh).isMesh && (o as THREE.Mesh).geometry.type === 'BoxGeometry') o.scale.setScalar(FT); });
  try {
    const buf = await new GLTFExporter().parseAsync(scene, { binary: true }) as ArrayBuffer;
    return new Blob([buf], { type: 'model/gltf-binary' });
  } finally {
    geos.forEach((g) => g.dispose());
    mats.dispose();
  }
}

export async function downloadGlb(twin: HouseTwin): Promise<void> {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await houseGlb(twin));
  a.download = `${twin.house_id}.glb`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}
