import { backendProxy, queryOf } from "@/lib/backend-proxy";
// `?account_id=fund:<id>` lists a fund's accounts; none = the personal ones.
export function GET(req: Request) {
  return backendProxy(req, `/api/v2/portfolio/accounts${queryOf(req)}`, { timeoutMs: 10_000 });
}

export function POST(req: Request) {
  return backendProxy(req, "/api/v2/portfolio/accounts", { body: true, timeoutMs: 10_000 });
}
