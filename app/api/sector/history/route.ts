import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const days = searchParams.get("days") || "60";
  return backendProxy(request, `/api/sector/history?days=${days}`, { timeoutMs: 15_000 });
}
