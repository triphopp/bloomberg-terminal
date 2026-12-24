import { backendProxy } from "@/lib/backend-proxy";
export function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const country = searchParams.get("country") ?? "th";
  return backendProxy(request, `/api/heatmap/intl-sectors?country=${encodeURIComponent(country)}`, {
    timeoutMs: 30_000,
  });
}
