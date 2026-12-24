import { backendProxy } from "@/lib/backend-proxy";
import { NextResponse } from "next/server";

import { PYTHON_API as API } from "@/lib/constants";

export async function GET() {
  try {
    const r = await fetch(`${API}/api/pins/assets`, {
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
    const d = await r.json();
    return NextResponse.json(d, { status: r.status });
  } catch (err) {
    console.error("[pins/assets GET]", err);
    return NextResponse.json({ assets: [], error: "Backend unavailable" }, { status: 503 });
  }
}

export function POST(req: Request) {
  return backendProxy(req, "/api/pins/assets", { body: true, timeoutMs: 10_000 });
}
