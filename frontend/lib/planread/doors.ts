// Door finder: door swings read from a plan page's own vector linework.
// Written for Nestora (not derived from OpenTakeoff's AGPL door reader). Input is the vendored engine's
// extractVectorGeometry output after markPolylineArcs: `segs` is [x1,y1,x2,y2]* in image px, `meta` flags each
// segment, SEG_CURVE marking chords of a drawn arc (a bezier, or a CAD polyline the engine recognised as an arc).
//
// A door swing on a plan is a quarter arc (the path of the leaf's tip) centred on the hinge, usually with the leaf
// drawn as a straight line from the hinge to one end of the arc. So: chain the curve chords into arcs, fit a circle,
// keep arcs that sweep roughly 90 degrees at a door-like radius, and look for the leaf. Two equal arcs whose free ends
// meet are a double door.
// ponytail: vector sheets only; scanned sheets get no automatic doors (the user adds them), add a detector when needed.

import { SEG_CURVE } from './vendor/oneclick';

export type Pt = [number, number];
export interface Door {
  hinge: Pt;          // swing centre (image px)
  closed: Pt;         // where the leaf's tip meets the wall when shut; hinge -> closed is the opening
  open: Pt;           // where the leaf's tip is when fully open (the end the leaf line is drawn to)
  width_px: number;   // opening width (2 x radius for a double door)
  width_ft?: number;
  double: boolean;
  leaf: boolean;      // a leaf line was found (stronger evidence)
  confidence: number; // 0..1
}

const MIN_SWEEP = 60, MAX_SWEEP = 120;  // degrees; doors are drawn at 90, sometimes short or slightly over
const DOOR_FT: [number, number] = [1.8, 4.5];  // single-leaf radius range when the scale is known
const DOOR_FT_GUESS = 3;  // with no scale, the commonest radius is read as a 3 ft door

interface Arc { c: Pt; r: number; a: Pt; b: Pt; sweep: number; fit: number }

const dist = (p: Pt, q: Pt) => Math.hypot(p[0] - q[0], p[1] - q[1]);

/** Circle through three points, or null when they are (nearly) collinear. */
export function circle3(p: Pt, q: Pt, s: Pt): { c: Pt; r: number } | null {
  const d = 2 * (p[0] * (q[1] - s[1]) + q[0] * (s[1] - p[1]) + s[0] * (p[1] - q[1]));
  if (Math.abs(d) < 1e-9) return null;
  const p2 = p[0] ** 2 + p[1] ** 2, q2 = q[0] ** 2 + q[1] ** 2, s2 = s[0] ** 2 + s[1] ** 2;
  const c: Pt = [(p2 * (q[1] - s[1]) + q2 * (s[1] - p[1]) + s2 * (p[1] - q[1])) / d,
    (p2 * (s[0] - q[0]) + q2 * (p[0] - s[0]) + s2 * (q[0] - p[0])) / d];
  return { c, r: dist(c, p) };
}

/** Chains of touching curve chords, as point lists. */
function chains(segs: number[], meta: Uint8Array, tol: number): Pt[][] {
  const out: Pt[][] = [];
  let cur: Pt[] = [];
  for (let i = 0; i < meta.length; i++) {
    if (!(meta[i] & SEG_CURVE)) { if (cur.length) out.push(cur); cur = []; continue; }
    const a: Pt = [segs[4 * i], segs[4 * i + 1]], b: Pt = [segs[4 * i + 2], segs[4 * i + 3]];
    if (cur.length && dist(cur[cur.length - 1], a) <= tol) cur.push(b);
    else { if (cur.length) out.push(cur); cur = [a, b]; }
  }
  if (cur.length) out.push(cur);
  return out;
}

/** A chain as a circular arc, if it is one. */
export function fitArc(pts: Pt[]): Arc | null {
  if (pts.length < 3) return null;
  const a = pts[0], b = pts[pts.length - 1], m = pts[pts.length >> 1];
  const k = circle3(a, m, b);
  if (!k || !isFinite(k.r)) return null;
  const fit = Math.max(...pts.map((p) => Math.abs(dist(k.c, p) - k.r))) / k.r;
  if (fit > 0.06) return null;  // not a circle (a wobbly curve, a cloud scallop)
  // sweep = turned angle along the chain (handles arcs over 180 too)
  let sweep = 0;
  for (let i = 1; i < pts.length; i++) {
    const t0 = Math.atan2(pts[i - 1][1] - k.c[1], pts[i - 1][0] - k.c[0]), t1 = Math.atan2(pts[i][1] - k.c[1], pts[i][0] - k.c[0]);
    let d = t1 - t0;
    while (d > Math.PI) d -= 2 * Math.PI;
    while (d < -Math.PI) d += 2 * Math.PI;
    sweep += d;
  }
  return { c: k.c, r: k.r, a, b, sweep: Math.abs(sweep) * 180 / Math.PI, fit };
}

