import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// OPT → GEX. The backend may read up to 12 expiries from Yahoo on a capture
// (US hours only), so the timeout is the surface's.
export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  if (!symbol) {
    return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  }
  const params = new URLSearchParams();
  const maxDte = searchParams.get("maxDte");
  if (maxDte) params.set("maxDte", maxDte);
  const sign = searchParams.get("sign");
  if (sign === "flow" || sign === "convention") params.set("sign", sign);
  if (searchParams.get("cells") === "1") params.set("cells", "true");
  const saved = searchParams.get("saved");
  if (saved) params.set("saved", saved);
  if (searchParams.get("refresh") === "1") params.set("refresh", "true");
  try {
    const url = `${PYTHON_API}/api/options/${encodeURIComponent(symbol.toUpperCase())}/gex?${params}`;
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
