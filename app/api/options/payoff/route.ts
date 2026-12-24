import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/options/payoff", { body: "or-empty", timeoutMs: 20_000 });
}