/** Straight (non-curve) segments with one end at p and the other at q, within tol. */
function hasLine(segs: number[], meta: Uint8Array, p: Pt, q: Pt, tol: number): boolean {
  for (let i = 0; i < meta.length; i++) {
    if (meta[i] & SEG_CURVE) continue;
    const s: Pt = [segs[4 * i], segs[4 * i + 1]], e: Pt = [segs[4 * i + 2], segs[4 * i + 3]];
    if ((dist(s, p) <= tol && dist(e, q) <= tol) || (dist(e, p) <= tol && dist(s, q) <= tol)) return true;
  }
  return false;
}

function segDist(p: Pt, s: number[], i: number): number {
  const ax = s[4 * i], ay = s[4 * i + 1], bx = s[4 * i + 2], by = s[4 * i + 3];
  const dx = bx - ax, dy = by - ay, L = dx * dx + dy * dy;
  const t = L ? Math.max(0, Math.min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L)) : 0;
  return Math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy);
}

/** Is p on drawn straight linework (a wall), other than lines ending at `except`? */
function onWall(segs: number[], meta: Uint8Array, p: Pt, tol: number): boolean {
  for (let i = 0; i < meta.length; i++) if (!(meta[i] & SEG_CURVE) && segDist(p, segs, i) <= tol) return true;
  return false;
}

/**
 * Doors on a page. pxPerFt (image px per foot) when the sheet is calibrated; without it the radius filter is relative
 * (radii near the commonest door-like radius) and widths are reported as a 3 ft guess scaled from that radius.
 */
export function findDoors(segs: number[], meta: Uint8Array, pxPerFt = 0): Door[] {
  const tol = pxPerFt ? Math.max(1.5, pxPerFt * 0.15) : 2.5;
  // a swing hangs off a wall: its hinge and at least one end sit on drawn straight linework (this drops tap
  // handles, sink bowls and other quarter arcs drawn in free space)
  const wtol = pxPerFt ? Math.max(2, pxPerFt * 0.35) : 6;
  const arcs = chains(segs, meta, tol).map(fitArc).filter((x): x is Arc => !!x && x.sweep >= MIN_SWEEP && x.sweep <= MAX_SWEEP
    && onWall(segs, meta, x.c, Math.max(wtol, x.r * 0.08)) && (onWall(segs, meta, x.a, Math.max(wtol, x.r * 0.08)) || onWall(segs, meta, x.b, Math.max(wtol, x.r * 0.08))));
  // with a scale, door-sized radii; without one, any radius for now (narrowed below)
  const [lo, hi] = pxPerFt ? [DOOR_FT[0] * pxPerFt, DOOR_FT[1] * pxPerFt] : [0, Infinity];
  let singles: Door[] = [];
  for (const arc of arcs) {
    if (arc.r < lo || arc.r > hi) continue;
    const ltol = Math.max(tol, arc.r * 0.08);
    // the leaf is drawn hinge -> one arc end (the open position); the other end is where the door closes
    let leaf = false, open = arc.a, closed = arc.b;
    if (hasLine(segs, meta, arc.c, arc.a, ltol)) leaf = true;
    else if (hasLine(segs, meta, arc.c, arc.b, ltol)) { leaf = true; open = arc.b; closed = arc.a; }
    else if (onWall(segs, meta, arc.a, ltol) && !onWall(segs, meta, arc.b, ltol)) { open = arc.b; closed = arc.a; }  // no leaf: it closes onto the wall
    const sweepOff = Math.abs(arc.sweep - 90) / 30;  // 0 at a true quarter arc
    singles.push({
      hinge: arc.c, closed, open, width_px: arc.r, double: false, leaf,
      confidence: +Math.max(0.3, Math.min(1, (leaf ? 0.95 : 0.65) - 0.2 * sweepOff - 2 * arc.fit)).toFixed(2),
    });
  }
  let ref = pxPerFt;
  if (!pxPerFt) {
    // no scale: small quarter arcs (taps, fittings) look like swings, so only swings with a drawn leaf count, and the
    // commonest leaf radius (to 5%) is read as a 3 ft door
    singles = singles.filter((d) => d.leaf);
    if (!singles.length) return [];
    const bins = new Map<number, number>();
    for (const d of singles) { const k = Math.round(Math.log(d.width_px) / Math.log(1.05)); bins.set(k, (bins.get(k) || 0) + 1); }
    const mode = Math.pow(1.05, [...bins.entries()].sort((x, y) => y[1] - x[1])[0][0]);
    ref = mode / DOOR_FT_GUESS;
    singles = singles.filter((d) => d.width_px >= DOOR_FT[0] * ref && d.width_px <= DOOR_FT[1] * ref);
  }
  for (const d of singles) d.width_ft = d.width_px / ref;
  // a double door: two equal swings whose closing points meet between the hinges
  const used = new Set<number>(), out: Door[] = [];
  for (let i = 0; i < singles.length; i++) {
    if (used.has(i)) continue;
    const d = singles[i];
    const j = singles.findIndex((e, k) => k > i && !used.has(k) && Math.abs(e.width_px - d.width_px) <= 0.1 * d.width_px
      && dist(e.closed, d.closed) <= Math.max(tol, 0.1 * d.width_px) && Math.abs(dist(e.hinge, d.hinge) - 2 * d.width_px) <= 0.15 * d.width_px);
    if (j >= 0) {
      const e = singles[j];
      used.add(j);
      out.push({ ...d, closed: e.hinge, width_px: dist(d.hinge, e.hinge), width_ft: dist(d.hinge, e.hinge) / ref, double: true,
        leaf: d.leaf || e.leaf, confidence: Math.max(d.confidence, e.confidence) });
    } else out.push(d);
  }
  // the same swing drawn twice (overlapping linework) counts once
  return out.filter((d, i) => !out.some((e, k) => k < i && dist(e.hinge, d.hinge) < tol && dist(e.closed, d.closed) < tol));
}

