/**
 * The time at the start of every line this server writes (`logs/frontend.log`).
 *
 * Next writes no time and neither does `console.*`: none of the log's 19,841 lines
 * could be dated (2026-12-27). Stamped where the text leaves the process, so it covers
 * Next's own lines and a stack trace as well as ours. Same format as the backend's.
 */

/** A writer's state: is the next character the first of a line? */
export interface LineState {
  atStart: boolean;
}

const two = (n: number, width = 2) => String(n).padStart(width, "0");

export function stampOf(d: Date): string {
  return (
    `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ` +
    `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())},${two(d.getMilliseconds(), 3)}`
  );
}

/** `text` with the time before each line that starts in it; an empty line stays empty. */
export function stampLines(text: string, state: LineState, now: Date): string {
  let out = "";
  for (const part of text.split(/(?<=\n)/)) {
    if (!part) continue;
    if (state.atStart && part.trim()) out += `${stampOf(now)} `;
    out += part;
    state.atStart = part.endsWith("\n");
  }
  return out;
}

const DONE = Symbol.for("ceres.log-stamp");

/** Once per process; a terminal is left alone, a person is reading it live. */
export function installLogStamp(): void {
  const g = globalThis as unknown as Record<symbol, boolean>;
  if (g[DONE]) return;
  g[DONE] = true;
  for (const stream of [process.stdout, process.stderr]) {
    if (stream.isTTY) continue;
    const state: LineState = { atStart: true };
    const write = stream.write.bind(stream) as (...args: unknown[]) => boolean;
    stream.write = ((chunk: unknown, ...rest: unknown[]) =>
      write(
        typeof chunk === "string" ? stampLines(chunk, state, new Date()) : chunk,
        ...rest
      )) as typeof stream.write;
  }
}
