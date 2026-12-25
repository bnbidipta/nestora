import { HouseTwin } from './twin';
import { supabase } from './supabase';
export type { HouseTwin };

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';

// Anonymous creators get an edit token per house; the browser keeps it until the house is claimed.
const tokenKey = (houseId: string) => `nestora_edit_token_${houseId}`;

function readToken(houseId: string): string | null {
  try {
    return localStorage.getItem(tokenKey(houseId));
  } catch {
    return null;
  }
}

async function authHeaders(houseId?: string): Promise<Record<string, string>> {
  const h: Record<string, string> = {};
  const { data } = await supabase.auth.getSession();
  if (data.session) h.Authorization = `Bearer ${data.session.access_token}`;
  const token = houseId ? readToken(houseId) : null;
  if (token) h['X-Edit-Token'] = token;
  return h;
}

/** Tells the page the backend is waking from sleep (free host), so it can show a notice. */
function waking(on: boolean) {
  if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('nestora:waking', { detail: on }));
}

/** fetch with a 2-minute timeout; while the free backend wakes up (network error or 502/503/504) it retries for ~90 s. */
async function fetchAwake(url: string, init: RequestInit): Promise<Response> {
  const until = Date.now() + 90_000;
  for (let wait = 3000; ; wait = Math.min(wait * 1.5, 10_000)) {
    try {
      const res = await fetch(url, { ...init, signal: init.signal ?? AbortSignal.timeout(120_000) });
      if (![502, 503, 504].includes(res.status) || Date.now() > until) { waking(false); return res; }
    } catch (e) {
      if ((e as Error).name === 'TimeoutError') { waking(false); throw new Error('The server took too long. Please try again.'); }
      if (Date.now() > until) { waking(false); throw new Error('Could not reach Nestora. Check your connection and try again.'); }
    }
    waking(true);
    await new Promise((r) => setTimeout(r, wait));
  }
}

/** fetch + JSON with a readable error for non-2xx responses. */
/** An API error that keeps the server's structured detail (e.g. the changes a compromise needs accepted). */
export class ApiError extends Error {
  constructor(message: string, public status: number, public detail?: any) { super(message); }
}

async function call<T = any>(path: string, init: RequestInit = {}, houseId?: string): Promise<T> {
  const headers = { ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...(await authHeaders(houseId)), ...init.headers };
  const res = await fetchAwake(`${API_BASE}${path}`, { ...init, headers });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = json?.detail?.message || json?.detail || json?.error?.message || `Request failed (${res.status})`;
    throw new ApiError(typeof msg === 'string' ? msg : 'Request failed', res.status, json?.detail);
  }
  return json as T;
}

/** Wakes the backend early; the free host sleeps after 15 idle minutes. */
export function warmUpApi(): void {
  fetch(`${API_BASE}/health`).catch(() => {});
}

export async function createHouse(data: object = {}): Promise<string> {
  const json = await call<{ success: boolean; house_id: string; edit_token?: string }>('/api/v1/house', {
    method: 'POST',
    body: JSON.stringify(data),
  });
  if (json.edit_token) {
    try {
      localStorage.setItem(tokenKey(json.house_id), json.edit_token);
    } catch {
      /* private mode: the house stays readable but can't be edited later */
    }
  }
  return json.house_id;
}

export async function getHouse(houseId: string): Promise<HouseTwin> {
  const json = await call<{ success: boolean; data: HouseTwin }>(`/api/v1/house/${houseId}`, {}, houseId);
  return json.data;
}

export type Strictness = 'off' | 'soft' | 'strict';

