'use client';

import { useEffect, useRef, useState } from 'react';
import dynamic from 'next/dynamic';
import { Box, ChevronRight, Home, Copy, Download, FlipHorizontal, Info, Layers, Lightbulb, Minus, Palette, Plus, Printer, Ruler, Share2, ShieldCheck, Sofa, Sun, Volume2, Zap } from 'lucide-react';
import { LayerMode, Legend, Overlay, RoomDetail, SunPath, roomFill } from '@/components/ModeLayers';
import { HouseTwin, getJudge, builtUpSqft } from '@/lib/twin';
import { canEditLocally, downloadFile, dxfUrl, editHouse, getHouse } from '@/lib/api';
import { supabase } from '@/lib/supabase';
import { track } from '@/lib/analytics';
import { area, len, lenShort, loadRegional, plotArea, useLengthUnit } from '@/lib/units';
import { FILL, fitLabel, roomName } from '@/lib/rooms';
import { MepLayer, MepLegend, MepOverlay } from '@/components/MepLayer';
import StructurePanel from '@/components/StructurePanel';
import Elevation from '@/components/Elevation';
import WhatIf from '@/components/WhatIf';
import PhotoRender from '@/components/PhotoRender';
import FlyInVideo from '@/components/FlyInVideo';
import type { Look } from '@/lib/house3d';
import ExteriorPanel from '@/components/ExteriorPanel';
import Versions from '@/components/Versions';
const House3D = dynamic(() => import('@/components/House3D'), { ssr: false, loading: () => <p className="py-20 text-center text-sm text-muted">Loading 3D…</p> });

type ViewMode = 'plan' | 'structure' | LayerMode;
const LAYERS: string[] = ['paint', 'decor', 'mep', 'climate', 'sound'];
type Decision = { field: string; value: string | number; source: string; reason: string; rule?: string };
type TraditionPack = { mode: string; score: number; verified: boolean; findings: { rule: string; status: string; why: string }[] };

const NORTH_ROT: Record<string, number> = { South: 0, East: 90, North: 180, West: 270 };
const label = (s: string) => s.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
const FIELD: Record<string, string> = {
  fsi: 'Built-up area', two_wheelers: 'Two-wheelers', dropped_rooms: 'Left out to fit', future_floor: 'Future floor', setbacks: 'Setbacks (front/side/rear)',
};
const PARKING: Record<string, string> = { none: 'None', two_wheeler: 'Two-wheeler', car: 'Car', 'car (stilt)': 'Car, under the house (stilt)' };
function decisionValue(d: Decision, u: 'ft' | 'm', builtUp: number, plot: number): string {
  if (d.field === 'fsi') return `${area(builtUp, u)} (FSI ${(builtUp / plot).toFixed(2)})`;
  if (d.field === 'parking') return PARKING[String(d.value)] ?? String(d.value).replace(/_/g, ' ');
  return String(d.value);
}
const SITE_FILL = { garden: '#DDEBCF', open: '#ECEAE3', parking: '#D6D3CC' };

