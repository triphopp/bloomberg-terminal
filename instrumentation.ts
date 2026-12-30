/**
 * Runs once when the Next server starts (`next dev` and `next start`).
 *   register       → every line of logs/frontend.log gets its time (lib/log-stamp.ts)
 *   onRequestError → a route handler or page that threw is filed in logs/errors.jsonl
 */
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { installLogStamp } = await import("./lib/log-stamp");
    installLogStamp();
  }
}

export async function onRequestError(
  error: unknown,
  request: { path: string; method: string },
  context: { routePath: string }
) {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { fileError } = await import("./lib/error-log");
  const err = error instanceof Error ? error : new Error(String(error));
  await fileError({
    kind: "server",
    where: `${request.method} ${context.routePath}`,
    name: err.name,
    message: err.message || err.name,
    stack: err.stack,
  });
}
