import { backendProxy } from "@/lib/backend-proxy";
import { NextResponse } from "next/server";

const SECTIONS = new Set(["snapshot", "history", "basis", "factor", "portfolio", "status"]);

// GET /api/cot/snapshot?window= · /api/cot/history?code=&weeks= · /api/cot/basis · /api/cot/factor · /api/cot/portfolio · /api/cot/status
export async function GET(req: Request, { params }: { params: Promise<{ section: string }> }) {
  const { section } = await params;
  if (!SECTIONS.has(section)) {
    return NextResponse.json({ error: `Unknown section ${section}` }, { status: 404 });
  }
  // Answered from SQLite; the CFTC pull runs on a backend thread, never in-request.
  const qs = new URL(req.url).search;
  return backendProxy(req, `/api/cot/${encodeURIComponent(section)}${qs}`, { timeoutMs: 20_000 });
}
