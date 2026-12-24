import { backendProxy } from "@/lib/backend-proxy";

export function GET(req: Request) {
  const { searchParams } = new URL(req.url);
  const params = new URLSearchParams();
  for (const k of ["start_period", "end_period", "raw"]) {
    const v = searchParams.get(k);
    if (v) params.set(k, v);
  }
  return backendProxy(req, `/api/bot/auctions?${params}`, { revalidate: 3600 });
}

export function DELETE(req: Request) {
  return backendProxy(req, "/api/bot/cache");
}
