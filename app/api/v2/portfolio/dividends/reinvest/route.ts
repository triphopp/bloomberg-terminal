import { PYTHON_API as API } from "@/lib/constants";
import { type NextRequest, NextResponse } from "next/server";

// Reinvested dividends (backend/dividend_reinvest.py) — PORT → ANALYTICS → DIVIDEND GROWTH → REINVEST.
// Own folder: dividends/[id] has PUT/DELETE only.
export async function GET(req: NextRequest) {
  try {
    const qs = req.nextUrl.searchParams.toString();
    const r = await fetch(`${API}/api/v2/portfolio/dividends/reinvest${qs ? `?${qs}` : ""}`, {
      signal: AbortSignal.timeout(30_000),
    });
    const d = await r.json();
    return NextResponse.json(d, { status: r.status });
  } catch (err) {
    console.error("[v2/portfolio/dividends/reinvest GET]", err);
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}
