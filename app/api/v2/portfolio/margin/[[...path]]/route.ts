import { backendCatchAll } from "@/lib/backend-proxy";

// MARGIN (backend/routers/margin.py): /status, /overview, /settings (GET + PUT).
// Timeout is longer than most proxies: /overview values every margin account
// (positions, option chains, the PORT summary for cash) in one call.
const proxy = backendCatchAll("/api/v2/portfolio/margin", {
  timeoutMs: 60_000,
});

export { proxy as GET, proxy as PUT };
