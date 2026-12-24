import { backendCatchAll } from "@/lib/backend-proxy";

// One catch-all instead of a file per verb: the thesis API is a plain CRUD
// surface (/, /{id}, /{id}/events, /{id}/links/{trade_id}, /import-md, …) and
// every route would be the same six lines of pass-through.
const proxy = backendCatchAll("/api/v2/theses", {
  timeoutMs: 30_000,
});

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
