import type { components } from '../api/schema';

/**
 * v0.8 sign-on: OIDC authorization code flow with PKCE against the issuer the backend names
 * (GET /api/v1/auth/config). The access token lives in sessionStorage for this tab only.
 * shortcut: no refresh token; an expired token sends the user through sign-in again
 * (queued field data survives in IndexedDB). Add silent refresh if sessions must be long.
 */
type AuthConfig = components['schemas']['AuthConfig'];

const TOKEN = 'sensorsense.token';
const PENDING = 'sensorsense.pkce';
const CALLBACK = '/auth/callback';
let config: AuthConfig | null = null;

export function accessToken(): string | null {
  try {
    const s = JSON.parse(sessionStorage.getItem(TOKEN) ?? 'null') as {
      token: string;
      expiresAt: number;
    } | null;
    return s && s.expiresAt > Date.now() + 30_000 ? s.token : null;
  } catch {
    return null;
  }
}

function b64url(bytes: Uint8Array): string {
  return btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '');
}

const random = () => b64url(crypto.getRandomValues(new Uint8Array(32)));

async function endpoints(issuer: string) {
  const r = await fetch(`${issuer}/.well-known/openid-configuration`);
  if (!r.ok) throw new Error(`Sign-in unavailable: identity provider answered ${r.status}`);
  return (await r.json()) as { authorization_endpoint: string; token_endpoint: string };
}

async function signIn(cfg: AuthConfig): Promise<void> {
  const { authorization_endpoint } = await endpoints(cfg.issuer!);
  const verifier = random();
  const state = random();
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  sessionStorage.setItem(
    PENDING,
    JSON.stringify({ verifier, state, back: location.pathname + location.search }),
  );
  const url = new URL(authorization_endpoint);
  url.search = new URLSearchParams({
    response_type: 'code',
    client_id: cfg.client_id!,
    redirect_uri: location.origin + CALLBACK,
    scope: cfg.scope ?? 'openid profile email',
    state,
    code_challenge: b64url(new Uint8Array(digest)),
    code_challenge_method: 'S256',
  }).toString();
  location.assign(url.toString());
}

async function completeSignIn(cfg: AuthConfig): Promise<void> {
  const q = new URLSearchParams(location.search);
  const pending = JSON.parse(sessionStorage.getItem(PENDING) ?? 'null') as {
    verifier: string;
    state: string;
    back: string;
  } | null;
  sessionStorage.removeItem(PENDING);
  const code = q.get('code');
  if (q.get('error'))
    throw new Error(`Sign-in refused: ${q.get('error_description') ?? q.get('error')}`);
  if (!pending || !code || q.get('state') !== pending.state)
    throw new Error('Sign-in failed: state mismatch');
  const { token_endpoint } = await endpoints(cfg.issuer!);
  const res = await fetch(token_endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      grant_type: 'authorization_code',
      code,
      redirect_uri: location.origin + CALLBACK,
      client_id: cfg.client_id!,
      code_verifier: pending.verifier,
    }),
  });
  if (!res.ok) throw new Error(`Sign-in failed: token endpoint answered ${res.status}`);
  const t = (await res.json()) as { access_token: string; expires_in?: number };
  sessionStorage.setItem(
    TOKEN,
    JSON.stringify({ token: t.access_token, expiresAt: Date.now() + (t.expires_in ?? 300) * 1000 }),
  );
  history.replaceState(null, '', pending.back || '/');
}

/** True when the app may render; false while the browser is redirecting to sign in. */
export async function initAuth(): Promise<boolean> {
  const r = await fetch('/api/v1/auth/config').catch(() => null);
  if (!r?.ok) return true; // backend unreachable: let the app show its own errors
  config = (await r.json()) as AuthConfig;
  if (!config.enabled) return true;
  if (location.pathname === CALLBACK) {
    await completeSignIn(config);
    return true;
  }
  if (accessToken()) return true;
  if (location.pathname === '/') return true; // public landing page; the app's first 401 signs in
  await signIn(config);
  return false;
}

/** Sign-on is on and this tab has no valid token: any API call would redirect to sign in. */
export const signInNeeded = () => !!config?.enabled && !accessToken();

/** The API answered 401: the token expired or was revoked; sign in again. */
export function onUnauthorized() {
  if (!config?.enabled) return;
  sessionStorage.removeItem(TOKEN);
  void signIn(config);
}

export function authHeaders(): Record<string, string> {
  const t = accessToken();
  return t ? { Authorization: `Bearer ${t}` } : {};
}

/** Plain download links cannot send the token: fetch the file instead when signed in. */
export function downloadWithAuth(e: {
  currentTarget: HTMLAnchorElement;
  preventDefault(): void;
}): Promise<void> | undefined {
  if (!accessToken()) return undefined;
  e.preventDefault();
  return fetch(e.currentTarget.href, { headers: authHeaders() }).then(async (r) => {
    if (!r.ok) throw new Error(`Download failed (${r.status})`);
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement('a');
    a.href = url;
    a.download = '';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  });
}
