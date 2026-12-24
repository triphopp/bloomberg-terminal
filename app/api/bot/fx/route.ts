import { backendProxy } from "@/lib/backend-proxy";

// GET /api/bot/fx?type=daily|monthly&start_period=...&end_period=...
export function GET(req: Request) {
  const { searchParams } = new URL(req.url);
  const type = searchParams.get("type") === "monthly" ? "monthly" : "daily";
  const params = new URLSearchParams();
  for (const k of ["start_period", "end_period"]) {
    const v = searchParams.get(k);
    if (v) params.set(k, v);
  }
  return backendProxy(req, `/api/bot/fx/${type}?${params}`, { revalidate: 3600 });
}
