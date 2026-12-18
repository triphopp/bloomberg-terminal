import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// GET /api/news/research[?fresh=1] — answered from what the backend holds, never waits on a source.
export async function GET(req: NextRequest) {
  const fresh = req.nextUrl.searchParams.get("fresh") ? "?fresh=1" : "";
  try {
    const res = await fetch(`${PYTHON_API}/api/news/research${fresh}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
    return NextResponse.json(await res.json(), { status: res.status });
  } catch (err) {
    console.error("[news/research]", err);
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}
