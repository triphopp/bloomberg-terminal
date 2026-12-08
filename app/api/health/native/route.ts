import { NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// GET /api/health/native — which Rust kernels the backend runs, and which fell
// back to numpy (backend/native_ext.py report()).
export async function GET() {
  try {
    const res = await fetch(`${PYTHON_API}/api/health/native`, {
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    });
    const body = await res.json().catch(() => ({}));
    return NextResponse.json(body, { status: res.status });
  } catch (err) {
    console.error("[health/native]", err);
    return NextResponse.json({ error: "Backend unavailable" }, { status: 503 });
  }
}