/** Mirrors backend/app/models/brief.py. */
export interface Brief {
  build_type: 'new_plot' | 'renovation' | 'flat_interior';
  city: string;
  plot_kind: 'urban' | 'farmhouse';
  parking_place: 'covered' | 'open_drive';
  state: string;
  plot_width_ft: number;
  plot_depth_ft: number;
  road_width_m: number;
  facing: 'N' | 'E' | 'S' | 'W';
  corner_plot: boolean;
  soil: 'black_cotton' | 'red_soil' | 'hard_rock' | 'coastal';
  floors_wanted: number;
  parking: 'none' | 'two_wheeler' | 'car';
  cars: number;
  two_wheelers: number;
  flood_prone: boolean;
  future_extra_floor: boolean;
  lift: 'none' | 'shaft' | 'lift';
  low_maintenance: boolean;
  budget_inr: number;
  tier: 'economy' | 'standard' | 'premium';
  adults: number;
  elders: number;
  elder_mobility_issue: boolean;
  couples?: number;
  singles?: number;
  elder_couples?: number;
  elder_singles?: number;
  bedrooms?: number | null;
  kids: number;
  pets: boolean;
  wfh_people: number;
  joint_family: boolean;
  rental_floor: boolean;
  puja: 'none' | 'nook' | 'room';
  kitchen: 'closed' | 'open';
  bedroom_privacy: 'private' | 'open';
  dining_seats?: number;
  guest_room: boolean;
  help_room: boolean;
  laundry: boolean;
  store_room: boolean;
  master_dressing: boolean;
  dressing_all: boolean; mud_room: boolean; pantry: boolean; working_kitchen: boolean; gym: boolean; deck: boolean;
  courtyard: boolean; double_height_living: boolean; sunken_living: boolean; tall_openings: boolean;
  room_sizes?: Record<string, number>; // m2 per room type; at least this big
  compact?: boolean; // set by the server when standard sizes don't fit
  terrace_garden: boolean;
  consent_training?: boolean;
  extracted?: Record<string, unknown>;
  sewer_available?: boolean;
  soil_sbc_kn_m2?: number | null;
  bathrooms?: number | null;
  independent_cars?: boolean;  // false allows tandem parking
  gate_ft?: [number, number] | null;  // surveyed vehicle gate on the frontage, ft from the left corner  // empty: as many as the plan derives; only reachable ones count
  sources?: Record<string, 'user' | 'default' | 'site'>;  // which answers the family set (they become requirements)
  priorities?: Record<string, 'required' | 'preferred'>;  // requirement id -> the family's own priority
  traditions: Record<string, Strictness>;
  styles: string[];
  styles_locked: boolean;
  free_text: string;
}

export interface StyleEntry {
  photo?: string | null;
  photo_credit?: string | null;
  id: string;
  name: string;
  group: string;
  climate: string[];
  features: string[];
  palette: Record<'wall' | 'accent' | 'wood' | 'floor', string>;
  cost: string;
  mumbai: string;
}

export interface Option {
  id: string;
  pass: boolean;
  judge: { pass: boolean; failures: { rule_id: string; message: string }[]; warnings: { rule_id: string; message: string }[] };
  traditions: Record<string, { mode: Strictness; score: number }>;
  score: { total: number; brief_fit: Record<string, number>; features: Record<string, number> };
  summary: {
    floors: number; parking: string; stilt: boolean; arrangement: string; built_up_sqft: number; fsi_used: number;
    bedrooms: number; cost_inr: { low: number; expected: number; high: number }; dropped: string[]; compact?: boolean; envelope_ft: [number, number];
  };
  preview: { f: number; id: string; t: string; x: number; y: number; w: number; d: number }[];
  look?: import('./house3d').Look;
  tradition_relaxed?: boolean;
  // the family's brief against this option (backend services/requirements.py)
  requirements?: Requirement[];
  meets_brief?: boolean;
  requires_acceptance?: boolean;
  unmet_required?: string[];
  compromises?: string[];
}

export interface Requirement {
  id: string; priority: 'required' | 'preferred'; requested: unknown; observed: unknown; status: 'met' | 'unmet';
  evidence: string[]; source: string;
}

/** What the search established: match, searching, compromise_only, infeasible, search_limit, busy, error, no_match. */
export interface SearchStatus { status: string; why?: string; scope?: Record<string, unknown> }

export interface Acceptance { brief_revision: number; candidate_id: string; items: string[] }

export interface OptionsResponse {
  success: boolean; status: string; round?: number; options: Option[]; reason?: string; exhausted?: boolean;
  pending?: number;  // solver designs still on their way (they join the board as new cards)
  search_status?: string; search?: SearchStatus; brief_revision_id?: number;
}

export interface ExistingPlan {
  source: string;
  rooms: { name: string; type: string; poly_ft: [number, number][] }[];
  doors: { hinge_ft: [number, number]; closed_ft: [number, number]; width_ft: number; double: boolean }[];
}
export const saveExistingPlan = (houseId: string, plan: ExistingPlan) =>
  call<{ success: boolean; rooms: number; doors: number; carpet_sqft: number }>(
    `/api/v1/house/${houseId}/existing-plan`, { method: 'POST', body: JSON.stringify(plan) }, houseId);

export const saveBrief = (houseId: string, brief: Brief) =>
  call<{ success: boolean; understood: string[]; waitlist: string | null }>(
    `/api/v1/house/${houseId}/brief`, { method: 'POST', body: JSON.stringify(brief) }, houseId);

export const extractBrief = (text: string) =>
  call<{ fields: Partial<Brief>; evidence: Record<string, string>; questions: string[]; source: string }>(
    '/api/v1/brief/extract', { method: 'POST', body: JSON.stringify({ text }) });

