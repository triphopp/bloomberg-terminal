/**
 * Sends what broke in this page to the server's error log (`app/api/client-error`),
 * so it can be read after the tab is gone: `python backend/scripts/error_report.py`.
 *
 * Called by the error boundaries (a crash while drawing) and, through
 * `installErrorReporter`, for exceptions and rejected promises nobody caught.
 * The same error is sent once a minute at most and a page sends MAX_REPORTS in all:
 * a loop that throws on every quote must not become a request per quote.
 */

const ENDPOINT = "/api/client-error";
const SAME_AGAIN_MS = 60_000;
export const MAX_REPORTS = 30;

const sentAt = new Map<string, number>();
let sent = 0;

/** Not problems: a cancelled request, and a browser notice about its own layout loop. */
export function isNoise(name: string, message: string): boolean {
  return name === "AbortError" || /^ResizeObserver loop/.test(message);
}

/** The report for an error, or null when it is noise, a repeat, or one too many. */
export function buildReport(
  kind: string,
  error: unknown,
  where: string,
  now: number,
  componentStack?: string | null
): Record<string, string> | null {
  const err = error instanceof Error ? error : null;
  const name = err?.name ?? "";
  const message = (err ? err.message || err.name : String(error ?? "unknown error")).slice(0, 400);
  if (isNoise(name, message)) return null;
  const key = `${kind}|${where}|${name}|${message}`;
  const last = sentAt.get(key);
  if (sent >= MAX_REPORTS || (last !== undefined && now - last < SAME_AGAIN_MS)) return null;
  sentAt.set(key, now);
  sent += 1;
  const stack = [componentStack ? `Component stack:${componentStack}` : "", err?.stack ?? ""]
    .filter(Boolean)
    .join("\n");
  return { kind, where, name, message, stack: stack.slice(0, 6000) };
}

export function reportError(
  kind: "crash" | "error" | "rejection",
  error: unknown,
  where: string,
  componentStack?: string | null
): void {
  try {
    const report = buildReport(kind, error, where, Date.now(), componentStack);
    if (!report) return;
    const view = new URLSearchParams(window.location.search).get("view") ?? "";
    // A beacon outlives the page: a crash is often followed by RELOAD.
    navigator.sendBeacon(ENDPOINT, JSON.stringify({ ...report, view }));
  } catch {
    /* reporting an error must not cause one */
  }
}

/** Uncaught exceptions and rejected promises of the page. Returns the undo. */
export function installErrorReporter(): () => void {
  const onError = (e: ErrorEvent) => reportError("error", e.error ?? e.message, "page");
  const onRejection = (e: PromiseRejectionEvent) => reportError("rejection", e.reason, "page");
  window.addEventListener("error", onError);
  window.addEventListener("unhandledrejection", onRejection);
  return () => {
    window.removeEventListener("error", onError);
    window.removeEventListener("unhandledrejection", onRejection);
  };
}
