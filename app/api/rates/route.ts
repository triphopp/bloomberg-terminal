import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  // Cold cache fans out 11 FRED calls plus a 1.2 MB MOF download
  return backendProxy(request, "/api/rates/curve", { timeoutMs: 45_000, etag: true });
}
