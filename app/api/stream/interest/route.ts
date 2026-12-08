import { PYTHON_API, STREAM_API } from "@/lib/constants";
import { NextResponse } from "next/server";

/**
 * Change what a quote-stream session watches (`POST /api/stream/interest` on
 * the `ceres-stream` sidecar, else on the backend's `routers/stream.py`).
 * Status passes through: 404 = unknown or expired session, and the client
 * reopens its stream.
 *
 * The session lives on whichever server holds the page's stream (see
 * ../quotes/route.ts). The sidecar is asked first; when it does not answer, or
 * does not know the session (the stream was opened on Python while the sidecar
 * was down), Python is asked.
 */
export async function POST(request: Request) {
  const body = await request.text();
  const post = (base: string) =>
    fetch(`${base}/api/stream/interest`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(5_000),
    });
  const pass = async (res: Response) =>
    NextResponse.json(await res.json().catch(() => ({})), { status: res.status });

  if (STREAM_API) {
    try {
      const res = await post(STREAM_API);
      if (res.status !== 404) return pass(res);
      await res.body?.cancel();
    } catch {
      /* not running: Python below */
    }
  }
  try {
    return pass(await post(PYTHON_API));
  } catch {
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}
