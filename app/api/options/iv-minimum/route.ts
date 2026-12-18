import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// VOL SURFACE → SVI · LOWEST IV (backend analytics/svi_surface.py): one raw SVI fit per expiry
// on OTM quotes and the closed-form lowest-IV point of each. Up to 12 expiries, each a Yahoo
// chain + a CRR tree, so the first call of a symbol can take a while.
export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const symbol = searchParams.get("symbol");
  if (!symbol) {
    return NextResponse.json({ error: "symbol is required" }, { status: 400 });
  }
  const params = new URLSearchParams();
  for (const key of ["min_days", "max_days", "max_expiries", "range_pct", "include", "saved"]) {
    const value = searchParams.get(key);
    if (value) params.set(key, value);
  }
  try {
    const url = `${PYTHON_API}/api/options/${encodeURIComponent(symbol.toUpperCase())}/iv-minimum?${params}`;
    const res = await fetch(url, { signal: AbortSignal.timeout(120_000), cache: "no-store" });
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
