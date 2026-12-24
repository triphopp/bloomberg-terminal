import { backendCatchAll } from "@/lib/backend-proxy";

// Catch-all proxy for the generic indicator series store, same shape as the
// theses and zettel proxies next door. Everything is JSON here — the board, one
// series' history, and the refresh trigger.
const proxy = backendCatchAll("/api/v2/series", {
  // A refresh reaches out to the publisher, so it is slower than a read.
  timeoutMs: (_path, method) => (method === "POST" ? 90_000 : 20_000),
});

export { proxy as GET, proxy as POST, proxy as DELETE };
