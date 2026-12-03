import type { MouseEvent } from "react";

export type TerminalView =
  | "market"
  | "news"
  | "heatmap"
  | "stock"
  | "portfolio"
  | "tail"
  | "bonds"
  | "calendar"
  | "fund"
  | "options";

const views = new Set<TerminalView>([
  "market",
  "news",
  "heatmap",
  "stock",
  "portfolio",
  "tail",
  "bonds",
  "calendar",
  "fund",
  "options",
]);

/**
 * FUND is hidden until the pooled fund is in use (2026-12-03): no header button,
 * no number key, no `FUND` command, and a `?view=fund` link or a remembered last
 * view of it opens MKT. Its code, routes and data stay as they are — set this to
 * true to bring the view back.
 */
export const FUND_VIEW_ENABLED = false;
if (!FUND_VIEW_ENABLED) views.delete("fund");

export function viewFromSearch(search: string): TerminalView | null {
  const value = new URLSearchParams(search).get("view");
  return value && views.has(value as TerminalView) ? (value as TerminalView) : null;
}

/** The last view on screen, so a bare `/` (the launcher, a restart) reopens it. */
export const LAST_VIEW_KEY = "bloomberg_last_view";

/**
 * A view worth reopening by itself. The equity page is left out: it shows the
 * symbol it was handed, and a restart hands it none.
 */
export function restorableView(value: string | null | undefined): TerminalView | null {
  return value && value !== "stock" && views.has(value as TerminalView)
    ? (value as TerminalView)
    : null;
}

/** The URL's `?view=` wins; without one, the stored last view; else MKT. */
export function initialView(search: string, stored: string | null | undefined): TerminalView {
  return viewFromSearch(search) ?? restorableView(stored) ?? "market";
}

export function viewHref(view: TerminalView): string {
  return `/?view=${view}`;
}

/** Preserve native modified clicks; use in-app state for an ordinary primary click. */
export function handleViewLinkClick(
  event: MouseEvent<HTMLAnchorElement>,
  href: string,
  onClick: () => void
): void {
  if (
    event.defaultPrevented ||
    event.button !== 0 ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    event.altKey
  )
    return;
  event.preventDefault();
  const next = new URL(href, window.location.href);
  if (next.href !== window.location.href) window.history.pushState(null, "", next.href);
  onClick();
}
