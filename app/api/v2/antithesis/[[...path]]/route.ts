import { backendCatchAll } from "@/lib/backend-proxy";

// One catch-all, same reasoning as the questions and tracking proxies next door: the
// anti-thesis API is a plain CRUD surface (/, /{id}, /counts, /queue, /{id}/objections,
// /objections/{id}/verdicts, …) and every route would be the same six lines of pass-through.
const proxy = backendCatchAll("/api/v2/antithesis", {
  timeoutMs: 30_000,
});

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
