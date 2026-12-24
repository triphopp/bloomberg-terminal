import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  // The refusal travels as it is: the screen shows the reason.
  return backendProxy(req, "/api/options/positions/seed-demo", { timeoutMs: 15_000 });
}
