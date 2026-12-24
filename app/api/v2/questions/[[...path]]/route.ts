import { backendCatchAll } from "@/lib/backend-proxy";

// One catch-all, same reasoning as the zettel proxy next door: the questions API is
// a plain CRUD surface (/, /{id}, /counts, /queue, /tree, /{id}/answers, …) and
// every route would be the same six lines of pass-through.
const proxy = backendCatchAll("/api/v2/questions", {
  timeoutMs: 30_000,
});

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
