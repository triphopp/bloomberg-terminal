import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// OPT → 0DTE · 30–45D (backend analytics/dte_buckets.py). Reads the same OI snapshot as
// GEX, which a capture may fill from up to a dozen Yahoo expiries (US hours only).
export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  if (!symbol) {
    return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  }
  const params = new URLSearchParams();
  const saved = searchParams.get("saved");
  if (saved) params.set("saved", saved);
  if (searchParams.get("refresh") === "1") params.set("refresh", "true");
  try {
    const url = `${PYTHON_API}/api/options/${encodeURIComponent(symbol.toUpperCase())}/dte-buckets?${params}`;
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
