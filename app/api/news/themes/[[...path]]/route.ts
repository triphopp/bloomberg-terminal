import { backendCatchAll } from "@/lib/backend-proxy";

// MACRO themes (backend/routers/news_themes.py): /, /counts, /review, /run.
// /run waits on the model (tens of seconds, more on a big week), hence the long timeout.
const proxy = backendCatchAll("/api/news/themes", {
  timeoutMs: (path) => (path[0] === "run" && path.length === 1 ? 600_000 : 30_000),
});

export { proxy as GET, proxy as POST };
