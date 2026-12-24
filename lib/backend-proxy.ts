/**
 * The one way a route under `app/api/**` passes a request on to the Python backend.
 *
 * Why it exists (2026-12-21): 340 handlers had written the same dozen lines in
 * 179 different ways, and the differences were the bugs — a plain-text 500 read
 * as "Backend unavailable", a 422 whose reason became "Error: Backend 422", a
 * timed-out write reported as if nothing had been sent, a backend that is down
 * crashing the route. Here each of those has one answer:
 *
 *   backend answered JSON      → its status and body; a refusal also gets the reason as `error`
 *   backend answered not JSON  → its status (502 for a 2xx), `{ error, detail }`
 *   no connection              → 503
 *   no answer in time          → 504; a write is told that it may have been saved
 *
 * Failures of our own carry the same sentence as `error` and `detail`, since
 * readers look for either. `lib/__tests__/backend-proxy.test.ts` also fails on a route that
 * calls `fetch` by hand without a timeout or a catch.
 *
 * No Next import, so it runs under `node --test`.
 */
import { backendError } from "./ask-proxy.ts";
import { PYTHON_API } from "./constants.ts";
import { etagResponse } from "./etag.ts";
import { ledgerHeaders } from "./ledger-proxy.ts";

export interface BackendOptions {
  /** How long to wait for the whole answer. Default 15 s. */
  timeoutMs?: number;
  /** Default: the method of the request. */
  method?: string;
  /** Send the request's body on as JSON; `"or-empty"` sends `{}` when there is none. */
  body?: boolean | "or-empty";
  /** Pass on the reason for a write into a closed period (`lib/ledger-proxy.ts`). */
  ledger?: boolean;
  /** Tag a 200 for conditional GET (`lib/etag.ts`): for polled routes. */
  etag?: boolean;
  /** Let Next keep the answer this many seconds. Default: never kept. */
  revalidate?: number;
}

const DEFAULT_TIMEOUT_MS = 15_000;
const READS = new Set(["GET", "HEAD"]);

/** The query string of a request, `?` included; empty when it has none. */
export function queryOf(req: Request): string {
  const qs = new URL(req.url).searchParams.toString();
  return qs ? `?${qs}` : "";
}

/** `/a/b` for a catch-all route's segments, each encoded; null when one would climb out (`..`). */
export function subPath(segments: string[] | undefined): string | null {
  if (!segments?.length) return "";
  if (segments.some((s) => s === "." || s === "..")) return null;
  return `/${segments.map(encodeURIComponent).join("/")}`;
}

function failure(status: number, message: string): Response {
  return Response.json(
    { error: message, detail: message },
    { status, headers: { "Cache-Control": "no-store" } }
  );
}

/**
 * FastAPI says why in `detail`; half the panels read `error`. A refusal goes out
 * with both, `detail` as it came (a form may need its fields).
 */
function withReason(text: string, status: number): string {
  try {
    const body: unknown = JSON.parse(text);
    if (body && typeof body === "object" && !Array.isArray(body) && !("error" in body)) {
      return JSON.stringify({ ...body, error: backendError(text, status) });
    }
  } catch {
    /* said to be JSON and is not: pass it on as it is */
  }
  return text;
}

function noAnswer(err: unknown, method: string, path: string, timeoutMs: number): Response {
  const name = (err as { name?: string } | null)?.name;
  const where = `${method} ${path.split("?")[0]}`;
  if (name === "TimeoutError" || name === "AbortError") {
    console.error(`[proxy] ${where}: no answer in ${timeoutMs / 1000}s`);
    const late = `Backend did not answer within ${timeoutMs / 1000}s`;
    return failure(
      504,
      READS.has(method)
        ? late
        : `${late} — the change may already be saved, check before sending it again`
    );
  }
  console.error(`[proxy] ${where}:`, err);
  return failure(503, "Backend unavailable");
}

/**
 * Pass `req` on to `path` of the backend (query string included when wanted:
 * `/api/x${queryOf(req)}`) and answer with what it said.
 */
export async function backendProxy(
  req: Request,
  path: string,
  opts: BackendOptions = {}
): Promise<Response> {
  // Next answers HEAD with the GET handler; the backend has no HEAD routes.
  const method = opts.method ?? (req.method === "HEAD" ? "GET" : req.method);
  const timeoutMs = opts.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  try {
    const headers: Record<string, string> = opts.ledger ? ledgerHeaders(req) : {};
    let body: string | undefined;
    if (opts.body) {
      body = (await req.text()) || (opts.body === "or-empty" ? "{}" : undefined);
      if (body) headers["Content-Type"] = "application/json";
    }
    const init: RequestInit & { next?: { revalidate: number } } = {
      method,
      headers,
      body,
      signal: AbortSignal.timeout(timeoutMs),
    };
    if (opts.revalidate) init.next = { revalidate: opts.revalidate };
    else init.cache = "no-store";

    const res = await fetch(`${PYTHON_API}${path}`, init);
    const text = await res.text();
    if (res.status === 204) return new Response(null, { status: 204 });
    if (!(res.headers.get("content-type") ?? "").includes("json")) {
      console.error(`[proxy] ${method} ${path.split("?")[0]}: HTTP ${res.status}, not JSON`);
      return failure(res.ok ? 502 : res.status, `Backend error (HTTP ${res.status})`);
    }
    if (opts.etag && res.status === 200) return etagResponse(req, text);
    const out = new Headers({ "Content-Type": "application/json" });
    const retryAfter = res.headers.get("retry-after");
    if (retryAfter) out.set("Retry-After", retryAfter);
    return new Response(res.ok ? text : withReason(text, res.status), {
      status: res.status,
      headers: out,
    });
  } catch (err) {
    return noAnswer(err, method, path, timeoutMs);
  }
}

type CatchAll = { params: Promise<{ path?: string[] }> };

/**
 * A handler for `[[...path]]`: everything under `base`, with its query and, on
 * a write, its body (some writes carry none). `timeoutMs` may depend on the path.
 *
 *   const proxy = backendCatchAll("/api/v2/questions", { timeoutMs: 30_000 });
 *   export { proxy as GET, proxy as POST };
 */
export function backendCatchAll(
  base: string,
  opts: Omit<BackendOptions, "timeoutMs" | "body" | "method"> & {
    timeoutMs?: number | ((path: string[], method: string) => number);
  } = {}
) {
  return async (req: Request, { params }: CatchAll): Promise<Response> => {
    const { path } = await params;
    const sub = subPath(path);
    if (sub === null) return failure(404, "not found");
    const { timeoutMs, ...rest } = opts;
    return backendProxy(req, `${base}${sub}${queryOf(req)}`, {
      ...rest,
      timeoutMs: typeof timeoutMs === "function" ? timeoutMs(path ?? [], req.method) : timeoutMs,
      body: !READS.has(req.method),
    });
  };
}
