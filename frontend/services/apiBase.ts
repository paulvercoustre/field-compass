/**
 * API base URL, shared by every API client.
 *
 * VITE_API_URL is the API's ORIGIN (e.g. https://api.example.org). Request
 * paths already carry the /api prefix, so an empty value means "same origin",
 * which is what the bundled Caddy proxy serves.
 *
 * A value of "/api" is a path prefix, not an origin: older deploy docs
 * recommended it, and combined with the /api already in every request path it
 * produced /api/api/... and a 404 on every call. Strip a trailing /api so
 * those existing deployments keep working without editing their .env.
 */
const configured = (import.meta.env.VITE_API_URL ?? '')
  .trim()
  .replace(/\/api\/?$/, '')
  .replace(/\/$/, '');

export const API_BASE_URL = configured || (import.meta.env.DEV ? 'http://localhost:8000' : '');

/** Where the signed-in session's token is kept. */
export const TOKEN_KEY = 'field_compass_token';

/**
 * Asked when a signed-in request comes back 401: resolves true once the
 * person has signed in again (the request is then retried), false if they
 * chose to sign out. Set by the AuthProvider.
 */
type ReauthHandler = () => Promise<boolean>;
let reauthHandler: ReauthHandler | null = null;
let pendingReauth: Promise<boolean> | null = null;

export const setReauthHandler = (handler: ReauthHandler | null) => {
  reauthHandler = handler;
};

/** fetch(), with a failed connection said in words, not as the browser's "Failed to fetch". */
export const send = async (input: string, init?: RequestInit): Promise<Response> => {
  try {
    return await fetch(input, init);
  } catch (error) {
    // Called off on purpose: not a failure.
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    console.error(error);
    throw new Error('Field Compass can’t be reached. Check your connection, then try again.');
  }
};

/** What to say when the server failed without a reason of its own. */
const SERVER_FAILED = 'Something went wrong in Field Compass. Try again in a minute.';
// backend/main.py answers an unhandled error with this, which explains nothing.
const NO_REASON = 'Internal server error';

/**
 * fetch() for every API client. When a session expires, a request that was
 * sent signed in gets a 401: rather than losing the page (and whatever was
 * typed on it), this asks the person to sign in again over the page, then
 * retries the request with the new token. Requests that fail together share
 * one sign-in. A request sent without a token (signing in, registering) is
 * returned as it is, so a wrong password stays an ordinary error.
 */
export const apiFetch = async (input: string, init: RequestInit = {}): Promise<Response> => {
  const response = await send(input, init);
  const headers = new Headers(init.headers);
  if (response.status !== 401 || !headers.has('Authorization') || !reauthHandler) return response;

  pendingReauth ??= reauthHandler().finally(() => {
    pendingReauth = null;
  });
  if (!(await pendingReauth)) return response;

  const token = localStorage.getItem(TOKEN_KEY);
  if (!token) return response;
  headers.set('Authorization', `Bearer ${token}`);
  return send(input, { ...init, headers });
};

/** An API error that keeps the status and body: a 409 from a pull carries the run under way. */
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public body: any
  ) {
    super(message);
  }
}

/** The JSON and Authorization headers every signed-in request sends. */
export const authHeaders = (): Record<string, string> => {
  const token = localStorage.getItem(TOKEN_KEY);
  return {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
};

/**
 * A request to the API, through apiFetch (so an expired session can sign in
 * again and retry). Resolves with the parsed JSON body, or undefined for an
 * empty one (204). Rejects with ApiError carrying the server's `detail`.
 */
export const request = async <T>(path: string, init: RequestInit = {}): Promise<T> => {
  const response = await apiFetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: { ...authHeaders(), ...(init.headers as Record<string, string> | undefined) },
  });
  const text = await response.text();
  let body: any;
  try {
    body = text ? JSON.parse(text) : undefined;
  } catch {
    body = undefined;
  }
  if (!response.ok) {
    const reason = typeof body?.detail === 'string' && body.detail !== NO_REASON ? body.detail : undefined;
    const message = reason ?? (response.status >= 500 ? SERVER_FAILED : response.statusText || 'Request failed');
    // Without a reason the body has no `detail` text, so orMessage uses its own words.
    throw new ApiError(
      message,
      response.status,
      body?.detail === NO_REASON ? { ...body, detail: undefined } : (body ?? {})
    );
  }
  return body as T;
};

/**
 * The server's own `detail` when it gave one, otherwise `message`: for calls
 * whose failures need wording a bare status text would not supply.
 */
export const orMessage = async <T>(pending: Promise<T>, message: string): Promise<T> => {
  try {
    return await pending;
  } catch (error) {
    if (error instanceof ApiError && typeof error.body?.detail !== 'string') {
      throw new ApiError(message, error.status, error.body);
    }
    throw error;
  }
};
