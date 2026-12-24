import { backendProxy } from "@/lib/backend-proxy";
import type { NextRequest } from "next/server";

// One option fill from PORT → ENTRY (backend option_fills.py). `dry_run: true`
// previews the lot matches and realized P&L without writing.
export function POST(req: NextRequest) {
  return backendProxy(req, "/api/options/fills", { ledger: true, body: true, timeoutMs: 30_000 });
}
