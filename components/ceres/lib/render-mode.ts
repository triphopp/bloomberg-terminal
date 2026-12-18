/**
 * Is this browser drawing without a GPU? (2026-12-16)
 *
 * Measured on Chrome started with `--disable-gpu --disable-software-rasterizer`
 * (the state of a remote desktop, a VM, or a GPU driver Chrome blocks): an idle
 * page took 15 ms a frame instead of 4, and the ^GSPC MAX chart 26 ms. The idle
 * cost was the alert ticker's crawl (a transform animated every frame) and the
 * alerts badge's `animate-pulse`: with no GPU each of their frames re-composites
 * the whole window on the CPU. Turned off, idle fell to 4 ms and the chart to
 * 20 ms.
 *
 * So the shell asks once at start-up and sets `<html data-render="software">`;
 * `styles/globals.css` stops the pulse there, and the ticker steps its crawl
 * below the frame rate (`tickerSteps`). A GPU machine is unchanged.
 *
 * The test: WebGL with `failIfMajorPerformanceCaveat` — the browser refuses it
 * when it would have to render in software. If WebGL is missing altogether the
 * answer is software too. Plain WebGL (without the flag) would succeed on a
 * software rasterizer and say nothing.
 */

export type RenderMode = "gpu" | "software";

type ContextProbe = (kind: "webgl2" | "webgl") => unknown;

/** The mode, from a function that tries to make a context of each kind. */
export function detectRenderMode(probe: ContextProbe): RenderMode {
  try {
    if (probe("webgl2") || probe("webgl")) return "gpu";
  } catch {
    // A throwing getContext is as good as none.
  }
  return "software";
}

let cached: RenderMode | null = null;

/** This browser's mode, asked once. "gpu" on the server. */
export function renderMode(): RenderMode {
  if (typeof document === "undefined") return "gpu";
  if (cached) return cached;
  cached = detectRenderMode((kind) => {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext(kind, { failIfMajorPerformanceCaveat: true });
    // Give the context back now: browsers cap live WebGL contexts per page.
    if (gl) (gl as WebGLRenderingContext).getExtension("WEBGL_lose_context")?.loseContext();
    return gl;
  });
  return cached;
}

/**
 * Repaints a second of the ticker crawl without a GPU. It was 8: the crawl moves
 * ~40 px a second, so each step was a visible 5 px jump. 30 is every second
 * frame at 60 Hz, so the gaps are even (33 ms); 40 alternates between 17 and
 * 34 ms and looks less steady. Keep it a divisor of 60.
 */
export const SOFTWARE_TICKER_FPS = 30;

/**
 * How many jumps the ticker crawl makes over one loop without a GPU, so the
 * window re-composites `SOFTWARE_TICKER_FPS` times a second instead of every
 * frame. The ticker hands it to CSS as `--ticker-steps`; `globals.css` uses it
 * only under `html[data-render="software"]` — with a GPU the compositor moves
 * the crawl smoothly for free.
 */
export function tickerSteps(durationSec: number): number {
  return Math.max(1, Math.round(durationSec * SOFTWARE_TICKER_FPS));
}
