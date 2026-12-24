import { backendProxy } from "@/lib/backend-proxy";
// Own file: POST /dividends/check would otherwise hit [id]/route.ts (PUT/DELETE
// only) and 405 — Next routes one file per path (gotchas: cash/transfer).
export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/dividends/check", { body: true, timeoutMs: 15_000 });
}
