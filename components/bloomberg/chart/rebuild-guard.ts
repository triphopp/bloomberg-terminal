/**
 * Rebuild guard — what is allowed to tear the chart down and build it again.
 *
 * A rebuild of `ModularChart` throws away the chart instance: every series,
 * pane and primitive. The time range and a hand-dragged price scale are carried
 * over for the same view, but anything else the user did inside the chart
 * (a pane mid-drag, a crosshair, a scroll in progress) is lost, and the frame
 * flashes. So a rebuild must only ever come from a change of SHAPE — which
 * series exist, which overlays exist, the theme. Never from:
 *
 *   - a click of a drawing / measuring tool (REG, trend line, Price Range …):
 *     its state goes in `<ModularChart drawingOverlay>`, repainted in place;
 *   - a size: `chartHeight` / pane heights are applied in place
 *     (`applyLayoutRef`), so a toolbar that wraps a row costs nothing;
 *   - new bars or a live tick: the refill effect pushes them in;
 *   - anything that changes per render (an inline object, a fresh closure).
 *
 * The list below IS the build effect's dependency array. Two things hold it:
 *   - `__tests__/rebuild-guard.test.ts` fails when the array in ModularChart
 *     differs from it, or when tool state leaks into `overlays`;
 *   - in development, `changedBuildInputs` names the input behind every rebuild
 *     of a view already on screen, in the console (`[chart] rebuilt by …`).
 *
 * Adding an entry here is a design decision, not a fix for a lint warning:
 * read memory/reference/gotchas.md ("Drawing tool click → chart zooms") first.
 */
export const BUILD_INPUTS = [
  "isDark",
  "heightReady",
  "indicators",
  "overlays",
  "pricePrecision",
  "rsiScale",
  "rebuildTick",
] as const;

export type BuildInput = (typeof BUILD_INPUTS)[number];
export type BuildInputs = Record<BuildInput, unknown>;

/**
 * Names that are per-click tool state. None of them may feed `overlays` (a
 * build input): they belong in `drawingOverlay`.
 */
export const TOOL_STATE_PATTERN =
  /armed|pending|preview|selected|anchor|^range(start|end)|^trend|^regression|drawing/i;

/** Which build inputs differ (by identity) between two builds. */
export function changedBuildInputs(prev: BuildInputs | null, next: BuildInputs): BuildInput[] {
  if (!prev) return [];
  return BUILD_INPUTS.filter((k) => !Object.is(prev[k], next[k]));
}
