// Sign-in with Amazon Cognito: Managed Login (Google or an emailed code) with the authorization-code flow and PKCE.
// Tokens live in localStorage and refresh themselves.
const DOMAIN = process.env.NEXT_PUBLIC_COGNITO_DOMAIN ?? '';
const CLIENT = process.env.NEXT_PUBLIC_COGNITO_CLIENT_ID ?? '';
const KEY = 'nestora.auth';
const PENDING = 'nestora.auth.pending';

type Tokens = { access: string; refresh?: string; exp: number };

const b64url = (b: ArrayBuffer | Uint8Array) =>
  btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const redirectUri = () => `${window.location.origin}/auth/callback`;

function read(): Tokens | null {
  try { return JSON.parse(localStorage.getItem(KEY) || 'null'); } catch { return null; }
}

async function token(body: Record<string, string>): Promise<Tokens | null> {
  const r = await fetch(`https://${DOMAIN}/oauth2/token`, {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ client_id: CLIENT, ...body }),
  });
  if (!r.ok) return null;
  const j = await r.json();
  const t: Tokens = { access: j.access_token, refresh: j.refresh_token ?? body.refresh_token, exp: Date.now() + j.expires_in * 1000 };
  localStorage.setItem(KEY, JSON.stringify(t));
  return t;
}

/** The bearer token for the API, refreshed when under a minute is left; null when signed out or the session ended. */
export async function getAccessToken(): Promise<string | null> {
  const t = read();
  if (!t) return null;
  if (t.exp - Date.now() > 60_000) return t.access;
  const fresh = t.refresh ? await token({ grant_type: 'refresh_token', refresh_token: t.refresh }).catch(() => null) : null;
  if (!fresh) localStorage.removeItem(KEY);
  return fresh?.access ?? null;
}

export const hasSession = async () => !!(await getAccessToken());

/** Starts sign-in; `next` is the in-site address to come back to. 'email' opens Cognito's page (emailed code). */
export async function signIn(next: string, via: 'google' | 'email'): Promise<void> {
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(32)));
  const state = b64url(crypto.getRandomValues(new Uint8Array(16)));
  sessionStorage.setItem(PENDING, JSON.stringify({ verifier, state, next }));
  const q = new URLSearchParams({
    response_type: 'code', client_id: CLIENT, redirect_uri: redirectUri(), scope: 'openid email', state,
    code_challenge_method: 'S256', code_challenge: b64url(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))),
  });
  if (via === 'google') q.set('identity_provider', 'Google');
  window.location.assign(`https://${DOMAIN}/oauth2/authorize?${q}`);
}

/** On /auth/callback: trades the code for tokens; returns where to go next, or null if this browser didn't start it. */
export async function completeSignIn(params: URLSearchParams): Promise<string | null> {
  let p: { verifier?: string; state?: string; next?: string } = {};
  try { p = JSON.parse(sessionStorage.getItem(PENDING) || '{}'); } catch { /* none */ }
  sessionStorage.removeItem(PENDING);
  const code = params.get('code');
  if (!code || !p.verifier || params.get('state') !== p.state) return null;
  const t = await token({ grant_type: 'authorization_code', code, redirect_uri: redirectUri(), code_verifier: p.verifier });
  const next = p.next ?? '/';
  return t ? (next.startsWith('/') && !next.startsWith('//') ? next : '/') : null;
}
