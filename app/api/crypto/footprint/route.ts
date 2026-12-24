import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const symbol = searchParams.get("symbol") ?? "BTC";
  const interval = searchParams.get("interval") ?? "5m";
  const limit = searchParams.get("limit") ?? "20";
  const buckets = searchParams.get("buckets") ?? "12";
  return backendProxy(
    request,
    `/api/crypto/footprint/${encodeURIComponent(symbol)}?interval=${interval}&limit=${limit}&buckets=${buckets}`,
    { timeoutMs: 30_000 }
  );
}
