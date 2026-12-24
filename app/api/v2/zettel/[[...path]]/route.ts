import { backendCatchAll } from "@/lib/backend-proxy";

// One catch-all, same reasoning as the theses proxy next door: the zettel API is
// a plain CRUD surface (/, /{id}, /edges, /conflicts, /graph, /search, …) and
// every route would be the same six lines of pass-through.
const proxy = backendCatchAll("/api/v2/zettel", {
  timeoutMs: 30_000,
});

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
