import type { SectionData } from '@/lib/api';

/** A building section (metres: y along the plot's depth, road on the left; z up), drawn from backend/app/services/section.py,
 * with the noon sun at the solstices and the equinox. */
const STROKE: Record<string, { c: string; w: number; dash?: string }> = {
  wall: { c: '#1F2937', w: 0.08 }, slab: { c: '#1F2937', w: 0.06 }, floor: { c: '#1F2937', w: 0.08 }, parapet: { c: '#475569', w: 0.06 },
  edge: { c: '#94A3B8', w: 0.04, dash: '0.2 0.15' }, skylight: { c: '#0EA5E9', w: 0.1 }, ground: { c: '#78716C', w: 0.06 },
  road: { c: '#78716C', w: 0.12 },
};

export default function SectionView({ s }: { s: SectionData }) {
  const { y0, y1, z1 } = s.extent;
  const pad = 0.8, top = z1 + 1.5;
  const Z = (z: number) => top - z;  // svg y grows downwards
  const sunDir = (from: string) => (from === 'front' ? -1 : 1);
  return (
    <figure className="w-full">
      <svg viewBox={`${y0 - pad} ${-pad} ${y1 - y0 + 2 * pad + 2.5} ${top + 2 * pad}`} className="w-full" role="img"
        aria-label={`Section through ${s.through ?? 'the house'}`}>
        {s.sun.filter((x) => x.from !== 'across').map((x) => {
          const a = (x.altitude_deg * Math.PI) / 180, L = top * 1.2, ox = sunDir(x.from) > 0 ? y1 : y0;
          const sx = ox + sunDir(x.from) * Math.cos(a) * L * 0.4, sy = Z(z1) - Math.sin(a) * L * 0.4;
          return (
            <g key={x.season}>
              <line x1={sx} y1={sy} x2={ox - sunDir(x.from) * 1} y2={Z(z1 - 0.5)} stroke="#F59E0B" strokeWidth={0.05} strokeDasharray="0.25 0.15" />
              <text x={sx} y={sy - 0.15} fontSize={0.35} fill="#B45309" textAnchor="middle">{x.season} {x.altitude_deg}°</text>
            </g>
          );
        })}
        {s.lines.map(([ya, za, yb, zb, k], i) => {
          const st = STROKE[k] ?? STROKE.wall;
          return <line key={i} x1={ya} y1={Z(za)} x2={yb} y2={Z(zb)} stroke={st.c} strokeWidth={st.w} strokeDasharray={st.dash} />;
        })}
        {Object.entries(s.levels).map(([f, z]) => (
          <text key={f} x={y1 + 0.2} y={Z(z + s.floor_height_m / 2)} fontSize={0.35} fill="#334155">{`F${f} +${z.toFixed(2)}`}</text>
        ))}
        <text x={y0} y={Z(-0.5)} fontSize={0.35} fill="#57534E">road</text>
      </svg>
      <figcaption className="mt-1 space-y-0.5 text-xs text-ink/80">
        {s.notes.map((n) => <p key={n}>{n}</p>)}
      </figcaption>
    </figure>
  );
}
