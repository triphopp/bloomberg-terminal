import { backendProxy } from "@/lib/backend-proxy";
export function POST(req: Request) {
  return backendProxy(req, "/api/alerts/events/ack", { body: true, timeoutMs: 10_000 });
}
