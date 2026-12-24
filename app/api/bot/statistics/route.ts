import { backendProxy } from "@/lib/backend-proxy";

const TYPES = new Set(["categories", "series", "search", "observations"]);

// GET /api/bot/statistics?type=categories|series|search|observations
//   &category=FM_RT_013
//   &keyword=THOR
//   &series_code=FMRTTHORD00003&start_period=2024-01-01&end_period=2024-12-31
export function GET(req: Request) {
  const { searchParams } = new URL(req.url);
  const asked = searchParams.get("type") ?? "";
  const type = TYPES.has(asked) ? asked : "categories";
  const params = new URLSearchParams();
  for (const k of ["category", "keyword", "series_code", "start_period", "end_period"]) {
    const v = searchParams.get(k);
    if (v) params.set(k, v);
  }
  return backendProxy(req, `/api/bot/statistics/${type}?${params}`, { revalidate: 3600 });
}

export function DELETE(req: Request) {
  return backendProxy(req, "/api/bot/cache");
}
