/**
 * A view whose file is gone because a new build is out: load the new build, once.
 *
 * `npm run build` gives every file a new name and removes the old ones, so a tab opened
 * before it fails on the first view it has not opened yet ("CAL STOPPED: Failed to load
 * chunk …", 2026-12-27 and 12-29). RELOAD was the only way out; this presses it.
 *
 * It must never make things worse than that box, so:
 *  - once per missing file and tab: the same file missing again after a reload is a
 *    broken build, not an old page, and the box says so (no reload loop);
 *  - only when the server hands out a page whose files all answer. During a build or a
 *    restart they do not, and a reload then would lose the whole terminal, not one view;
 *  - not while a reload would throw away something the user typed (`ReloadHost.hold`).
 *
 * Used by layout/error-boundary.tsx. The boot has its own watchdog (app/boot-watchdog.tsx).
 */

const SEEN_KEY = "ceres_stale_build_reloads";
const WAIT_MS = 2_000;
const TRIES = 45;
const ANSWER_MS = 10_000;

export interface ReloadHost {
  /** True while a reload would lose something: an open form, a chat that is not saved. */
  hold: () => boolean;
  /** Called right before the reload, to keep what the URL does not say. */
  before?: () => void;
}

export interface ReloadEnv {
  fetch: (url: string, init: RequestInit) => Promise<Response>;
  storage: () => Pick<Storage, "getItem" | "setItem">;
  sleep: (ms: number) => Promise<void>;
  reload: () => void;
}

const browser: ReloadEnv = {
  fetch: (url, init) => fetch(url, init),
  storage: () => window.sessionStorage,
  sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  reload: () => window.location.reload(),
};

/** The file an error names, or its text when it names none. */
export function failedFile(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error);
  return /\/_next\/[^\s"'()]+/.exec(text)?.[0] ?? text.slice(0, 200);
}

/** The scripts and style sheets a page needs, read from its HTML. */
export function pageFiles(html: string): string[] {
  return [...new Set(html.match(/\/_next\/static\/[^\s"'\\<>]+\.(?:js|css)/g) ?? [])];
}

async function pageIsReady(env: ReloadEnv): Promise<boolean> {
  const ask = (url: string, method: string) =>
    env.fetch(url, { method, cache: "no-store", signal: AbortSignal.timeout(ANSWER_MS) });
  try {
    const page = await ask("/", "GET");
    if (!page.ok) return false;
    const files = pageFiles(await page.text());
    const answers = await Promise.all(files.map((file) => ask(file, "HEAD")));
    return files.length > 0 && answers.every((answer) => answer.ok);
  } catch {
    return false; // not answering yet: asked again
  }
}

/**
 * Reloads the page when that is safe and will help. `gave-up` = show the error box;
 * `cancelled` = the user went elsewhere meanwhile, nothing to show.
 */
export async function reloadForNewBuild(
  error: unknown,
  host: ReloadHost,
  signal: AbortSignal,
  env: ReloadEnv = browser
): Promise<"reloading" | "gave-up" | "cancelled"> {
  const file = failedFile(error);
  let seen: string[];
  try {
    const kept: unknown = JSON.parse(env.storage().getItem(SEEN_KEY) ?? "[]");
    seen = Array.isArray(kept) ? kept.map(String) : [];
  } catch {
    return "gave-up"; // cannot remember a reload, so cannot promise only one
  }
  if (seen.includes(file)) return "gave-up";

  for (let i = 0; i < TRIES; i++) {
    if (host.hold()) return "gave-up";
    const ready = await pageIsReady(env);
    if (signal.aborted) return "cancelled";
    if (ready) {
      if (host.hold()) return "gave-up";
      try {
        env.storage().setItem(SEEN_KEY, JSON.stringify([...seen, file].slice(-20)));
      } catch {
        return "gave-up";
      }
      host.before?.();
      env.reload();
      return "reloading";
    }
    await env.sleep(WAIT_MS);
    if (signal.aborted) return "cancelled";
  }
  return "gave-up";
}
