import { backendProxy } from "@/lib/backend-proxy";
export function DELETE(req: Request) {
  // The refusal travels as it is: the screen shows the reason.
  return backendProxy(req, "/api/options/positions/demo/clear", { timeoutMs: 10_000 });
}