export default function Viewer({ twin: initial }: { twin: HouseTwin }) {
  const [twin, setTwin] = useState(initial);
  const [mode, setMode] = useState<ViewMode>('plan');
  const [floorNo, setFloorNo] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [canEdit, setCanEdit] = useState(false);
  const [view, setView] = useState<'plan' | 'elev' | '3d'>('plan');
  const [intro, setIntro] = useState(false);
  useEffect(() => {  // just chosen: start in 3D with the guided tour
    if (new URLSearchParams(window.location.search).get('intro') === '1') { setView('3d'); setIntro(true); }
  }, []);
  const view3d = view === '3d';
  const u = useLengthUnit();
  const [mepLayers, setMepLayers] = useState<Set<MepLayer>>(new Set<MepLayer>(['drain']));
  const toggleMep = (l: MepLayer) => setMepLayers((s) => { const x = new Set(s); x.has(l) ? x.delete(l) : x.add(l); return x; });

  useEffect(() => {
    // Editable by the creating browser (edit token) or a signed-in owner; the API enforces it either way.
    supabase.auth.getSession().then(({ data }) => setCanEdit(canEditLocally(twin.house_id) || !!data.session));
  }, [twin.house_id]);

  const md = twin.metadata ?? {};
  const W = Number(md.envelope_width_ft ?? twin.plot.plot_width_ft);
  const D = Number(md.envelope_depth_ft ?? twin.plot.plot_depth_ft);
  const sbSide = Number(md.setback_side_m ?? 0) * 3.28084;
  const sbFront = Number(md.setback_front_m ?? 0) * 3.28084;
  const PW = twin.plot.plot_width_ft;
  const PD = twin.plot.plot_depth_ft;
  const judge = getJudge(twin);
  const builtUp = Number(md.fsi_built_up_sqft ?? builtUpSqft(twin));
  const floor = twin.floors.find((f) => f.floor_no === floorNo) ?? (floorNo >= twin.floors.length ? undefined : twin.floors[0]);
  const room = floor?.rooms.find((r) => r.name === selected) ?? null;
  const decisions = (md.decisions ?? []) as Decision[];
  const trads = (md.traditions ?? {}) as Record<string, TraditionPack>;
  // Plan coordinates: plot origin top-left on screen, road at the bottom.
  const brief = (md.brief ?? {}) as { two_wheelers?: number; terrace_garden?: boolean; parking?: string; cars?: number; parking_place?: string };
  const twoWheelers = Number(brief.two_wheelers ?? 0);
  const CAR_W = 8.86, CAR_L = 16.4;  // ft, one bay (requirements.CAR_W/CAR_L)
  const driveCars = brief.parking === 'car' && brief.parking_place === 'open_drive' && sbFront >= CAR_L + 3.3 ? Number(brief.cars ?? 0) : 0;
  const roofNo = brief.terrace_garden ? twin.floors.length : -1;
  const siteFloor = twin.floors[0]?.floor_no ?? 0;
  // Open ground around the house (setbacks), named: parking and front garden at the road, garden behind, open space at the sides.
  const front = { y: PD - sbFront, h: sbFront }, rearH = PD - sbFront - D;
  const parkW = twoWheelers || driveCars ? Math.min(W, 0.6 + twoWheelers * 3.6 + driveCars * CAR_W) : 0;
  const site = ([
    parkW > 0 && sbFront > 1 ? { id: 'park', kind: 'parking', name: driveCars ? 'Open drive' : 'Two-wheeler parking', x: sbSide, y: front.y, w: parkW, h: front.h } : null,
    sbFront > 1 && W - parkW > 1 ? { id: 'fg', kind: 'garden', name: 'Front garden', x: sbSide + parkW, y: front.y, w: W - parkW, h: front.h } : null,
    rearH > 1 ? { id: 'rg', kind: 'garden', name: 'Back garden', x: 0, y: 0, w: PW, h: rearH } : null,
    sbSide > 0.5 ? { id: 'sl', kind: 'open', name: 'Open space', x: 0, y: rearH, w: sbSide, h: PD - rearH } : null,
    PW - sbSide - W > 0.5 ? { id: 'sr', kind: 'open', name: 'Open space', x: sbSide + W, y: rearH, w: PW - sbSide - W, h: PD - rearH } : null,
  ].filter(Boolean) as { id: string; kind: keyof typeof SITE_FILL; name: string; x: number; y: number; w: number; h: number }[]);
  // terrace garden on the half of the roof away from the stair/lift core
  const core = (twin.floors[0]?.rooms ?? []).filter((r) => r.type === 'stair' || r.type === 'lift');
  const coreRear = core.length > 0 && core.reduce((t, r) => t + r.y + r.width_ft / 2, 0) / core.length > D / 2;
  const roofGardenY = coreRear ? PD - sbFront - D / 2 + 0.5 : PD - sbFront - D + 1;
  const tags = (floor?.rooms ?? []).filter((r) => fitLabel(roomName(r.name, r.type ?? undefined), r.length_ft, r.width_ft, 1.3, 0.7) === null).map((r) => r.name);
  const px = (x: number) => sbSide + x;
  const py = (y: number, d: number) => PD - sbFront - y - d;

  const edit = async (action: 'grow' | 'shrink' | 'mirror') => {
    setBusy(true);
    setMsg(null);
    try {
      await editHouse(twin.house_id, action, action === 'mirror' ? undefined : selected ?? undefined);
      setTwin(await getHouse(twin.house_id));
      track('design_edited', { action });
      setMsg('Updated and re-checked.');
    } catch (e) {
      setMsg(e instanceof Error ? e.message : 'Could not apply that change.');
    } finally {
      setBusy(false);
    }
  };

  const share = async () => {
    const url = window.location.href.split('?')[0];
    try {
      await navigator.clipboard.writeText(url);
      setMsg('Link copied.');
    } catch {
      setMsg(url);
    }
    track('design_shared', { via: 'copy' });
  };

  return (
    <div className="flex flex-col gap-6 print:block">
      <div className="flex-1 rounded-2xl border border-line bg-card p-4 sm:p-6 print:border-0 print:bg-card print:p-0">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line/80 pb-4 print:hidden">
          <div role="radiogroup" aria-label="Plan, elevation or 3D" className="flex rounded-lg border border-line p-0.5">
            {([['plan', '2D plan', Ruler], ['elev', 'Elevation', Home], ['3d', '3D', Box]] as const).map(([v, text, Icon]) => (
              <button key={v} type="button" role="radio" aria-checked={view === v} onClick={() => setView(v)}
                className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 tabular-nums text-xs ${view === v ? 'bg-terra text-white' : 'text-ink/80 hover:text-white'}`}>
                <Icon className="h-3.5 w-3.5" aria-hidden />{text}
              </button>
            ))}
          </div>
          {view === 'plan' && <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="View">
            {([['plan', 'Plan', Ruler], ['structure', 'Structure', Layers], ['mep', 'Services', Zap], ['decor', 'Decor', Sofa], ['climate', 'Climate', Sun], ['sound', 'Sound', Volume2]] as const).map(([id, text, Icon]) => (
              <button key={id} type="button" role="tab" aria-selected={mode === id} onClick={() => setMode(id)}
                className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 tabular-nums text-xs ${mode === id ? 'bg-terra text-white' : 'border border-line text-ink/80 hover:text-white'}`}>
                <Icon className="h-3.5 w-3.5" aria-hidden />{text}
              </button>
            ))}
          </div>}
          {view === 'plan' && (
            <div className="flex gap-1.5" role="tablist" aria-label="Floor">
              {twin.floors.map((f) => (
                <button key={f.floor_no} type="button" role="tab" aria-selected={f.floor_no === floorNo} onClick={() => { setFloorNo(f.floor_no); setSelected(null); }}
                  className={`rounded-2xl px-3 py-1.5 tabular-nums text-xs ${f.floor_no === floorNo ? 'bg-card text-ink' : 'border border-line text-ink/80'}`}>
                  {f.floor_no === 0 ? 'Ground' : `Floor ${f.floor_no}`}
                </button>
              ))}
              {roofNo > 0 && (
                <button type="button" role="tab" aria-selected={floorNo === roofNo} onClick={() => { setFloorNo(roofNo); setSelected(null); }}
                  className={`rounded-2xl px-3 py-1.5 tabular-nums text-xs ${floorNo === roofNo ? 'bg-card text-ink' : 'border border-line text-ink/80'}`}>Roof</button>
              )}
            </div>
          )}
          <span className={`flex items-center gap-1 tabular-nums text-xs ${judge?.pass ? 'text-green' : 'text-red-700'}`}>
            <ShieldCheck className="h-3.5 w-3.5" aria-hidden />
            {judge ? (judge.pass ? 'Automated checks passed' : `${judge.failures.length} check(s) failed`) : 'Not checked yet'}
          </span>
        </div>

        <div className="relative mt-4 overflow-hidden rounded-xl bg-paper print:mt-0">
          {view3d ? (
            <div className="bg-card pt-1"><House3D twin={twin} intro={intro} /></div>
          ) : view === 'elev' ? (
            <Elevation twin={twin} />
          ) : (
            <svg viewBox={`-3 -3 ${PW + 10} ${PD + 8}`} className="max-h-[560px] w-full" role="img" aria-label={`Floor ${floorNo} plan`}>
              <rect x={0} y={0} width={PW} height={PD} fill="#EFEDE6" stroke="#475569" strokeWidth={0.25} strokeDasharray="1 0.6" />
              <rect x={sbSide} y={PD - sbFront - D} width={W} height={D} fill="none" stroke="#D97706" strokeWidth={0.2} strokeDasharray="0.6 0.4" />
              {floorNo === siteFloor && site.map((z) => (
                <g key={z.id}>
                  <rect x={z.x} y={z.y} width={z.w} height={z.h} fill={SITE_FILL[z.kind]} stroke="#94A3B8" strokeWidth={0.1} />
                  {fitLabel(z.name, z.w, z.h, 1.1, 0.6) !== null && (
                    <text x={z.x + z.w / 2} y={z.y + z.h / 2} textAnchor="middle" dominantBaseline="middle" fontSize={fitLabel(z.name, z.w, z.h, 1.1, 0.6)!} fill="#3F4F3A">{z.name}</text>
                  )}
                  {z.kind === 'parking' && Array.from({ length: driveCars }, (_, k) => (
                    <rect key={`c${k}`} x={z.x + 0.6 + twoWheelers * 3.6 + k * CAR_W} y={z.y + z.h - CAR_L - 0.4} width={CAR_W - 0.3} height={CAR_L} fill="none" stroke="#475569" strokeWidth={0.14} />
                  ))}
                  {z.kind === 'parking' && Array.from({ length: twoWheelers }, (_, k) => (
                    <rect key={k} x={z.x + 0.6 + k * 3.6} y={z.y + 0.4} width={3.0} height={Math.max(0.5, z.h - 0.8)} fill="none" stroke="#64748B" strokeWidth={0.12} strokeDasharray="0.4 0.3" />
                  ))}
                </g>
              ))}
              {floor?.rooms.map((r) => {
                const name = roomName(r.name, r.type ?? undefined);
                const fs = fitLabel(name, r.length_ft, r.width_ft, 1.3, 0.7);
                const sub = fs !== null && r.width_ft > 4.2 ? Math.min(fs * 0.78, 1) : null;
                const tag = fs === null ? tags.indexOf(r.name) + 1 : 0;
                const cx = px(r.x) + r.length_ft / 2, cy = py(r.y, r.width_ft) + r.width_ft / 2;
                return (
                <g key={r.name} onClick={() => setSelected(r.name)} tabIndex={0} role="button" aria-label={`${name}, ${len(r.length_ft, u)} by ${len(r.width_ft, u)}`}
                  onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && setSelected(r.name)} className="cursor-pointer focus:outline-none">
                  <rect x={px(r.x)} y={py(r.y, r.width_ft)} width={r.length_ft} height={r.width_ft} fill={(LAYERS.includes(mode) ? roomFill(mode as LayerMode, twin, r) : null) ?? FILL[r.type ?? ''] ?? '#EEE'}
                    stroke={selected === r.name ? '#1D4ED8' : '#1F2937'} strokeWidth={selected === r.name ? 0.5 : 0.25} />
                  <title>{name}</title>
                  {fs !== null && (
                    <text x={cx} y={sub ? cy - sub * 0.45 : cy} textAnchor="middle" dominantBaseline="middle" fontSize={fs} fontWeight={600} fill="#111827">{name}</text>
                  )}
                  {sub !== null && (
                    <text x={cx} y={cy + fs! * 0.75} textAnchor="middle" dominantBaseline="middle" fontSize={sub} fill="#374151">{lenShort(r.length_ft, u)}×{lenShort(r.width_ft, u)}</text>
                  )}
                  {tag > 0 && (
                    <>
                      <circle cx={cx} cy={cy} r={Math.min(0.8, r.length_ft / 2.2, r.width_ft / 2.2)} fill="#111827" />
                      <text x={cx} y={cy} textAnchor="middle" dominantBaseline="central" fontSize={Math.min(0.9, r.length_ft / 2.4, r.width_ft / 2.4)} fill="#fff">{tag}</text>
                    </>
                  )}
                </g>
                );
              })}
              {floorNo === roofNo && (
                <g>
                  <rect x={sbSide} y={PD - sbFront - D} width={W} height={D} fill={FILL.terrace} stroke="#1F2937" strokeWidth={0.25} />
                  <rect x={sbSide + 1} y={roofGardenY} width={W - 2} height={D / 2 - 1.5} fill={FILL.garden} />
                  <text x={sbSide + W / 2} y={roofGardenY + (D / 2 - 1.5) / 2} textAnchor="middle" dominantBaseline="middle" fontSize={1.3} fontWeight={600} fill="#3F4F3A">Terrace garden</text>
                  <text x={sbSide + W * 0.62} y={coreRear ? PD - sbFront - D * 0.75 : PD - sbFront - D * 0.25} textAnchor="middle" dominantBaseline="middle" fontSize={1.1} fill="#57534E">Open terrace</text>
                  {(twin.floors[0]?.rooms ?? []).filter((r) => r.type === 'stair' || r.type === 'lift').map((r) => (
                    <g key={r.name}>
                      <rect x={px(r.x)} y={py(r.y, r.width_ft)} width={r.length_ft} height={r.width_ft} fill={FILL[r.type ?? '']} stroke="#1F2937" strokeWidth={0.25} />
                      <text x={px(r.x) + r.length_ft / 2} y={py(r.y, r.width_ft) + r.width_ft / 2} textAnchor="middle" dominantBaseline="middle" fontSize={0.9} fill="#111827">{r.type === 'lift' ? 'Lift' : 'Stair head'}</text>
                    </g>
                  ))}
                </g>
              )}
              {mode === 'mep' ? <MepOverlay twin={twin} floor={floorNo} layers={mepLayers} toScreen={(x, y) => [px(x), PD - sbFront - y]} />
                : LAYERS.includes(mode) && <Overlay mode={mode as LayerMode} twin={twin} floor={floorNo} toScreen={(x, y) => [px(x), PD - sbFront - y]} />}
              {mode === 'structure' && twin.structure.columns.map((c, i) => (
                <rect key={i} x={px(c.x) - 0.4} y={PD - sbFront - c.y - 0.4} width={0.8} height={((c.size_y_mm ?? 230) / 304.8)} fill="#1D4ED8">
                  <title>{`C${i + 1}: ${c.size_mm}×${c.size_y_mm ?? c.size_mm} mm, ${c.load_tons} t`}</title>
                </rect>
              ))}
              <text x={PW / 2} y={PD + 2.6} textAnchor="middle" fontSize={1.2} fill="#64748B">Road ({twin.plot.orientation} side) · plot {lenShort(PW, u)}×{lenShort(PD, u)} · dashed orange = setback line</text>
              <g transform={`translate(${PW + 3.5}, 3) rotate(${NORTH_ROT[twin.plot.orientation] ?? 0})`} aria-label="North arrow">
                <circle r={2} fill="#fff" stroke="#475569" strokeWidth={0.15} />
                <polygon points="0,-1.7 -0.7,0.6 0.7,0.6" fill="#DC2626" />
                <text y={-2.3} textAnchor="middle" fontSize={1} fill="#111827">N</text>
              </g>
            </svg>
          )}
          {!view3d && LAYERS.includes(mode) && (
            mode === 'mep' ? <MepLegend layers={mepLayers} toggle={toggleMep} loadKw={(twin as any).mep_routes?.connected_load_kw} /> : <Legend mode={mode as LayerMode} />
          )}
        </div>
        {!view3d && tags.length > 0 && (
          <p className="mt-2 tabular-nums text-[11px] text-muted">{tags.map((id, i) => `${i + 1} ${roomName(id, floor?.rooms.find((r) => r.name === id)?.type ?? undefined)}`).join(' · ')}</p>
        )}
      </div>

      <aside className="w-full rounded-2xl border border-line bg-card p-5 print:mt-6 print:border-0 print:bg-card print:text-ink">
        {mode === 'structure' && <div className="mb-4"><p className="mb-2 tabular-nums text-[10px] uppercase text-terra">Structural design</p><StructurePanel twin={twin} /></div>}
        {room ? (
          <div className="space-y-3">
            <p className="tabular-nums text-[10px] uppercase text-terra">Selected room</p>
            <h3 className="text-lg font-semibold text-ink">{roomName(room.name, room.type ?? undefined)}</h3>
            <Row k="Size" v={`${lenShort(room.length_ft, u)} × ${lenShort(room.width_ft, u)} (${area(room.area_sqft, u)})`} />
            <Row k="Door" v={`${room.door_width_mm} mm`} />
            <Row k="Window" v={room.window_area_sqft ? area(room.window_area_sqft, u) : room.exterior ? 'Vent' : 'Internal (duct/exhaust)'} />
            <Row k="Direction" v={room.compass ?? '—'} />
            <Row k="Floor finish" v={label(room.material_floor)} />
            <Row k="Wall" v={`${room.color_wall_A?.hex ?? ''} · LRV ${room.color_wall_A?.lrv}`} swatch={room.color_wall_A?.hex} />
            {LAYERS.includes(mode) && <div className="pt-2"><RoomDetail mode={mode as LayerMode} twin={twin} room={room} /></div>}
            {canEdit && room.type !== 'stair' && room.type !== 'utility' && (
              <div className="flex gap-2 pt-2 print:hidden">
                <button type="button" disabled={busy} onClick={() => edit('grow')} className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-line px-2 py-1.5 text-xs text-ink hover:bg-paper2 disabled:opacity-50"><Plus className="h-3.5 w-3.5" />Bigger</button>
                <button type="button" disabled={busy} onClick={() => edit('shrink')} className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-line px-2 py-1.5 text-xs text-ink hover:bg-paper2 disabled:opacity-50"><Minus className="h-3.5 w-3.5" />Smaller</button>
              </div>
            )}
            <button type="button" onClick={() => setSelected(null)} className="text-xs text-muted underline print:hidden">Back to overview</button>
          </div>
        ) : (
          <div className="space-y-2">
            <div className="flex items-center gap-2"><Info className="h-4 w-4 text-terra" /><h3 className="tabular-nums text-xs font-semibold uppercase tracking-wider text-ink">Why this design</h3></div>
            <Row k="Plot" v={`${lenShort(PW, u)} × ${lenShort(PD, u)} (${plotArea(twin.plot.plot_area_sqft, u, loadRegional())})`} />
            <Row k="Built-up (FSI)" v={`${area(builtUp, u)} (FSI ${(builtUp / twin.plot.plot_area_sqft).toFixed(2)})`} />
            <Row k="Foundation" v={`${twin.structure.foundation.type}, ${len(twin.structure.foundation.depth_ft, u)}`} />
            <Row k="Columns" v={`${twin.structure.columns.length}`} />
            {mode === 'climate' && (
              <div className="flex flex-col items-center pt-2">
                <SunPath climate={(twin as any).climate} />
                <p className="text-center text-[11px] text-muted"><span className="text-red-700">June</span> · <span className="text-gold-dark">March/Sept</span> · <span className="text-terra">December</span> sun path</p>
              </div>
            )}
            {mode === 'sound' && <Row k="Road noise" v={`${(twin as any).sound?.outside_db ?? '—'} dB`} />}
            {((twin as any).suggestions ?? []).length > 0 && (
              <div className="mt-3 space-y-2">
                <p className="flex items-center gap-1.5 tabular-nums text-[11px] uppercase text-gold-dark"><Lightbulb className="h-3.5 w-3.5" />Suggestions</p>
                {((twin as any).suggestions as { kind: string; title: string; detail: string }[]).map((s) => (
                  <div key={s.title} className="rounded-lg border border-amber-200/60 bg-amber-50/30 p-2.5 text-xs text-gold-dark">
                    <span className="font-semibold">{s.title}.</span> <span className="text-gold-dark/80">{s.detail}</span>
                  </div>
                ))}
              </div>
            )}
            <ul className="mt-3 grid gap-2 sm:grid-cols-2">
              {decisions.map((d) => (
                <li key={d.field} className="rounded-lg bg-card/70 p-2.5 text-xs text-ink/80">
                  <span className="font-semibold text-ink">{FIELD[d.field] ?? label(d.field)}:</span> {decisionValue(d, u, builtUp, twin.plot.plot_area_sqft)}
                  <span className="block text-muted">{d.reason}</span>
                </li>
              ))}
            </ul>
            {Object.entries(trads).map(([k, p]) => (
              <details key={k} className="rounded-lg bg-card/70 p-2.5 text-xs text-ink/80">
                <summary className="cursor-pointer font-semibold text-ink">{label(k)} ({p.mode}) · {Math.round((p.score + 1) * 50)}% aligned</summary>
                <ul className="mt-2 space-y-1">
                  {p.findings.map((f) => <li key={f.rule}><span className={f.status === 'violated' ? 'text-red-700' : f.status === 'satisfied' ? 'text-green' : 'text-muted'}>{f.status.replace('_', ' ')}</span> · {f.rule}</li>)}
                </ul>
                {!p.verified && <p className="mt-2 text-muted">Rules are a research draft, not yet reviewed by an expert.</p>}
              </details>
            ))}
            <p className="pt-1 text-xs text-muted print:hidden">Click a room to see its numbers{canEdit ? ' or resize it' : ''}.</p>
          </div>
        )}

        {msg && <p role="status" className="mt-3 rounded-lg bg-card p-2 text-xs text-ink">{msg}</p>}

        <div className="mt-5 grid grid-cols-2 gap-2 border-t border-line/80 pt-4 sm:grid-cols-4 print:hidden">
          {canEdit && <button type="button" disabled={busy} onClick={() => edit('mirror')} className="col-span-2 flex items-center justify-center gap-1.5 rounded-lg border border-line px-3 py-2 text-xs text-ink hover:bg-paper2"><FlipHorizontal className="h-3.5 w-3.5" />Mirror the plan</button>}
          <details className="col-span-2 rounded-lg border border-line sm:col-span-2">
            <summary className="flex min-h-[44px] cursor-pointer items-center justify-center gap-1.5 px-3 text-sm text-ink hover:bg-paper2"><Download className="h-4 w-4" aria-hidden />Download</summary>
            <div className="grid gap-2 p-2">
          <button type="button" onClick={() => { track('export', { format: 'dxf' }); downloadFile(dxfUrl(twin.house_id), `${twin.house_id}.dxf`, twin.house_id).catch(() => {}); }} className="flex items-center justify-center gap-1.5 rounded-lg border border-line px-3 py-2 text-xs text-ink hover:bg-paper2"><Download className="h-3.5 w-3.5" />DXF (CAD)</button>
          <button type="button" onClick={() => { track('export', { format: 'glb' }); import('@/lib/glb').then(({ downloadGlb }) => downloadGlb(twin)).catch(() => {}); }} className="flex items-center justify-center gap-1.5 rounded-lg border border-line px-3 py-2 text-xs text-ink hover:bg-paper2"><Download className="h-3.5 w-3.5" />3D model (GLB)</button>
          <button type="button" onClick={() => { track('export', { format: 'pdf' }); window.print(); }} className="flex items-center justify-center gap-1.5 rounded-lg border border-line px-3 py-2 text-xs text-ink hover:bg-paper2"><Printer className="h-3.5 w-3.5" />PDF / print</button>
              <a href={`/house/${twin.house_id}/poster`} className="flex items-center justify-center gap-1.5 rounded-lg border border-line px-3 py-2 text-xs text-ink hover:bg-paper2"><Printer className="h-3.5 w-3.5" />Poster &amp; architect pack</a>
            </div>
          </details>
          <a href={`https://wa.me/?text=${encodeURIComponent('My Nestora house concept: ' + (typeof window !== 'undefined' ? window.location.href.split('?')[0] : ''))}`} target="_blank" rel="noopener noreferrer"
            onClick={() => track('design_shared', { via: 'whatsapp' })} className="flex items-center justify-center gap-1.5 rounded-lg border border-line px-3 py-2 text-xs text-ink hover:bg-paper2"><Share2 className="h-3.5 w-3.5" />WhatsApp</a>
          <button type="button" onClick={share} className="flex items-center justify-center gap-1.5 rounded-lg border border-line px-3 py-2 text-xs text-ink hover:bg-paper2"><Copy className="h-3.5 w-3.5" />Copy link</button>
          <div className="col-span-2 sm:col-span-4">
            <FlyInVideo rooms={twin.floors.flatMap((f) => f.rooms.map((r) => ({ f: f.floor_no, name: r.name, t: r.type ?? '', x: r.x ?? 0, y: r.y ?? 0, w: r.length_ft, d: r.width_ft })))}
              look={(twin.metadata as Record<string, any>)?.look as Look | undefined}
              plot={[-sbSide, -sbFront, -sbSide + twin.plot.plot_width_ft, -sbFront + twin.plot.plot_depth_ft]}
              caption={`${twin.plot.plot_width_ft} × ${twin.plot.plot_depth_ft} ft home`} fileName={`nestora-${twin.house_id}`} />
          </div>
          <a href={`/house/${twin.house_id}/boq`} className="col-span-2 flex min-h-[44px] items-center justify-between rounded-full border border-terra px-4 text-sm font-semibold text-terra hover:bg-terra/10 sm:col-span-4">
            <span>Cost estimate (3 finish levels)</span><ChevronRight className="h-4 w-4" />
          </a>
        </div>
      </aside>
      {/* the design comes first; the photo, styling, what-ifs and versions follow it */}
      <PhotoRender twin={twin} canEdit={canEdit} onUpdate={setTwin} />
      {canEdit && <ExteriorPanel houseId={twin.house_id} current={((twin.metadata as Record<string, any>)?.look as Look | undefined)?.exterior} onChanged={async () => setTwin(await getHouse(twin.house_id))} />}
      {canEdit && <WhatIf houseId={twin.house_id} onKept={async () => setTwin(await getHouse(twin.house_id))} />}
      {canEdit && <Versions houseId={twin.house_id} stamp={String((twin.metadata as Record<string, unknown>)?.candidate_id ?? '')} onRestored={async () => setTwin(await getHouse(twin.house_id))} />}
    </div>
  );
}

function Row({ k, v, swatch }: { k: string; v: string; swatch?: string }) {
  return (
    <div className="flex justify-between gap-3 border-b border-line/60 py-1 tabular-nums text-xs">
      <span className="text-muted">{k}</span>
      <span className="flex items-center gap-1.5 text-right text-ink">{swatch && <span className="inline-block h-3 w-3 rounded-sm border border-muted/50" style={{ background: swatch }} />}{v}</span>
    </div>
  );
}
