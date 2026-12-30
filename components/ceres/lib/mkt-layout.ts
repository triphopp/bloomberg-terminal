/**
 * The three panels of MKT: their order, widths and which are folded. Kept in this
 * browser; changed on MKT itself (dividers, fold chips) and in SETTINGS.
 */

export type PanelId = "watchlist" | "chart" | "tickdata";

export interface LayoutSettings {
  panelOrder: PanelId[];
  panelWidths: Record<PanelId, number>; // percentage widths (must sum to 100)
  collapsedPanels: PanelId[];
}

export const PANEL_LABELS: Record<PanelId, string> = {
  watchlist: "WATCHLIST",
  chart: "CHART",
  tickdata: "MARKET MONITOR",
};

export const DEFAULT_LAYOUT: LayoutSettings = {
  panelOrder: ["watchlist", "chart", "tickdata"],
  panelWidths: { watchlist: 30, chart: 40, tickdata: 30 },
  collapsedPanels: [],
};

const LS_LAYOUT_KEY = "bloomberg_heatmap_layout";

export function loadLayout(): LayoutSettings {
  try {
    const s = localStorage.getItem(LS_LAYOUT_KEY);
    if (!s) return DEFAULT_LAYOUT;
    const parsed = JSON.parse(s);
    if (!parsed.panelOrder || !parsed.panelWidths) return DEFAULT_LAYOUT;
    // Enforce minimum widths so no panel can become invisible
    const widths = parsed.panelWidths as Record<PanelId, number>;
    for (const id of DEFAULT_LAYOUT.panelOrder) {
      if (typeof widths[id] !== "number" || widths[id] < 15) return DEFAULT_LAYOUT;
    }
    // A collapsed panel is now zero-width with no rail of its own, and the only
    // way back is the chip in the chart's header. A stored layout that folded
    // the chart would therefore hide its own restore control, so drop it.
    return {
      ...parsed,
      collapsedPanels: (parsed.collapsedPanels ?? []).filter((id: PanelId) => id !== "chart"),
    };
  } catch {
    return DEFAULT_LAYOUT;
  }
}

export function saveLayout(layout: LayoutSettings) {
  try {
    localStorage.setItem(LS_LAYOUT_KEY, JSON.stringify(layout));
  } catch {
    /* ignore */
  }
}

/** The panel one place to the left (-1) or right (1); at the edge nothing moves. */
export function shiftPanel(layout: LayoutSettings, id: PanelId, by: -1 | 1): LayoutSettings {
  const order = [...layout.panelOrder];
  const from = order.indexOf(id);
  const to = from + by;
  if (from < 0 || to < 0 || to >= order.length) return layout;
  [order[from], order[to]] = [order[to], order[from]];
  return { ...layout, panelOrder: order };
}

export function togglePanel(layout: LayoutSettings, id: PanelId): LayoutSettings {
  const collapsedPanels = layout.collapsedPanels.includes(id)
    ? layout.collapsedPanels.filter((p) => p !== id)
    : [...layout.collapsedPanels, id];
  return { ...layout, collapsedPanels };
}
