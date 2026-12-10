import { NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

export const dynamic = "force-dynamic";

/**
 * SSE pass-through for one Polymarket perp (backend `routers/perps.py`,
 * `/api/perps/stream/{symbol}?book=&trades=`): events tick · book · trades · state.
 *
 * `request.signal` goes to the upstream fetch so a closed page closes the backend
 * stream too — that is what lets the backend drop its subscription to the venue.
 */
export async function GET(request: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  const { searchParams } = new URL(request.url);
  const qs = new URLSearchParams();
  for (const k of ["book", "trades"]) {
    const v = searchParams.get(k);
    if (v) qs.set(k, v);
  }
  try {
    const res = await fetch(`${PYTHON_API}/api/perps/stream/${encodeURIComponent(symbol)}?${qs}`, {
      signal: request.signal,
      cache: "no-store",
    });
    if (!res.ok || !res.body) {
      const body = await res.json().catch(() => ({}));
      return NextResponse.json(body, { status: res.status });
    }
    return new Response(res.body, {
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
      },
    });
  } catch {
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}
