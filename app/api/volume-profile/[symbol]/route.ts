import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// GET /api/volume-profile/<SYM>?day=YYYY-MM-DD — one session's volume profile
// (backend routers/volume_profile.py): MKT → STRUCTURE → DEPTH → VOL BY PRICE · DAY.
export async function GET(req: NextRequest, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  const qs = req.nextUrl.searchParams.toString();
  const url = `${PYTHON_API}/api/volume-profile/${encodeURIComponent(symbol)}${qs ? `?${qs}` : ""}`;
  try {
    const res = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(30_000) });
    const body = await res.json().catch(() => ({}));
    return NextResponse.json(body, { status: res.status });
  } catch (err) {
    console.error("[volume-profile]", err);
    return NextResponse.json(
      { status: "error", detail: "Volume profile backend unavailable or timed out" },
      { status: 503 }
    );
  }
}
