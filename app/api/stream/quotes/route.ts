import { NextResponse } from "next/server";

import { PYTHON_API, STREAM_API } from "@/lib/constants";

export const dynamic = "force-dynamic";

/** How long the sidecar gets to send its headers before Python is asked instead. */
const SIDECAR_HEADERS_MS = 3_000;

/**
 * SSE pass-through for live quotes.
 *
 * Served by the `ceres-stream` sidecar (backend/native/ceres_stream) when it
 * answers, else by the backend's own route (`routers/stream.py`) — the same
 * wire either way, so the client cannot tell. A session lives on whichever one
 * holds its stream; the interest route follows (see ../interest/route.ts).
 * `X-Stream-Engine` says which one this stream came from.
 *
 * `request.signal` goes to the upstream fetch so a closed browser tab closes
 * the upstream stream too — it releases its Yahoo subscriptions on
 * disconnect, and without this they would pile up until the socket timed out.
 */
export async function GET(request: Request) {
  // symbols / focus / mounted (priority tiers) and session pass through as sent.
  const { searchParams } = new URL(request.url);
  const qs = new URLSearchParams();
  for (const k of ["symbols", "focus", "mounted", "session"]) {
    const v = searchParams.get(k);
    if (v) qs.set(k, v);
  }

  let res: Response | null = null;
  let engine = "python";
  if (STREAM_API) {
    // Own controller: a timeout signal would also cut the stream later, so the
    // timer is cleared once the headers are in.
    const ctl = new AbortController();
    const onAbort = () => ctl.abort();
    request.signal.addEventListener("abort", onAbort);
    const timer = setTimeout(() => ctl.abort(), SIDECAR_HEADERS_MS);
    try {
      const r = await fetch(`${STREAM_API}/api/stream/quotes?${qs}`, {
        signal: ctl.signal,
        cache: "no-store",
      });
      if (r.ok && r.body) {
        res = r;
        engine = "rust";
      } else {
        await r.body?.cancel();
      }
    } catch {
      /* not running / not answering: Python below */
    } finally {
      clearTimeout(timer);
    }
    if (!res) request.signal.removeEventListener("abort", onAbort);
  }
  if (request.signal.aborted) return new Response(null, { status: 499 });

  if (!res) {
    try {
      res = await fetch(`${PYTHON_API}/api/stream/quotes?${qs}`, {
        signal: request.signal,
        cache: "no-store",
      });
    } catch {
      return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
    }
    if (!res.ok || !res.body) {
      return NextResponse.json({ error: `Backend ${res.status}` }, { status: res.status });
    }
  }
  return new Response(res.body, {
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
      "X-Stream-Engine": engine,
    },
  });
}
