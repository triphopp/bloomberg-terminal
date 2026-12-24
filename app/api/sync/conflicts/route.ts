import { backendProxy } from "@/lib/backend-proxy";
export function GET(req: Request) {
  const all = new URL(req.url).searchParams.get("all") === "1" ? "?all=true" : "";
  return backendProxy(req, `/api/sync/conflicts${all}`, { timeoutMs: 20_000 });
}
