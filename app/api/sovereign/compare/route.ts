import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  const { searchParams } = new URL(req.url);
  const codes = searchParams.get("codes") ?? "";
  const indicator = searchParams.get("indicator") ?? "listed_companies";
  const params = new URLSearchParams({ codes, indicator });
  return backendProxy(req, `/api/sovereign/compare?${params}`);
}
