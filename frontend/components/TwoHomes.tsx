'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Loader2 } from 'lucide-react';
import { ApiError, TwoHomes as TwoHomesT, TwoHomesOption, addVerdict, chooseOption, downloadFile, getTwoHomes, startTwoHomes, twoHomesDxfUrl } from '@/lib/api';
import PlanThumb from '@/components/PlanThumb';
import SectionView from '@/components/SectionView';
import { roomName } from '@/lib/rooms';

/** Two architecturally different homes for the same brief, side by side: what each is for, what it gives up, plan and
 * section, and a place to say what you would do differently (HANDOFF PR 4). */
export default function TwoHomes({ houseId }: { houseId: string }) {
  const router = useRouter();
  const [data, setData] = useState<TwoHomesT | null>(null);
  const [err, setErr] = useState('');

  useEffect(() => {
    let stop = false;
    (async () => {
      try {
        let d = await getTwoHomes(houseId);
        if (d.status === 'none' || d.status === 'failed') d = { ...(await startTwoHomes(houseId)), verdicts: d.verdicts };
        while (!stop && d.status === 'running') {
          setData(d);
          await new Promise((r) => setTimeout(r, 4000));
          d = await getTwoHomes(houseId);
        }
        if (!stop) setData(d);
      } catch (e) {
        if (!stop) setErr((e as Error).message);
      }
    })();
    return () => { stop = true; };
  }, [houseId]);

  if (err) return <p className="p-6 text-sm text-red-700">{err}</p>;
  if (!data || data.status === 'running') {
    return (
      <div className="flex items-center gap-2 p-6 text-sm text-ink/80">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> Designing two different homes for your brief. This takes about a minute.
      </div>
    );
  }
  const opts = data.options ?? [];
  const d = data.difference;
  return (
    <main className="mx-auto max-w-6xl p-4 md:p-6">
      <h1 className="font-display text-2xl text-ink">Two different homes for your brief</h1>
      <p className="mt-1 text-sm text-ink/80">
        Both are designed for the same family and the same plot. They differ in how you would live in them, not just where the rooms sit.
      </p>
      {data.status === 'failed' && <p className="mt-3 text-sm text-red-700">The comparison failed: {data.why}</p>}
      {d && (
        <p className="mt-3 rounded-lg bg-sand/40 p-3 text-sm text-ink">
          {data.same_program ? 'Both meet everything you asked for. ' : 'They do not both meet everything you asked for; see each one. '}
          {d.materially_different
            ? `They share ${Math.round(d.door_connections_shared * 100)}% of their door connections.`
            : 'These two came out too similar to count as different homes.'}
        </p>
      )}
      <div className="mt-5 grid gap-6 md:grid-cols-2">
        {opts.map((o) => <Card key={o.concept} o={o} houseId={houseId} verdicts={data.verdicts.filter((v) => v.candidate_id === o.id)}
          onChosen={() => router.push(`/house/${houseId}?intro=1`)} />)}
      </div>
    </main>
  );
}

