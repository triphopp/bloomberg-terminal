import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// GET /api/orderflow/<SYM>/footprint|profile|dark, /api/orderflow/status — US order flow
// from SIP prints (backend routers/orderflow.py, sessions held by sip_prints.py).
// GET /api/orderflow/<SYM>/stream — the footprint pushed as it changes (SSE). `req.signal`
// goes upstream, so a closed chart gives its slot on the Alpaca stream back.
async function passStream(req: NextRequest, url: string) {
  try {
    const res = await fetch(url, { cache: "no-store", signal: req.signal });
    if (!res.ok || !res.body) {
      return NextResponse.json(await res.json().catch(() => ({})), { status: res.status });
    }
    return new Response(res.body, {
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
      },
    });
  } catch {
    return NextResponse.json({ error: "Order flow backend unavailable" }, { status: 503 });
  }
}

export async function GET(req: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  const qs = req.nextUrl.searchParams.toString();
  const url = `${PYTHON_API}/api/orderflow/${path.map(encodeURIComponent).join("/")}${qs ? `?${qs}` : ""}`;
  if (path[path.length - 1] === "stream") return passStream(req, url);
  try {
    const res = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(30_000) });
    const body = await res.json().catch(() => ({}));
    return NextResponse.json(body, { status: res.status });
  } catch (err) {
    console.error("[orderflow]", err);
    return NextResponse.json(
      { error: "Order flow backend unavailable or timed out" },
      { status: 503 }
    );
  }
}
