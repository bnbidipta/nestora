'use client';

// Read an existing floor plan: upload a PDF or a photo/scan, set the scale, then click inside each room (traced from
// the drawing's own walls) or draw it corner by corner; doors are found automatically on PDF drawings.
// Room tracing: OpenTakeoff's engine (lib/planread/vendor, Apache-2.0). Door finding: lib/planread/doors.ts.
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { Check, Loader2, MousePointerClick, PenLine, Ruler, Trash2, Upload, ZoomIn, ZoomOut } from 'lucide-react';
import type { MaskObj, VectorGeometry } from '@/lib/planread/vendor/oneclick';
import type { Door, Pt } from '@/lib/planread/doors';
import { ExistingPlan, saveExistingPlan } from '@/lib/api';

const KINDS: [string, string][] = [
  ['living', 'Living'], ['dining', 'Dining'], ['kitchen', 'Kitchen'], ['bedroom', 'Bedroom'], ['toilet', 'Bathroom'],
  ['puja', 'Puja'], ['study', 'Study'], ['store', 'Store'], ['balcony', 'Balcony'], ['passage', 'Passage'],
  ['stair', 'Stair'], ['utility', 'Utility / wash'], ['parking', 'Parking'], ['other', 'Other'],
];
const MAX_SIDE = 4000;  // rendered page, px
const SQM_PER_SQFT = 0.092903;

type Mode = 'scale' | 'click' | 'draw' | 'door';
interface RoomDraft { id: number; name: string; type: string; poly: Pt[] }

const area = (p: Pt[]) => Math.abs(p.reduce((a, q, i) => { const r = p[(i + 1) % p.length]; return a + q[0] * r[1] - r[0] * q[1]; }, 0)) / 2;
const centroid = (p: Pt[]): Pt => [p.reduce((a, q) => a + q[0], 0) / p.length, p.reduce((a, q) => a + q[1], 0) / p.length];

