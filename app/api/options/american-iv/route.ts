import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

/** CRR American IV of one expiry's quoted contracts (backend `/api/options/{symbol}/american-iv`). */
export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  if (!symbol) return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  try {
    const url = new URL(
      `${PYTHON_API}/api/options/${encodeURIComponent(symbol.toUpperCase())}/american-iv`
    );
    for (const key of ["expiry", "steps", "saved"]) {
      const value = searchParams.get(key);
      if (value) url.searchParams.set(key, value);
    }
    const res = await fetch(url.toString(), {
      signal: AbortSignal.timeout(60_000),
      cache: "no-store",
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok)
      return NextResponse.json(
        { error: body.detail ?? `Backend ${res.status}` },
        { status: res.status }
      );
    return NextResponse.json(body);
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}
