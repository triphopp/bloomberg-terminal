import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const benchmark = searchParams.get("benchmark") ?? "SPY";
  return backendProxy(
    request,
    `/api/portfolio/db/backtest?benchmark=${encodeURIComponent(benchmark)}`,
    { timeoutMs: 60_000 }
  );
}
