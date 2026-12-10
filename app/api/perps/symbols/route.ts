import { PYTHON_API } from "@/lib/constants";
import { NextResponse } from "next/server";

// Yahoo symbols that have a Polymarket perp — backend/routers/perps.py
export async function GET() {
  try {
    const res = await fetch(`${PYTHON_API}/api/perps/symbols`, {
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
    return NextResponse.json(await res.json(), { status: res.status });
  } catch {
    return NextResponse.json({ error: "backend unavailable" }, { status: 503 });
  }
}
