// dev probe: node-side read of a plan PDF through the same code the browser uses. `npx tsx lib/planread/probe.mts <pdf>`
import * as pdfjs from 'pdfjs-dist/legacy/build/pdf.mjs';
import { readFileSync } from 'node:fs';
import { extractVectorGeometry, markPolylineArcs } from './vendor/oneclick';
import { findDoors } from './doors';

const data = new Uint8Array(readFileSync(process.argv[2]));
const doc = await pdfjs.getDocument({ data, disableWorker: true } as any).promise;
const page = await doc.getPage(1);
const vp = page.getViewport({ scale: 2 });
const ol = await page.getOperatorList();
const g = extractVectorGeometry(ol as any, vp.transform, pdfjs.OPS as any);
const arcs = markPolylineArcs(g.segs, g.meta);
const curves = g.meta.reduce((n, m) => n + (m & 1), 0);
const doors = findDoors(g.segs, g.meta, Number(process.argv[4] || 0));
console.log(`page ${vp.width.toFixed(0)}x${vp.height.toFixed(0)} px, ${g.segs.length / 4} segs, ${curves} curve chords (${arcs} polyline arcs), doors ${doors.length}`);
console.log(doors.slice(0, 8).map((d) => `${d.double ? 'double' : 'single'} ${d.width_ft?.toFixed(1)}ft leaf=${d.leaf} c=${d.confidence}`).join('\n'));
if (process.argv[3]) (await import("node:fs")).writeFileSync(process.argv[3], JSON.stringify(doors));
