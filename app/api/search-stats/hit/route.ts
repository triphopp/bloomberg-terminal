import { backendProxy } from "@/lib/backend-proxy";

/** Count one search → symbol open (MKT left panel FREQ tab). Fire-and-forget. */
export function POST(req: Request) {
  return backendProxy(req, "/api/search-stats/hit", { body: true, timeoutMs: 5_000 });
}