// ---- self-check: `npx tsx lib/planread/doors.ts` ---------------------------------------------------------------
function arcSegs(c: Pt, r: number, t0: number, t1: number, n = 8): number[] {
  const s: number[] = [];
  for (let i = 0; i < n; i++) {
    const a = t0 + (t1 - t0) * i / n, b = t0 + (t1 - t0) * (i + 1) / n;
    s.push(c[0] + r * Math.cos(a), c[1] + r * Math.sin(a), c[0] + r * Math.cos(b), c[1] + r * Math.sin(b));
  }
  return s;
}
export function demo(): void {
  const pxPerFt = 10;
  const segs: number[] = [], meta: number[] = [];
  const add = (s: number[], curve: boolean) => { segs.push(...s); for (let i = 0; i < s.length / 4; i++) meta.push(curve ? SEG_CURVE : 0); };
  add([0, 0, 130, 0], false);                                 // a wall
  add(arcSegs([10, 0], 30, 0, Math.PI / 2), true);            // 3 ft swing hinged at (10,0), closes at (40,0)
  add([10, 0, 10, 30], false);                                // its leaf, drawn open
  add(arcSegs([60, 0], 25, 0, Math.PI / 2), true);            // 2.5 ft pair: left leaf hinged at 60 closes at 85
  add(arcSegs([110, 0], 25, Math.PI, Math.PI / 2), true);     //   right leaf hinged at 110 closes at 85
  add(arcSegs([200, 200], 300, 0, Math.PI / 2), true);        // a 30 ft arc: not a door
  add(arcSegs([300, 0], 30, 0, Math.PI / 6), true);           // a 30 degree arc: not a door
  const doors = findDoors(segs, Uint8Array.from(meta), pxPerFt);
  const ok = (c: unknown, m: string) => { if (!c) throw new Error(`doors self-check: ${m} ${JSON.stringify(doors)}`); };
  ok(doors.length === 2, `expected 2 doors, got ${doors.length}`);
  const single = doors.find((d) => !d.double)!, pair = doors.find((d) => d.double)!;
  ok(single && Math.abs(single.width_ft! - 3) < 0.05 && single.leaf && dist(single.closed, [40, 0]) < 0.5, 'single door');
  ok(pair && Math.abs(pair.width_ft! - 5) < 0.1, 'double door width');
  const noScale = findDoors(segs, Uint8Array.from(meta));
  ok(noScale.length === 1 && Math.abs(noScale[0].width_ft! - 3) < 0.05, 'no scale: only the swing with a drawn leaf, read as 3 ft');
  console.log('doors self-check ok');
}
if (typeof process !== 'undefined' && process.argv?.[1]?.replace(/\\/g, '/').endsWith('planread/doors.ts')) demo();
