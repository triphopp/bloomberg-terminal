import { backendCatchAll } from "@/lib/backend-proxy";

// One catch-all, same reasoning as the questions proxy next door: the reads API is
// three routes (/unread, POST /, /unmark) and
// every route would be the same six lines of pass-through.
const proxy = backendCatchAll("/api/v2/reads", {
  timeoutMs: 30_000,
});

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
