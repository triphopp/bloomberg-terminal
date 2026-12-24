import { type NextRequest, NextResponse } from "next/server";

import { PYTHON_API } from "@/lib/constants";

// /api/rs/* — RS Rating (backend routers/rs_rating.py): nightly files, read only,
// except POST /api/rs/run which starts the latest session's computation.
//   GET list · industries · status · symbol/<SYM>      POST run      ?market=US|TH
const GETS = new Set(["list", "industries", "status"]);
const SYMBOL = /^[A-Za-z0-9.^=&-]{1,15}$/; // & as in L&E.BK

function target(path: string[]): string | null {
  if (path.length === 1 && GETS.has(path[0])) return path[0];
  if (path.length === 2 && path[0] === "symbol" && SYMBOL.test(path[1])) {
    return `symbol/${encodeURIComponent(path[1])}`;
  }
  return null;
}

async function forward(url: string, init: RequestInit): Promise<NextResponse> {
  try {
    const res = await fetch(url, {
      ...init,
      cache: "no-store",
      signal: AbortSignal.timeout(20_000),
    });
    const body = await res.json().catch(() => ({}));
    return NextResponse.json(body, { status: res.status });
  } catch (err) {
    console.error("[rs]", err);
    return NextResponse.json({ error: "RS backend unavailable" }, { status: 503 });
  }
}

export async function GET(req: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const t = target((await params).path);
  if (!t) return NextResponse.json({ error: "not found" }, { status: 404 });
  const qs = req.nextUrl.searchParams.toString();
  return forward(`${PYTHON_API}/api/rs/${t}${qs ? `?${qs}` : ""}`, {});
}

export async function POST(req: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  const { path } = await params;
  if (path.length !== 1 || path[0] !== "run") {
    return NextResponse.json({ error: "not found" }, { status: 404 });
  }
  const market = req.nextUrl.searchParams.get("market") === "TH" ? "TH" : "US";
  return forward(`${PYTHON_API}/api/rs/run?market=${market}`, { method: "POST" });
}
