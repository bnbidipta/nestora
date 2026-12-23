'use client';

/** Door and window schedule and area statement (backend services/schedules.py), as on an architect's drawing set. */
import { DoorOpen } from 'lucide-react';
import type { HouseTwin } from '@/lib/twin';

type OpeningType = { tag: string; kind: string; width_ft_in: string; height_ft_in: string; width_m: number; height_m: number; sill_m: number; count: number; where: string[] };
type FloorArea = { floor: number; built_up_m2: number; built_up_sqft: number; open: Record<string, { m2: number; sqft: number }> };
type Areas = { floors: FloorArea[]; total_built_up_m2: number; total_built_up_sqft: number; plot_m2: number; plot_sqft: number; fsi_used: number | null; ground_coverage: number | null };

const OPEN_NAME: Record<string, string> = { porch: 'Parking', courtyard: 'Courtyard', void: 'Double-height void', deck: 'Deck', balcony: 'Balconies', terrace: 'Terrace' };
const floorName = (f: number) => (f === 0 ? 'Ground floor' : f === 1 ? 'First floor' : `Floor ${f}`);

export default function Schedules({ twin }: { twin: HouseTwin }) {
  const s = twin.metadata?.schedules as { openings: { types: OpeningType[] }; areas: Areas } | undefined;
  if (!s) return null;
  const th = 'px-2 py-1.5 text-left text-xs font-semibold text-ink';
  const td = 'px-2 py-1.5 text-sm text-ink/90 tabular-nums';
  return (
    <section className="mt-8 grid gap-6 lg:grid-cols-2" aria-label="Schedules">
      <div className="rounded-2xl border border-line bg-card p-4">
        <h2 className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-ink"><DoorOpen className="h-4 w-4 text-gold-dark" aria-hidden />Door and window schedule</h2>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead><tr className="border-b border-line"><th className={th}>Tag</th><th className={th}>Type</th><th className={th}>Size (W × H)</th><th className={th}>Sill</th><th className={th}>Nos</th><th className={th}>Where</th></tr></thead>
            <tbody>
              {s.openings.types.map((t) => (
                <tr key={t.tag} className="border-b border-line/60 align-top">
                  <td className={`${td} font-semibold`}>{t.tag}</td>
                  <td className={td}>{t.tag === 'MD' ? 'Main door' : t.kind}</td>
                  <td className={td}>{t.width_ft_in} × {t.height_ft_in}<div className="text-xs text-muted">{t.width_m.toFixed(2)} × {t.height_m.toFixed(2)} m</div></td>
                  <td className={td}>{t.sill_m ? `${t.sill_m.toFixed(2)} m` : '—'}</td>
                  <td className={td}>{t.count}</td>
                  <td className={`${td} text-xs`}>{t.where.join(', ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="rounded-2xl border border-line bg-card p-4">
        <h2 className="mb-3 text-xs font-semibold uppercase tracking-wider text-ink">Area statement</h2>
        <table className="w-full">
          <thead><tr className="border-b border-line"><th className={th}>Floor</th><th className={th}>Built-up</th><th className={th}>Open areas</th></tr></thead>
          <tbody>
            {s.areas.floors.map((f) => (
              <tr key={f.floor} className="border-b border-line/60 align-top">
                <td className={td}>{floorName(f.floor)}</td>
                <td className={td}>{f.built_up_sqft.toLocaleString('en-IN')} sq.ft<div className="text-xs text-muted">{f.built_up_m2} m²</div></td>
                <td className={`${td} text-xs`}>{Object.entries(f.open).map(([k, v]) => `${OPEN_NAME[k] ?? k} ${v.sqft} sq.ft`).join(', ') || '—'}</td>
              </tr>
            ))}
            <tr className="font-semibold"><td className={td}>Total</td><td className={td}>{s.areas.total_built_up_sqft.toLocaleString('en-IN')} sq.ft<div className="text-xs font-normal text-muted">{s.areas.total_built_up_m2} m²</div></td><td className={td} /></tr>
          </tbody>
        </table>
        <p className="mt-3 text-sm text-ink/80">Plot {s.areas.plot_sqft.toLocaleString('en-IN')} sq.ft · FSI used {s.areas.fsi_used ?? '—'} · ground coverage {s.areas.ground_coverage != null ? `${Math.round(s.areas.ground_coverage * 100)}%` : '—'}</p>
      </div>
    </section>
  );
}
