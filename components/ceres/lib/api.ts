/**
 * The one way a component reads or writes this app's own `/api/**` routes.
 *
 * Why it exists (2026-12-11): a refused request still has a JSON body — the Next
 * proxy answers `{ error: "Backend unavailable" }` with a 503 when the Python
 * backend is down, FastAPI answers `{ detail }` — and a bare
 * `fetch(url).then((r) => r.json())` handed that body to React Query as good
 * data. The query then counted as a success: it replaced the last good answer,
 * and a panel read the missing fields as their defaults (the TAIL ribbon showed
 * risk NORMAL while the backend was down; `useAlertRules` once crashed the whole
 * terminal on `.filter is not a function`). Through here a refused request is
 * a thrown `ApiError`, so React Query keeps the last good data and sets `error`.
 *
 * Use:
 *   queryFn: ({ signal }) => apiGet<T>(url, { signal })
 *   await apiSend("/api/x", "POST", body)          // throws ApiError on refusal
 *   readJson<T>(await fetch(url, init), url)        // when the fetch needs more options
 *   errorText(query.error)                          // the sentence to show
 *
 * `components/ceres/lib/__tests__/api.test.ts` fails on a new
 * `.then((r) => r.json())` or a local `getJson` copy under components/.
 */

/** A request this app's server refused, or answered with something that is not JSON. */
export class ApiError extends Error {
  /** HTTP status; 0 when the body could not be read as JSON. */
  readonly status: number;
  readonly url: string;
  /** The parsed body of the refusal, or null. */
  readonly body: unknown;

  constructor(url: string, status: number, body: unknown, message: string) {
    super(message);
    this.name = "ApiError";
    this.url = url;
    this.status = status;
    this.body = body;
  }

  /** A write the backend refused for missing fields answers `{ detail: { missing: [...] } }`. */
  get missing(): string[] | null {
    const detail = (this.body as { detail?: unknown } | null)?.detail;
    const missing = (detail as { missing?: unknown } | null)?.missing;
    return Array.isArray(missing) ? missing.map(String) : null;
  }
}

const MAX_MESSAGE = 300;

/** The sentence a refusal carries: FastAPI's `detail`, else the proxy's `error`, else the status. */
export function refusalMessage(body: unknown, status: number): string {
  const b = (body && typeof body === "object" ? body : {}) as { detail?: unknown; error?: unknown };
  let text: string | null = null;
  if (typeof b.detail === "string" && b.detail.trim()) text = b.detail;
  else if (b.detail && typeof b.detail === "object") {
    const msg = (b.detail as { message?: unknown }).message;
    text = typeof msg === "string" && msg.trim() ? msg : JSON.stringify(b.detail);
  } else if (typeof b.error === "string" && b.error.trim()) text = b.error;
  if (!text) return `HTTP ${status}`;
  return text.length > MAX_MESSAGE ? `${text.slice(0, MAX_MESSAGE)}…` : text;
}

async function bodyOf(res: Response): Promise<{ ok: true; value: unknown } | { ok: false }> {
  const text = await res.text();
  if (!text) return { ok: true, value: undefined };
  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}

/**
 * The JSON of a response, or an `ApiError` when the status is not 2xx or the
 * body is not JSON. An empty body (204) reads as `undefined`.
 */
export async function readJson<T>(res: Response, url: string = res.url): Promise<T> {
  const body = await bodyOf(res);
  if (!res.ok) {
    const value = body.ok ? body.value : null;
    throw new ApiError(url, res.status, value, refusalMessage(value, res.status));
  }
  if (!body.ok) throw new ApiError(url, 0, null, `Not JSON (HTTP ${res.status})`);
  return body.value as T;
}

export interface ApiInit {
  signal?: AbortSignal;
  cache?: RequestCache;
}

/**
 * GET a route of this app and read its JSON; throws `ApiError` on a refusal.
 * The second argument is React Query's `signal` or `{ signal, cache }`.
 */
export async function apiGet<T>(url: string, init?: ApiInit | AbortSignal): Promise<T> {
  const opts: ApiInit = init instanceof AbortSignal ? { signal: init } : (init ?? {});
  const res = await fetch(url, { signal: opts.signal, cache: opts.cache });
  return readJson<T>(res, url);
}

export type WriteMethod = "POST" | "PUT" | "PATCH" | "DELETE";

/** Send a JSON body (when given) and read the JSON answer; throws `ApiError` on a refusal. */
export async function apiSend<T = unknown>(
  url: string,
  method: WriteMethod,
  body?: unknown,
  init: ApiInit = {}
): Promise<T> {
  const res = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: init.signal,
    cache: init.cache,
  });
  return readJson<T>(res, url);
}

/**
 * React Query's `retry`: a refusal the server will repeat (4xx — not a US
 * listing, a missing field) is not asked again; a timeout, a rate limit, a 5xx
 * or a dropped connection is, up to `max` times.
 */
export function shouldRetry(max: number) {
  return (failureCount: number, error: unknown): boolean => {
    if (failureCount >= max) return false;
    if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
      return error.status === 408 || error.status === 429;
    }
    return true;
  };
}

/** What to show for a query's or a write's error; null when there is none. */
export function errorText(error: unknown): string | null {
  if (!error) return null;
  if (error instanceof Error) return error.message || error.name;
  return String(error);
}
