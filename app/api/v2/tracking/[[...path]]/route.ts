import { backendCatchAll } from "@/lib/backend-proxy";

// One catch-all, same reasoning as the questions proxy next door: the tracking API
// is a plain CRUD surface (/, /{id}, /counts, /due, /{id}/expectations, /{id}/readings, …)
// and every route would be the same six lines of pass-through.
const proxy = backendCatchAll("/api/v2/tracking", {
  timeoutMs: 30_000,
});

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