export default function PlanImport() {
  const houseId = useSearchParams().get('house');
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const geoRef = useRef<VectorGeometry | null>(null);
  const maskRef = useRef<{ key: string; mo: MaskObj; raster: boolean } | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [size, setSize] = useState<[number, number] | null>(null);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');
  const [zoom, setZoom] = useState(1);
  const [mode, setMode] = useState<Mode>('scale');
  const [scalePts, setScalePts] = useState<Pt[]>([]);
  const [scaleLen, setScaleLen] = useState({ ft: NaN, inch: 0, m: NaN, unit: 'ft' as 'ft' | 'm' });
  const [pxPerFt, setPxPerFt] = useState(0);
  const [rooms, setRooms] = useState<RoomDraft[]>([]);
  const [draft, setDraft] = useState<Pt[]>([]);
  const [doors, setDoors] = useState<Door[]>([]);
  const [saved, setSaved] = useState('');

  // ---- load: render the page and read its linework -------------------------------------------------------------
  useEffect(() => {
    if (!file) return;
    let cancel = false;
    (async () => {
      setBusy('Reading the drawing…'); setMsg(''); setRooms([]); setDoors([]); setPxPerFt(0); setScalePts([]); setMode('scale');
      geoRef.current = null; maskRef.current = null;
      const cv = canvasRef.current!;
      try {
        if (file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf')) {
          const pdfjs = await import('pdfjs-dist');
          pdfjs.GlobalWorkerOptions.workerSrc = '/pdf.worker.min.mjs';  // copied from pdfjs-dist 4.10.38 (bundling it breaks the minifier)
          const doc = await pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()) }).promise;
          const page = await doc.getPage(1);
          const v1 = page.getViewport({ scale: 1 });
          const vp = page.getViewport({ scale: Math.min(4, MAX_SIDE / Math.max(v1.width, v1.height)) });
          cv.width = Math.ceil(vp.width); cv.height = Math.ceil(vp.height);
          await page.render({ canvasContext: cv.getContext('2d')!, viewport: vp, background: '#ffffff' }).promise;
          const { extractVectorGeometry, markPolylineArcs } = await import('@/lib/planread/vendor/oneclick');
          const g = extractVectorGeometry((await page.getOperatorList()) as never, vp.transform, pdfjs.OPS as never);
          markPolylineArcs(g.segs, g.meta);
          geoRef.current = g.segs.length / 4 >= 500 ? g : null;  // too little linework (a scan inside a PDF): read the pixels
          if (doc.numPages > 1) setMsg(`This PDF has ${doc.numPages} pages; reading the first. Upload the floor plan page on its own to use another.`);
        } else {
          const img = await createImageBitmap(file);
          const k = Math.min(1, MAX_SIDE / Math.max(img.width, img.height));
          cv.width = Math.round(img.width * k); cv.height = Math.round(img.height * k);
          const ctx = cv.getContext('2d')!;
          ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, cv.width, cv.height);
          ctx.drawImage(img, 0, 0, cv.width, cv.height);
        }
        if (!cancel) { setSize([cv.width, cv.height]); setZoom(Math.min(1, 1100 / cv.width)); }
      } catch (e) {
        setMsg(`Couldn't read that file: ${e instanceof Error ? e.message : 'unknown error'}. Try a PDF or a JPG/PNG.`);
      } finally {
        setBusy('');
      }
    })();
    return () => { cancel = true; };
  }, [file]);

  // ---- doors: found once the scale is known ------------------------------------------------------------------------
  useEffect(() => {
    if (!pxPerFt || !geoRef.current) return;
    import('@/lib/planread/doors').then(({ findDoors }) => {
      const g = geoRef.current!;
      setDoors(findDoors(g.segs, g.meta, pxPerFt));
    });
  }, [pxPerFt]);

  async function mask(): Promise<{ mo: MaskObj; raster: boolean } | null> {
    const key = `${pxPerFt}`;
    if (maskRef.current?.key === key) return maskRef.current;
    const E = await import('@/lib/planread/vendor/oneclick');
    const cv = canvasRef.current!, g = geoRef.current;
    let m: { key: string; mo: MaskObj; raster: boolean };
    if (g) {
      m = { key, raster: false, mo: E.buildMask(g.segs, cv.width, cv.height, E.MASK_MAX_DIM, g.meta, pxPerFt, pxPerFt, null, null, { subpaths: g.subpaths ?? null }) };
    } else {
      const { buildRasterMask } = await import('@/lib/planread/vendor/rastermask');
      const ws = Math.min(1, E.MASK_MAX_DIM / Math.max(cv.width, cv.height));
      const mw = Math.max(2, Math.ceil(cv.width * ws)), mh = Math.max(2, Math.ceil(cv.height * ws));
      const tmp = document.createElement('canvas'); tmp.width = mw; tmp.height = mh;
      const ctx = tmp.getContext('2d', { willReadFrequently: true })!;
      ctx.drawImage(cv, 0, 0, mw, mh);
      m = { key, raster: true, mo: buildRasterMask(ctx.getImageData(0, 0, mw, mh).data, mw, mh, ws) };
    }
    maskRef.current = m;
    return m;
  }

  // ---- clicks ------------------------------------------------------------------------------------------------------
  const toImg = (e: React.MouseEvent): Pt => {
    const r = svgRef.current!.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width * size![0], (e.clientY - r.top) / r.height * size![1]];
  };
  const addRoom = (poly: Pt[]) => setRooms((rs) => [...rs, { id: Date.now(), name: `Room ${rs.length + 1}`, type: 'bedroom', poly }]);

  async function onClick(e: React.MouseEvent) {
    if (!size || busy) return;
    const p = toImg(e);
    if (mode === 'scale') {
      setScalePts((s) => (s.length >= 2 ? [p] : [...s, p]));
    } else if (mode === 'draw') {
      if (draft.length >= 3 && Math.hypot(p[0] - draft[0][0], p[1] - draft[0][1]) < 12 / zoom) { addRoom(draft); setDraft([]); }
      else setDraft((d) => [...d, p]);
    } else if (mode === 'door') {
      setDoors((ds) => [...ds, { hinge: p, closed: [p[0] + 3 * pxPerFt, p[1]], open: p, width_px: 3 * pxPerFt, width_ft: 3, double: false, leaf: false, confidence: 1 }]);
      setMode('click');
      setMsg('Door added as 3 ft wide, running right from where you clicked.');
    } else if (mode === 'click') {
      setBusy('Tracing the room…');
      try {
        const m = await mask();
        const E = await import('@/lib/planread/vendor/oneclick');
        const mppf = m!.mo.ws * pxPerFt;
        const f = E.floodRegionSealed(m!.mo, p[0], p[1], undefined, E.sealRadiiFor(mppf), E.doorWedgeCapPx(mppf), E.minPassRadiusFor(mppf));
        if (f.status !== 'ok') {
          setMsg(f.status === 'leak'
            ? "That room isn't closed on the drawing (the trace spilled out). Draw it corner by corner instead."
            : 'Landed on dense lines (tiles, hatching or text). Click a clearer spot, or draw the room corner by corner.');
        } else {
          let ring: Pt[];
          if (m!.raster) {
            const { RASTER_RDP_EPS } = await import('@/lib/planread/vendor/rastermask');
            ring = E.oneClickRing(f, { raster: true, rasterEps: RASTER_RDP_EPS }) as Pt[];
          } else {
            const G = await import('@/lib/planread/vendor/geometry.js');
            const grid = G.buildSnapGrid(geoRef.current!.points, 24);
            ring = E.oneClickRing(f, { nearest: (x: number, y: number, d: number) => G.nearestSnap(grid, x, y, d) }) as Pt[];
          }
          const sf = area(ring) / pxPerFt / pxPerFt;
          if (ring.length < 3 || sf < 4) setMsg('That came out smaller than a room (probably a tile or hatch cell). Draw it corner by corner instead.');
          else { addRoom(ring); setMsg(''); }
        }
      } finally {
        setBusy('');
      }
    }
  }

  function applyScale() {
    const [a, b] = scalePts;
    const ft = scaleLen.unit === 'm' ? scaleLen.m / 0.3048 : scaleLen.ft + (scaleLen.inch || 0) / 12;
    if (!a || !b || !(ft > 0)) return;
    setPxPerFt(Math.hypot(a[0] - b[0], a[1] - b[1]) / ft);
    maskRef.current = null;
    setMode('click');
  }

  const total = useMemo(() => rooms.reduce((a, r) => a + area(r.poly), 0) / (pxPerFt * pxPerFt || 1), [rooms, pxPerFt]);

  async function save() {
    const ft = (p: Pt): [number, number] => [+(p[0] / pxPerFt).toFixed(2), +(p[1] / pxPerFt).toFixed(2)];
    const plan: ExistingPlan = {
      source: file?.name.slice(0, 200) ?? '',
      rooms: rooms.map((r) => ({ name: r.name.slice(0, 60) || 'Room', type: r.type, poly_ft: r.poly.map(ft) })),
      doors: doors.map((d) => ({ hinge_ft: ft(d.hinge), closed_ft: ft(d.closed), width_ft: +(d.width_px / pxPerFt).toFixed(2), double: d.double })),
    };
    if (houseId) {
      setBusy('Saving…');
      try {
        const r = await saveExistingPlan(houseId, plan);
        setSaved(`Saved ${r.rooms} rooms and ${r.doors} doors (${Math.round(r.carpet_sqft)} sq ft) to your house.`);
      } catch (e) {
        setMsg(e instanceof Error ? e.message : 'Saving failed.');
      } finally {
        setBusy('');
      }
    } else {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(plan, null, 2)], { type: 'application/json' }));
      a.download = 'existing-plan.json';
      a.click();
      setSaved('Downloaded existing-plan.json.');
    }
  }

  const tool = (m: Mode, label: string, Icon: typeof Ruler, disabled = false) => (
    <button type="button" disabled={disabled} onClick={() => { setMode(m); setDraft([]); }}
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-sm disabled:opacity-40 ${mode === m ? 'border-ink bg-ink text-white' : 'border-line bg-card'}`}>
      <Icon className="h-4 w-4" />{label}
    </button>
  );
  const sw = 2 / zoom;  // stroke widths stay ~2 screen px

  return (
    <div className="mx-auto max-w-7xl space-y-4 px-4 py-6">
      <div>
        <h1 className="text-2xl font-semibold">Bring in your existing plan</h1>
        <p className="mt-1 text-sm text-muted">Upload your house or flat drawing (PDF works best; a clear photo or scan also works). Set the scale, then
          click inside each room. Nothing is uploaded until you save.</p>
      </div>

      <label className="inline-flex cursor-pointer items-center gap-2 rounded-2xl border border-dashed border-line bg-card px-4 py-3 text-sm">
        <Upload className="h-4 w-4" />{file ? file.name : 'Choose a PDF, JPG or PNG'}
        <input type="file" accept="application/pdf,image/png,image/jpeg,image/webp" className="sr-only"
          onChange={(e) => { const f = e.target.files?.[0]; if (f) setFile(f); }} />
      </label>

      {size && (
        <div className="flex flex-wrap items-center gap-2">
          {tool('scale', 'Set scale', Ruler)}
          {tool('click', 'Click a room', MousePointerClick, !pxPerFt)}
          {tool('draw', 'Draw a room', PenLine, !pxPerFt)}
          {tool('door', 'Add a door', PenLine, !pxPerFt)}
          <span className="ml-auto inline-flex gap-1">
            <button type="button" aria-label="Zoom out" className="rounded-full border border-line p-1.5" onClick={() => setZoom((z) => z / 1.25)}><ZoomOut className="h-4 w-4" /></button>
            <button type="button" aria-label="Zoom in" className="rounded-full border border-line p-1.5" onClick={() => setZoom((z) => z * 1.25)}><ZoomIn className="h-4 w-4" /></button>
          </span>
        </div>
      )}

      {size && mode === 'scale' && (
        <div className="rounded-2xl border border-line bg-card p-3 text-sm">
          <p>Click both ends of a length you know: a dimension line, or a wall whose length you know. {scalePts.length}/2 clicked.</p>
          {scalePts.length === 2 && (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <span>That length is</span>
              {scaleLen.unit === 'ft' ? (<>
                <input aria-label="Feet" type="number" min={0} className="w-20 rounded-xl border border-line px-2 py-1" value={Number.isFinite(scaleLen.ft) ? scaleLen.ft : ''}
                  onChange={(e) => setScaleLen((s) => ({ ...s, ft: e.target.value === '' ? NaN : +e.target.value }))} /> ft
                <input aria-label="Inches" type="number" min={0} max={11} className="w-16 rounded-xl border border-line px-2 py-1" value={scaleLen.inch}
                  onChange={(e) => setScaleLen((s) => ({ ...s, inch: +e.target.value || 0 }))} /> in
              </>) : (<>
                <input aria-label="Metres" type="number" min={0} step={0.01} className="w-24 rounded-xl border border-line px-2 py-1" value={Number.isFinite(scaleLen.m) ? scaleLen.m : ''}
                  onChange={(e) => setScaleLen((s) => ({ ...s, m: e.target.value === '' ? NaN : +e.target.value }))} /> m
              </>)}
              <button type="button" className="text-xs underline" onClick={() => setScaleLen((s) => ({ ...s, unit: s.unit === 'ft' ? 'm' : 'ft' }))}>
                use {scaleLen.unit === 'ft' ? 'metres' : 'feet'}</button>
              <button type="button" onClick={applyScale} className="rounded-full bg-ink px-3 py-1 text-white">Set scale</button>
            </div>
          )}
        </div>
      )}
      {(busy || msg) && <p role="status" className={`text-sm ${msg && !busy ? 'text-amber-800' : 'text-muted'}`}>{busy ? <><Loader2 className="mr-1 inline h-4 w-4 animate-spin" />{busy}</> : msg}</p>}

      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <div className="max-h-[75vh] overflow-auto rounded-2xl border border-line bg-white">
          <div className="relative" style={size ? { width: size[0] * zoom, height: size[1] * zoom } : { display: 'none' }}>
            <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" />
            {size && (
              <svg ref={svgRef} viewBox={`0 0 ${size[0]} ${size[1]}`} className={`absolute inset-0 h-full w-full ${mode === 'scale' || mode === 'draw' || mode === 'door' ? 'cursor-crosshair' : 'cursor-pointer'}`}
                onClick={onClick} role="img" aria-label="Your plan">
                {rooms.map((r) => (
                  <g key={r.id}>
                    <polygon points={r.poly.map((p) => p.join(',')).join(' ')} fill="rgba(37,99,235,0.18)" stroke="#2563eb" strokeWidth={sw} />
                    <text x={centroid(r.poly)[0]} y={centroid(r.poly)[1]} fontSize={14 / zoom} textAnchor="middle" fill="#1e3a8a">{r.name}</text>
                  </g>
                ))}
                {doors.map((d, i) => (
                  <line key={i} x1={d.hinge[0]} y1={d.hinge[1]} x2={d.closed[0]} y2={d.closed[1]} stroke="#dc2626" strokeWidth={4 * sw} strokeLinecap="round"
                    onClick={(e) => { e.stopPropagation(); setDoors((ds) => ds.filter((_, k) => k !== i)); }}>
                    <title>Door {(d.width_px / pxPerFt).toFixed(1)} ft{d.double ? ' (double)' : ''}: click to remove</title>
                  </line>
                ))}
                {draft.length > 0 && <polyline points={draft.map((p) => p.join(',')).join(' ')} fill="none" stroke="#16a34a" strokeWidth={sw} />}
                {draft.map((p, i) => <circle key={i} cx={p[0]} cy={p[1]} r={4 / zoom} fill="#16a34a" />)}
                {scalePts.length > 0 && <polyline points={scalePts.map((p) => p.join(',')).join(' ')} stroke="#f59e0b" strokeWidth={2 * sw} fill="none" />}
                {scalePts.map((p, i) => <circle key={i} cx={p[0]} cy={p[1]} r={5 / zoom} fill="#f59e0b" />)}
              </svg>
            )}
          </div>
        </div>

        {size && (
          <aside className="space-y-3">
            <p className="text-sm text-muted">{pxPerFt ? `${rooms.length} rooms, ${Math.round(total)} sq ft (${(total * SQM_PER_SQFT).toFixed(1)} m²). ${geoRef.current ? `${doors.length} doors found; click a red door to remove it.` : 'Doors are found automatically on PDF drawings only; add them with “Add a door”.'}` : 'Set the scale first.'}</p>
            {mode === 'draw' && <p className="text-xs text-muted">Click each corner; click the first corner again to close the room.</p>}
            <ul className="space-y-2">
              {rooms.map((r) => (
                <li key={r.id} className="rounded-2xl border border-line bg-card p-2 text-sm">
                  <div className="flex gap-2">
                    <input aria-label="Room name" value={r.name} maxLength={60} className="min-w-0 flex-1 rounded-xl border border-line px-2 py-1"
                      onChange={(e) => setRooms((rs) => rs.map((x) => (x.id === r.id ? { ...x, name: e.target.value } : x)))} />
                    <button type="button" aria-label={`Remove ${r.name}`} onClick={() => setRooms((rs) => rs.filter((x) => x.id !== r.id))}><Trash2 className="h-4 w-4" /></button>
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    <select aria-label="Room type" value={r.type} className="rounded-xl border border-line px-2 py-1"
                      onChange={(e) => setRooms((rs) => rs.map((x) => (x.id === r.id ? { ...x, type: e.target.value } : x)))}>
                      {KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select>
                    <span className="text-muted">{Math.round(area(r.poly) / pxPerFt / pxPerFt)} sq ft</span>
                  </div>
                </li>
              ))}
            </ul>
            <button type="button" disabled={!rooms.length || !!busy} onClick={save}
              className="inline-flex w-full items-center justify-center gap-2 rounded-full bg-ink px-4 py-2 text-white disabled:opacity-40">
              <Check className="h-4 w-4" />{houseId ? 'Save to my house' : 'Download plan'}
            </button>
            {saved && <p role="status" className="text-sm text-emerald-700">{saved}</p>}
          </aside>
        )}
      </div>
    </div>
  );
}
