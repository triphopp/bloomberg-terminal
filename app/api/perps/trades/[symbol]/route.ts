import { PYTHON_API } from "@/lib/constants";
import { NextResponse } from "next/server";

// A perp's latest prints (≤100, newest first) — backend/routers/perps.py
export async function GET(_req: Request, { params }: { params: Promise<{ symbol: string }> }) {
  const { symbol } = await params;
  try {
    const res = await fetch(`${PYTHON_API}/api/perps/trades/${encodeURIComponent(symbol)}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
    return NextResponse.json(await res.json(), { status: res.status });
  } catch {
    return NextResponse.json({ error: "backend unavailable" }, { status: 503 });
  }
}
