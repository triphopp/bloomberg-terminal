import { backendCatchAll } from "@/lib/backend-proxy";

// Catch-all proxy for chart drawings (trend lines, REG channels) —
// backend/routers/chart_drawings.py.
const proxy = backendCatchAll("/api/v2/chart-drawings", {
  timeoutMs: 10_000,
});

export { proxy as GET, proxy as POST, proxy as PUT, proxy as DELETE };