function Card({ o, houseId, verdicts, onChosen }: { o: TwoHomesOption; houseId: string; verdicts: TwoHomesT['verdicts']; onChosen: () => void }) {
  const floors = Array.from(new Set((o.preview ?? []).map((r) => r.f))).sort();
  const [floor, setFloor] = useState(floors[0] ?? 0);
  const [tags, setTags] = useState<string[]>([]);
  const [text, setText] = useState('');
  const [saved, setSaved] = useState(verdicts);
  const [accept, setAccept] = useState<{ items: string[]; changes: string[]; brief_revision: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  if (!o.available) {
    return (
      <section className="rounded-xl border border-ink/10 p-4">
        <h2 className="font-semibold text-ink">{o.concept === 'privacy' ? 'For privacy between generations' : 'Around an outdoor room'}</h2>
        <p className="mt-2 text-sm text-ink/80">
          {o.outcome === 'infeasible' ? 'Not possible on this plot: ' : 'Could not finish this design: '}{o.why || o.outcome}
        </p>
      </section>
    );
  }
  const choose = async (acc?: { items: string[]; brief_revision: number }) => {
    setBusy(true);
    try {
      await chooseOption(houseId, o.id!, acc ? { ...acc, candidate_id: o.id! } : undefined);
      onChosen();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.detail?.items) setAccept(e.detail);
      else setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    setBusy(true);
    try {
      const v = await addVerdict(houseId, o.id!, text.trim(), tags);
      setSaved([...saved, v]);
      setText('');
      setTags([]);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="rounded-xl border border-ink/10 p-4">
      <h2 className="font-semibold text-ink">{o.title}</h2>
      <p className="mt-2 text-sm text-ink">{o.serves}</p>
      <p className="mt-2 text-sm text-ink/80"><span className="font-medium">Trade-off:</span> {o.trade_off}</p>
      {!!o.compromises?.length && (
        <ul className="mt-2 list-disc pl-5 text-sm text-amber-800">{o.compromises.map((c) => <li key={c}>{c}</li>)}</ul>
      )}
      <div className="mt-3 flex gap-2" role="tablist" aria-label="Floor">
        {floors.map((f) => (
          <button key={f} type="button" role="tab" aria-selected={f === floor} onClick={() => setFloor(f)}
            className={`rounded-full px-3 py-1 text-xs ${f === floor ? 'bg-ink text-white' : 'bg-ink/5 text-ink'}`}>
            {f === 0 ? 'Ground' : `Floor ${f}`}
          </button>
        ))}
      </div>
      <div className="mt-2 aspect-[4/5]">
        <PlanThumb rooms={o.preview ?? []} floor={floor} envelope={o.summary!.envelope_ft as [number, number]}
          onRoom={(id) => setTags((t) => (t.includes(id) ? t.filter((x) => x !== id) : [...t, id]))} selected={tags[tags.length - 1] ?? null} />
      </div>
      {o.section && <div className="mt-3"><SectionView s={o.section} /></div>}
      <div className="mt-4 flex flex-wrap gap-2">
        <button type="button" disabled={busy || !o.eligible} onClick={() => choose()}
          className="rounded-full bg-terra px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">Choose this home</button>
        <button type="button" onClick={() => downloadFile(twoHomesDxfUrl(houseId, o.id!), 'option.dxf', houseId).catch((e) => setMsg(e.message))}
          className="rounded-full border border-ink/20 px-4 py-2 text-sm text-ink">
          Drawings for an architect (anonymised DXF)
        </button>
      </div>
      {accept && (
        <div className="mt-3 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm">
          <p>This home changes something you asked for:</p>
          <ul className="list-disc pl-5">{accept.changes.map((c) => <li key={c}>{c}</li>)}</ul>
          <button type="button" disabled={busy} onClick={() => choose({ items: accept.items, brief_revision: accept.brief_revision })}
            className="mt-2 rounded-full bg-ink px-3 py-1 text-white">Accept these changes and choose</button>
        </div>
      )}
      {msg && <p className="mt-2 text-sm text-red-700">{msg}</p>}
      <div className="mt-4 border-t border-ink/10 pt-3">
        <label htmlFor={`v-${o.concept}`} className="text-sm font-medium text-ink">What would you do differently in this home?</label>
        <p className="text-xs text-ink/70">Tap rooms on the plan to say which ones you mean{tags.length ? `: ${tags.map((t) => roomName(t, '')).join(', ')}` : '.'}</p>
        <textarea id={`v-${o.concept}`} value={text} onChange={(e) => setText(e.target.value)} rows={3}
          className="mt-1 w-full rounded-lg border border-ink/20 p-2 text-sm" />
        <button type="button" disabled={busy || text.trim().length < 3} onClick={save}
          className="mt-1 rounded-full bg-ink px-3 py-1 text-sm text-white disabled:opacity-50">Save</button>
        {saved.map((v) => (
          <p key={v.at} className="mt-2 text-sm text-ink/80">“{v.text}”{v.spaces.length ? ` (${v.spaces.map((s) => roomName(s, '')).join(', ')})` : ''}</p>
        ))}
      </div>
    </section>
  );
}
