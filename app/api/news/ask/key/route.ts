import { backendProxy } from "@/lib/backend-proxy";
import { type NextRequest, NextResponse } from "next/server";

import { allowedHosts, crossSiteReason } from "@/lib/ask-proxy";

export const dynamic = "force-dynamic";

// POST /api/news/ask/key { provider, api_key?, base_url? } — write-only: the key
// goes to backend/.env and is never sent back or logged here. Only this app's
// own page may call it: whoever sets the key or the address decides where every
// later question is sent.
export function POST(req: NextRequest) {
  const refusal = crossSiteReason(req.headers, allowedHosts(process.env.DEV_ORIGINS));
  if (refusal) return NextResponse.json({ error: refusal.error }, { status: refusal.status });
  return backendProxy(req, "/api/news/ask/key", { body: true, timeoutMs: 10_000 });
}
