// Shared inline style constants — replaces repeated object literals that create
// new JS objects every render cycle.  Use these instead of style={{...}} for
// common patterns.

// ── Scrollbar (always dark, never changes with theme) ──────────────

export const SCROLLBAR_THIN = {
  scrollbarWidth: "thin",
  scrollbarColor: "#222 #000",
} as const;

export const SCROLLBAR_THIN_LIGHTER = {
  scrollbarWidth: "thin",
  scrollbarColor: "#333 #000",
} as const;

// ── Text presets (color comes from ceresColors, rest is fixed) ─

// ── Common layout presets ───────────────────────────────────────────
