import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';
import { api } from '../api/client';
import { server } from '../mocks/server';
import { accessToken, initAuth, signInNeeded } from './auth';

const IDP = 'https://idp.test';

function idp(onToken: (body: URLSearchParams) => void = () => {}) {
  server.use(
    http.get('*/api/v1/auth/config', () =>
      HttpResponse.json({ enabled: true, issuer: IDP, client_id: 'web', scope: 'openid' }),
    ),
    http.get(`${IDP}/.well-known/openid-configuration`, () =>
      HttpResponse.json({
        authorization_endpoint: `${IDP}/authorize`,
        token_endpoint: `${IDP}/token`,
      }),
    ),
    http.post(`${IDP}/token`, async ({ request }) => {
      onToken(new URLSearchParams(await request.text()));
      return HttpResponse.json({ access_token: 'tok-1', expires_in: 600 });
    }),
  );
}

afterEach(() => {
  sessionStorage.clear();
  history.replaceState(null, '', '/');
});

describe('sign-on (PKCE)', () => {
  it('does nothing when sign-on is off', async () => {
    expect(await initAuth()).toBe(true);
    expect(accessToken()).toBeNull();
  });

  it('shows the landing page without signing in, and signs in for the app behind it', async () => {
    idp();
    expect(await initAuth()).toBe(true);
    expect(sessionStorage.getItem('sensorsense.pkce')).toBeNull();
    expect(signInNeeded()).toBe(true);
    history.replaceState(null, '', '/assets');
    expect(await initAuth()).toBe(false);
  });

  it('starts sign-in with a PKCE verifier, then exchanges the code and sends the token', async () => {
    let sent: URLSearchParams | null = null;
    idp((b) => (sent = b));
    history.replaceState(null, '', '/assets/alpine-dam');
    expect(await initAuth()).toBe(false); // redirecting to the identity provider
    const pending = JSON.parse(sessionStorage.getItem('sensorsense.pkce')!) as {
      verifier: string;
      state: string;
      back: string;
    };
    expect(pending.back).toBe('/assets/alpine-dam');

    history.replaceState(null, '', `/auth/callback?code=abc&state=${pending.state}`);
    expect(await initAuth()).toBe(true);
    expect(sent!.get('code_verifier')).toBe(pending.verifier);
    expect(sent!.get('code')).toBe('abc');
    expect(accessToken()).toBe('tok-1');
    expect(location.pathname).toBe('/assets/alpine-dam');

    let auth: string | null = null;
    server.use(
      http.get('*/api/v1/asset-types', ({ request }) => {
        auth = request.headers.get('authorization');
        return HttpResponse.json([]);
      }),
    );
    await api.GET('/api/v1/asset-types');
    expect(auth).toBe('Bearer tok-1');
  });

  it('rejects a callback whose state does not match', async () => {
    idp();
    sessionStorage.setItem(
      'sensorsense.pkce',
      JSON.stringify({ verifier: 'v', state: 'expected', back: '/' }),
    );
    history.replaceState(null, '', '/auth/callback?code=abc&state=forged');
    await expect(initAuth()).rejects.toThrow(/state mismatch/);
    expect(accessToken()).toBeNull();
  });
});
