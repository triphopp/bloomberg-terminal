import { backendCatchAll } from "@/lib/backend-proxy";

// Catch-all proxy for the append-only ledger (backend/routers/ledger.py).
// Refusals come back as {code, detail, evidence} with 409/422 — passed through.
const proxy = backendCatchAll("/api/v2/ledger", {
  timeoutMs: 30_000,
  ledger: true,
});

export { proxy as GET, proxy as POST, proxy as PUT, proxy as DELETE };
