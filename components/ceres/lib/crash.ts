/**
 * What a crashed part of the screen says about itself (layout/error-boundary.tsx).
 * Pure, so it is tested without a DOM.
 */

export interface CrashText {
  /** One line: the error's own message, cut to fit a panel. */
  message: string;
  /** What to do: retry the part, or reload when the build changed under the page. */
  hint: string;
  /** A lazy chunk that no longer exists (a new build is out): RETRY cannot help, RELOAD does. */
  staleBuild: boolean;
}

const MAX = 240;

export function describeCrash(error: unknown): CrashText {
  const err = error instanceof Error ? error : null;
  const raw = err ? err.message || err.name : String(error ?? "unknown error");
  const name = err?.name ?? "";
  const staleBuild =
    name === "ChunkLoadError" ||
    /Loading (CSS )?chunk [\w-]+ failed|Failed to load chunk|Failed to fetch dynamically imported module|error loading dynamically imported module/i.test(
      raw
    );
  const oneLine = raw.replace(/\s+/g, " ").trim();
  return {
    message: oneLine.length > MAX ? `${oneLine.slice(0, MAX)}…` : oneLine,
    hint: staleBuild
      ? "This page is older than the app on the server — RELOAD to load the new build."
      : "The rest of the terminal still works. RETRY draws this part again.",
    staleBuild,
  };
}
