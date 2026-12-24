import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  // Preview fetches a full history batch for every scope symbol — same
  // budget as the watchlist signals scan.
  return backendProxy(req, "/api/alerts/rules/preview", { body: true, timeoutMs: 45_000 });
}
