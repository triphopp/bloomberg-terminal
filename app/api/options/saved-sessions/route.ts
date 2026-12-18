import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// The US sessions kept for a symbol (backend chain_store.py) and the state of the live check.
export async function GET(req: NextRequest) {
  const symbol = new URL(req.url).searchParams.get("symbol");
  if (!symbol) return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  try {
    const url = `${PYTHON_API}/api/options/${encodeURIComponent(symbol.toUpperCase())}/saved-sessions`;
    const res = await fetch(url, { signal: AbortSignal.timeout(15_000), cache: "no-store" });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (body as { detail?: unknown }).detail;
      return NextResponse.json(
        { error: typeof detail === "string" ? detail : `Backend ${res.status}` },
        { status: res.status }
      );
    }
    return NextResponse.json(body);
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}
