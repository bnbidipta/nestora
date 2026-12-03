'use client';

import { useEffect, useState } from 'react';
import { ChecksResponse, getChecks } from '@/lib/api';

const LEVEL: Record<string, string> = {
  concept: 'Concept: rules of thumb', calculated: 'Calculated by Nestora, not yet reviewed',
  reviewed: 'Reviewed by a professional', approved: 'Approved by the authority',
};

/** How far each discipline's evidence goes for this revision, and what is still pending (HANDOFF PR 5). */
export default function EvidencePanel({ houseId }: { houseId: string }) {
  const [d, setD] = useState<ChecksResponse | null>(null);
  useEffect(() => { getChecks(houseId).then(setD).catch(() => setD(null)); }, [houseId]);
  if (!d?.claims) return null;
  const conflicts = d.results.filter((r) => r.rule.startsWith('coord.') && r.status === 'fail');
  return (
    <section className="mb-6 rounded-2xl border border-line bg-card p-4" aria-labelledby="evidence-h">
      <h2 id="evidence-h" className="font-semibold text-ink">What this design rests on</h2>
      <p className="mt-1 text-sm text-ink/80">{d.claims.lines[0]}</p>
      <ul className="mt-3 space-y-2 text-sm">
        {Object.entries(d.evidence).map(([k, v]) => (
          <li key={k}>
            <span className="font-medium capitalize text-ink">{k}</span>: {LEVEL[v.level] ?? v.level}
            {v.pending.length > 0 && <span className="text-ink/70">. Pending: {v.pending.join('; ')}</span>}
          </li>
        ))}
      </ul>
      {conflicts.length > 0 && (
        <div className="mt-3 text-sm">
          <p className="font-medium text-ink">Conflicts between disciplines to resolve</p>
          <ul className="list-disc pl-5 text-ink/80">{conflicts.map((c) => <li key={c.rule + c.element}>{c.reason}</li>)}</ul>
        </div>
      )}
    </section>
  );
}
