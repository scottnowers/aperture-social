// Server only: how this service reaches the API (apps/api).
//
// The API admits one caller, this service, by Cloud Run IAM. It learns who the
// person is from the signed header IAP put on their request, which is passed
// through untouched and verified again there. Nothing else from the browser's
// request is forwarded unless it is listed here.

const API_URL = (process.env.API_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const IAP_HEADER = 'x-goog-iap-jwt-assertion';
const METADATA =
  'http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity';

let cached: { token: string; expires: number } | null = null;

/** This service's identity token for the API, from the metadata server. */
async function identityToken(): Promise<string | null> {
  // Local development: the API runs unprotected on this machine.
  if (!process.env.K_SERVICE) return null;
  const now = Date.now() / 1000;
  if (cached && cached.expires - 300 > now) return cached.token;
  const res = await fetch(`${METADATA}?audience=${encodeURIComponent(API_URL)}`, {
    headers: { 'Metadata-Flavor': 'Google' },
    cache: 'no-store',
  });
  if (!res.ok) throw new Error(`Could not get an identity token (${res.status})`);
  const token = (await res.text()).trim();
  const claims = JSON.parse(Buffer.from(token.split('.')[1], 'base64url').toString());
  cached = { token, expires: Number(claims.exp) };
  return token;
}

// Google's front end drops x-goog-iap-* headers on the way to a service that
// IAP is not on, so the assertion travels under a name of our own.
const FORWARDED_HEADER = 'x-iap-assertion';
const FORWARD_REQUEST = ['x-requested-with', 'content-type', 'accept'];
const FORWARD_RESPONSE = ['content-type', 'location', 'cache-control', 'x-content-type-options'];

export type Incoming = { get(name: string): string | null };

/** Call the API as this service, on behalf of the person who made `incoming`. */
export async function backend(
  path: string,
  incoming: Incoming,
  init: { method?: string; body?: BodyInit | null } = {},
): Promise<Response> {
  const headers = new Headers();
  for (const name of FORWARD_REQUEST) {
    const value = incoming.get(name);
    if (value) headers.set(name, value);
  }
  const assertion = incoming.get(IAP_HEADER);
  if (assertion) headers.set(FORWARDED_HEADER, assertion);
  const token = await identityToken();
  if (token) headers.set('authorization', `Bearer ${token}`);
  return fetch(`${API_URL}${path}`, {
    method: init.method || 'GET',
    headers,
    body: init.body ?? undefined,
    // A redirect (an account connection returning) belongs to the browser.
    redirect: 'manual',
    cache: 'no-store',
    // Needed to stream an upload through without buffering it.
    ...(init.body ? { duplex: 'half' } : {}),
  } as RequestInit);
}

/** Pass a browser request to the same path on the API and return its answer. */
export async function proxy(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const hasBody = !['GET', 'HEAD'].includes(request.method);
  let res: Response;
  try {
    res = await backend(url.pathname + url.search, request.headers, {
      method: request.method,
      body: hasBody ? request.body : null,
    });
  } catch {
    return Response.json({ detail: 'The service could not be reached. Try again.' }, { status: 502 });
  }
  const headers = new Headers();
  for (const name of FORWARD_RESPONSE) {
    const value = res.headers.get(name);
    if (value) headers.set(name, value);
  }
  return new Response(res.body, { status: res.status, headers });
}

/** Read JSON from the API while rendering a page. Null if it cannot be had. */
export async function load<T>(path: string, incoming: Incoming): Promise<T | null> {
  try {
    const res = await backend(path, incoming);
    return res.ok ? ((await res.json()) as T) : null;
  } catch {
    return null;
  }
}
