import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// GET /api/polymarket          → /api/polymarket/board (themes · movers, every outcome)
// GET /api/polymarket?force=1  → /api/polymarket/board?force=true (pull Gamma now)
// GET /api/polymarket?q=X      → /api/polymarket/search?q=X (Gamma /public-search)
// The legacy keyword signals (/signals, /mcp) are not proxied: they only see
// the ~2,100 oldest markets (see backend/routers/polymarket.py).
export async function GET(req: NextRequest) {
  const { searchParams } = req.nextUrl;
  const q = searchParams.get("q");

  const path = q
    ? `/api/polymarket/search?q=${encodeURIComponent(q)}`
    : `/api/polymarket/board${searchParams.get("force") ? "?force=true" : ""}`;

  try {
    const res = await fetch(`${PYTHON_API}${path}`, {
      signal: AbortSignal.timeout(30_000),
      cache: "no-store",
    });
    if (!res.ok) {
      const text = await res.text().catch(() => "");
      return NextResponse.json(
        { error: `Backend ${res.status}`, detail: text },
        { status: res.status },
      );
    }
    return NextResponse.json(await res.json());
  } catch (err) {
    return NextResponse.json({ error: String(err) }, { status: 502 });
  }
}

// POST /api/polymarket → pull the board from Gamma now
export async function POST() {
  try {
    const res = await fetch(`${PYTHON_API}/api/polymarket/board?force=true`, {
      signal: AbortSignal.timeout(60_000),
    });
    if (!res.ok) {
      const text = await res.text().catch(() => "");
      return NextResponse.json(
        { error: `Backend ${res.status}`, detail: text },
        { status: res.status },
      );
    }
    return NextResponse.json(await res.json());
  } catch (err) {
    return NextResponse.json({ error: String(err) }, { status: 502 });
  }
}

// DELETE /api/polymarket → clear cache
export async function DELETE() {
  try {
    const res = await fetch(`${PYTHON_API}/api/polymarket/cache`, {
      method: "DELETE",
      signal: AbortSignal.timeout(5_000),
    });
    return NextResponse.json(await res.json());
  } catch (err) {
    return NextResponse.json({ error: String(err) }, { status: 502 });
  }
}