export const plotCheck = (w: number, d: number, road: number) =>
  call<{ ok: boolean; buildable_m2: number; need_m2: number; envelope_m: [number, number]; reason: string }>(`/api/v1/plot-check?w=${w}&d=${d}&road=${road}`);
export const getStyles = () => call<{ groups: string[]; styles: StyleEntry[] }>('/api/v1/styles');

export const getTraditions = () =>
  call<{ traditions: { id: string; name: string; description: string; verified: boolean }[] }>('/api/v1/traditions');

export const joinWaitlist = (kind: 'city' | 'flat_interior' | 'renovation', email: string, city?: string) =>
  call('/api/v1/waitlist', { method: 'POST', body: JSON.stringify({ kind, email, city }) });

export interface SwipeCard {
  id: string; file: string; deck: string; style: string; style_name: string; alt: string; author: string; url: string; licence: string; ai?: boolean;
}

export const getSwipeCards = (styles: string[] = []) =>
  call<{ cards: SwipeCard[]; min_swipes: number; max_swipes: number }>(`/api/v1/swipe/cards${styles.length ? `?styles=${encodeURIComponent(styles.join(','))}` : ''}`);

export const submitSwipe = (houseId: string, swipe: { card_id: string; direction: 'left' | 'right'; dwell_ms: number }) =>
  call<{ done: boolean; swipes: number; recommended_styles: string[]; style_scores: Record<string, number>; confidence: number }>(
    `/api/v1/house/${houseId}/swipe`, { method: 'POST', body: JSON.stringify(swipe) }, houseId);

export const startOptions = (houseId: string) =>
  call<OptionsResponse>(`/api/v1/house/${houseId}/options`, { method: 'POST' }, houseId);

export const sendContact = (body: { topic: string; message: string; email?: string; website?: string }) =>
  call<{ success: boolean }>('/api/v1/contact', { method: 'POST', body: JSON.stringify(body) });

export const optionsProgress = (houseId: string) =>
  call<{ round: number; options: Option[]; pending: number; search?: SearchStatus }>(`/api/v1/house/${houseId}/options`, {}, houseId);

export const selectOptions = (houseId: string, keep: string[], discard: string[]) =>
  call<OptionsResponse>(`/api/v1/house/${houseId}/options/select`, { method: 'POST', body: JSON.stringify({ keep, discard }) }, houseId);

export const chooseOption = (houseId: string, id: string, accept?: Acceptance) =>
  call<{ success: boolean; status: string; status_reasons?: string[] }>(`/api/v1/house/${houseId}/options/choose`,
    { method: 'POST', body: JSON.stringify({ id, accept }) }, houseId);

export const editHouse = (houseId: string, action: 'grow' | 'shrink' | 'mirror', room?: string) =>
  call<{ success: boolean; status: string }>(`/api/v1/house/${houseId}/edit`, { method: 'POST', body: JSON.stringify({ action, room }) }, houseId);

export interface WhatIf {
  change: string; note: string; preview: Option['preview']; envelope_ft: [number, number]; dropped: string[];
  possible?: boolean; applied?: boolean; preview_id?: string; outcome?: string; why?: string; repeated?: boolean;
  cost_inr: { low: number; expected: number; high: number }; cost_before_inr: { low: number; expected: number; high: number };
  built_up_sqft: number; built_up_before_sqft: number;
}
export const whatIf = (houseId: string, change: 'study' | 'guest' | 'floor' | 'kitchen', apply = false, previewId?: string) =>
  call<WhatIf & { success?: boolean; status?: string }>(`/api/v1/house/${houseId}/whatif`,
    { method: 'POST', body: JSON.stringify({ change, apply, preview_id: previewId }) }, houseId);

export const makeVoteLink = (houseId: string) =>
  call<{ token: string }>(`/api/v1/house/${houseId}/vote-link`, { method: 'POST' }, houseId);
export const readVote = (houseId: string, t: string) =>
  call<{ options: Option[]; tally: Record<string, string[]> }>(`/api/v1/house/${houseId}/vote?t=${encodeURIComponent(t)}`);
export const castVote = (houseId: string, body: { token: string; voter: string; name: string; likes: string[] }) =>
  call<{ tally: Record<string, string[]> }>(`/api/v1/house/${houseId}/vote`, { method: 'POST', body: JSON.stringify(body) });
export const ownerVotes = (houseId: string) =>
  call<{ tally: Record<string, string[]>; people: number }>(`/api/v1/house/${houseId}/votes`, {}, houseId);
export const listVersions = (houseId: string) =>
  call<{ versions: { n: number; note: string; at: number }[] }>(`/api/v1/house/${houseId}/versions`, {}, houseId);
export const restoreVersion = (houseId: string, n: number) =>
  call<{ status: string }>(`/api/v1/house/${houseId}/versions/${n}/restore`, { method: 'POST' }, houseId);

