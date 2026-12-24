import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  // A cold pull is ~20 FRED series plus two Yahoo histories.
  return backendProxy(request, "/api/cycle", { timeoutMs: 90_000, etag: true });
}
