import { backendProxy } from "@/lib/backend-proxy";
// GET /api/health/native — which Rust kernels the backend runs, and which fell
// back to numpy (backend/native_ext.py report()).
export function GET(req: Request) {
  return backendProxy(req, "/api/health/native", { timeoutMs: 15_000 });
}
