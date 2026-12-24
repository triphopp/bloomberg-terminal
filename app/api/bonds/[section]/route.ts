import { backendProxy } from "@/lib/backend-proxy";
import { NextResponse } from "next/server";

const SECTIONS = new Set(["overview", "supply", "issuance", "decomposition"]);

// GET /api/bonds/overview · /api/bonds/supply · /api/bonds/issuance · /api/bonds/decomposition
export async function GET(req: Request, { params }: { params: Promise<{ section: string }> }) {
  const { section } = await params;
  if (!SECTIONS.has(section)) {
    return NextResponse.json({ error: `Unknown section ${section}` }, { status: 404 });
  }
  // Cold overview fans out to 10 FRED series; supply adds fiscaldata + 4 more.
  return backendProxy(req, `/api/bonds/${encodeURIComponent(section)}`, {
    timeoutMs: 60_000,
    etag: true,
  });
}
