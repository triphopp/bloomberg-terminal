/**
 * KaTeX and its stylesheet, loaded by ask-answer.tsx with `import()` the first
 * time an answer holds a formula. KaTeX is ~255 KB: imported statically it rode
 * in the bundle the terminal boots with, because the ASK dock is in the shell of
 * every view, though most answers carry no math at all.
 */
import katex from "katex";
import "katex/dist/katex.min.css";

/** HTML for one formula. throwOnError off: TeX KaTeX cannot read is shown as its source, in red. */
export function renderTex(tex: string, display: boolean): string {
  return katex.renderToString(tex, { displayMode: display, throwOnError: false });
}
