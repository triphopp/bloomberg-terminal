import { backendCatchAll } from "@/lib/backend-proxy";

// Trade journal (backend/routers/trade_journal.py) — PORT → ANALYTICS → DAY.
const proxy = backendCatchAll("/api/v2/journal", {
  timeoutMs: 60_000,
});

export { proxy as GET };
