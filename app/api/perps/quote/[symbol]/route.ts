import { PYTHON_API } from "@/lib/constants";
import { NextResponse } from "next/server";

// One symbol's Polymarket perp (mark / index, funding, OI, long vs short) — backend/routers/perps.py
export async function GET(_req: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  try {
    const res = await fetch(`${PYTHON_API}/api/perps/quote/${encodeURIComponent(symbol)}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(20_000),
    });
    return NextResponse.json(await res.json(), { status: res.status });
  } catch {
    return NextResponse.json({ error: "backend unavailable" }, { status: 503 });
  }
}
