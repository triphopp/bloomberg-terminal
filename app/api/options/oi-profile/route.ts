import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// MKT chart → OI strip (backend analytics/oi_profile.py): open interest per strike from the
// same snapshot as OPT → GEX. A read in US hours may take a capture (a dozen Yahoo expiries).
export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  if (!symbol) {
    return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  }
  const params = new URLSearchParams();
  const maxDte = searchParams.get("maxDte");
  if (maxDte) params.set("maxDte", maxDte);
  if (searchParams.get("refresh") === "1") params.set("refresh", "true");
  try {
    const url = `${PYTHON_API}/api/options/${encodeURIComponent(symbol.toUpperCase())}/oi-profile?${params}`;
    const res = await fetch(url, { signal: AbortSignal.timeout(90_000), cache: "no-store" });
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