export const exteriorVocab = () =>
  call<{ elements: Record<string, { label: string; options: Record<string, string> }> }>('/api/v1/exterior/vocab');
export const setExterior = (houseId: string, body: { choices?: Record<string, unknown>; text?: string; reset?: boolean }) =>
  call<{ status: string; reply: string; unsupported: string[] }>(`/api/v1/house/${houseId}/exterior`, { method: 'POST', body: JSON.stringify(body) }, houseId);

export const savePreview = (houseId: string, image: string) =>
  call<{ preview: string | null }>(`/api/v1/house/${houseId}/preview`, { method: 'POST', body: JSON.stringify({ image }) }, houseId);

export const requestPhoto = (houseId: string, image: string, depth?: string, windows?: string) =>
  call<{ render: Record<string, unknown> }>(`/api/v1/house/${houseId}/photo`, { method: 'POST', body: JSON.stringify({ image, depth, windows }) }, houseId);

export const dxfUrl = (houseId: string) => `${API_BASE}/api/v1/house/${houseId}/export/dxf`;

/** Downloads an owner-only file (the edit token or sign-in travels in the headers, which a plain link can't send). */
export async function downloadFile(url: string, filename: string, houseId: string): Promise<void> {
  const res = await fetchAwake(url, { headers: await authHeaders(houseId) });
  if (!res.ok) throw new ApiError(`Download failed (${res.status})`, res.status);
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await res.blob());
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
}


export const requestReview = (houseId: string) =>
  call(`/api/v1/house/${houseId}/review`, { method: 'POST' }, houseId);

/** Attaches an anonymous house to the signed-in account. */
export async function claimHouse(houseId: string): Promise<void> {
  await call(`/api/v1/house/${houseId}/claim`, { method: 'POST' }, houseId);
  try {
    localStorage.removeItem(tokenKey(houseId));
  } catch {
    /* ignore */
  }
}

/** True if this browser created the house or the user may own it (used to show edit actions). */
export const canEditLocally = (houseId: string) => readToken(houseId) !== null;

/** Two architecturally different homes for the same brief (backend/app/services/compare.py, HANDOFF PR 4). */
export interface SectionData {
  cut_x_m: number; through: string | null; floor_height_m: number; levels: Record<string, number>;
  lines: [number, number, number, number, string][]; sun: { season: string; altitude_deg: number; from: string }[];
  notes: string[]; extent: { y0: number; y1: number; z1: number };
}
export interface TwoHomesOption extends Partial<Option> {
  concept: string; available: boolean; eligible?: boolean; meets_brief?: boolean; mode?: string; title?: string; serves?: string; trade_off?: string;
  outcome?: string; why?: string; section?: SectionData; features?: { id: string; kind: string; area_m2: number; access: string[]; sees: string[] }[];
}
export interface TwoHomes {
  status: 'none' | 'running' | 'done' | 'failed'; why?: string; options?: TwoHomesOption[]; same_program?: boolean;
  difference?: { door_connections_shared: number; only_first: string[]; only_second: string[]; mirror_or_same: boolean; materially_different: boolean } | null;
  verdicts: { candidate_id: string; concept: string; by: string; text: string; spaces: string[]; at: number }[];
}
export const startTwoHomes = (houseId: string) => call<TwoHomes>(`/api/v1/house/${houseId}/compare`, { method: 'POST' }, houseId);
export const getTwoHomes = (houseId: string) => call<TwoHomes>(`/api/v1/house/${houseId}/compare`, {}, houseId);
export const addVerdict = (houseId: string, candId: string, text: string, spaces: string[], by: 'family' | 'architect' = 'family') =>
  call(`/api/v1/house/${houseId}/compare/${candId}/verdict`, { method: 'POST', body: JSON.stringify({ text, spaces, by }) }, houseId);
export const twoHomesDxfUrl = (houseId: string, candId: string) => `${API_BASE}/api/v1/house/${houseId}/compare/${candId}/dxf`;

/** Rule results, review records, per-discipline evidence and what exports may claim (PR 3 / PR 5). */
export interface DisciplineEvidence { level: 'concept' | 'calculated' | 'reviewed' | 'approved'; basis: string[]; assumed: string[]; pending: string[] }
export interface ChecksResponse {
  evaluation: { revision: number; rules_version: string; summary: Record<string, number> } | null;
  results: { rule: string; element: string; status: string; reason: string }[];
  evidence: Record<string, DisciplineEvidence>; claims: { approved: boolean; lines: string[] } | null;
}
export const getChecks = (houseId: string) => call<ChecksResponse>(`/api/v1/house/${houseId}/checks`, {}, houseId);
