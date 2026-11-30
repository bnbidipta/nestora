'use client';

/* eslint-disable @typescript-eslint/no-explicit-any */
/**
 * The full structural design (backend engines/structure.py): status while it runs, then loads, foundation, member
 * sizes with their steel, and the bar-bending schedule. Shown in the Structure view.
 */
import { Loader2 } from 'lucide-react';
import { HouseTwin } from '@/lib/twin';

const Row = ({ k, v }: { k: string; v: string }) => (
  <div className="flex justify-between gap-3 border-b border-line/60 py-1 text-xs"><span className="text-muted">{k}</span><span className="text-right">{v}</span></div>
);

export default function StructurePanel({ twin }: { twin: HouseTwin }) {
  const t = twin as any;
  const status = t.metadata?.structure_check?.status;
  const d = t.structural_design ?? {};
  if (status === 'running') {
    return <p role="status" className="flex items-center gap-2 text-xs text-muted"><Loader2 className="h-3.5 w-3.5 animate-spin" />Checking the structure (frame analysis and member design)… the sizes shown are quick estimates until it finishes.</p>;
  }
  if (status === 'failed') return <p className="text-xs text-amber-800">The full structural check couldn&apos;t run for this design; the sizes shown are quick estimates.</p>;
  if (d.status !== 'done') return <p className="text-xs text-muted">Sizes shown are quick estimates; the full structural check runs when a design is chosen.</p>;
  const maxBy = (xs: any[], f: (x: any) => number) => xs.reduce((a, x) => (f(x) > f(a) ? x : a), xs[0]);
  const bigCol = maxBy(d.columns, (c) => c.pu_kn), bigBeam = maxBy(d.beams, (b) => b.m_hog_knm);
  return (
    <div className="space-y-3 text-xs">
      <p className="rounded-xl bg-paper2 p-2 text-ink/80">{d.note}</p>
      <div>
        <Row k="Concrete / steel" v={`${d.materials.concrete} / ${d.materials.steel}`} />
        <Row k="Foundation" v={`${d.foundation.type === 'raft' ? 'Raft' : 'Isolated footings'}: ${d.foundation.why}`} />
        <Row k="Soil bearing" v={`${d.soil.sbc_kn_m2} kN/m² — ${d.soil.note}`} />
        <Row k="Earthquake (IS 1893)" v={`Z ${d.loads.seismic.Z}, base shear ${d.loads.seismic.Vb_kn} kN on ${d.loads.seismic.W_kn} kN`} />
        <Row k="Wind (IS 875-3)" v={`${d.loads.wind.Vb_ms} m/s, ${d.loads.wind.pz_kn_m2} kN/m²`} />
        <Row k="Live load / roof" v={`${d.loads.live_kn_m2} / ${d.loads.roof_live_or_snow_kn_m2} kN/m²`} />
        <Row k="Heaviest column" v={`${bigCol.b_mm}×${bigCol.D_mm} mm, ${bigCol.bars}, ${bigCol.pu_kn} kN`} />
        <Row k="Most loaded beam" v={`${bigBeam.b_mm}×${bigBeam.D_mm} mm, top ${bigBeam.top}, bottom ${bigBeam.bottom}`} />
        <Row k="Steel (all)" v={`${(d.bbs.total_kg / 1000).toFixed(2)} t — ${Object.entries(d.bbs.kg_by_dia).map(([dia, kg]) => `${dia} mm ${kg} kg`).join(', ')}`} />
      </div>
      <details>
        <summary className="cursor-pointer font-medium">Columns ({d.columns.length})</summary>
        <table className="mt-1 w-full text-left tabular-nums">
          <thead className="text-muted"><tr><th>#</th><th>Size</th><th>Bars</th><th>Ties</th><th>Pu</th></tr></thead>
          <tbody>{d.columns.map((c: any) => <tr key={c.id} className="border-t border-line align-top"><td>{c.id}</td><td>{c.b_mm}×{c.D_mm}</td><td>{c.bars}</td><td>{c.ties}</td><td>{c.pu_kn} kN</td></tr>)}</tbody>
        </table>
      </details>
      <details>
        <summary className="cursor-pointer font-medium">Beams ({d.beams.length})</summary>
        <table className="mt-1 w-full text-left tabular-nums">
          <thead className="text-muted"><tr><th>#</th><th>Span</th><th>Size</th><th>Top / bottom</th><th>Stirrups</th></tr></thead>
          <tbody>{d.beams.map((b: any) => <tr key={b.id} className="border-t border-line align-top"><td>{b.id}</td><td>{b.span_m} m</td><td>{b.b_mm}×{b.D_mm}</td><td>{b.top} / {b.bottom}</td><td>{b.stirrups}</td></tr>)}</tbody>
        </table>
      </details>
      <details>
        <summary className="cursor-pointer font-medium">Footings ({d.footings.length}) and slabs ({d.slabs.length})</summary>
        <ul className="mt-1 space-y-0.5">
          {d.footings.map((f: any, i: number) => <li key={`f${i}`}>F{i + 1}: {f.side_m} × {f.side_m} m, {f.depth_mm} mm deep, {f.bars}</li>)}
          {d.slabs.map((s: any, i: number) => <li key={`s${i}`}>Slab level {s.level} panel {s.panel.join('-')}: {s.thickness_mm} mm, {s.short_bottom.dia} mm @ {s.short_bottom.spacing_mm} short way</li>)}
        </ul>
      </details>
      <details>
        <summary className="cursor-pointer font-medium">Bar-bending schedule ({d.bbs.rows.length} lines)</summary>
        <table className="mt-1 w-full text-left tabular-nums">
          <thead className="text-muted"><tr><th>Member</th><th>Mark</th><th>No.</th><th>Dia</th><th>Cut (m)</th><th>kg</th></tr></thead>
          <tbody>{d.bbs.rows.map((r: any, i: number) => <tr key={i} className="border-t border-line"><td>{r.member}</td><td>{r.mark}</td><td>{r.count}</td><td>{r.dia_mm}</td><td>{r.cut_length_m}</td><td>{r.kg}</td></tr>)}</tbody>
        </table>
      </details>
    </div>
  );
}
