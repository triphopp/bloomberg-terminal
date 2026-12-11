/**
 * The one `import()` of each lazy view.
 *
 * `ceres-terminal.tsx` hands these to `dynamic()` and `useViewPrefetch` calls them to warm a view.
 * Turbopack builds a chunk group per `import()` call site and gives a view imported in two
 * different forms (`import(x).then((m) => m.View)` in the shell, a bare `import(x)` in the
 * prefetch) two module ids, so CAL, HMAP and FUND were each emitted twice, and a prefetch would
 * have downloaded and run a second copy of the view (measured 2026-12-11). One loader per view =
 * one call site = one copy.
 *
 * A new lazy view: add its loader here and use it from both places, never a second `import()`.
 */
export const viewLoaders = {
  heatmap: () => import("../views/heatmap-view").then((m) => m.HeatmapView),
  news: () => import("../views/news-view").then((m) => m.default),
  stock: () => import("../views/stock-view").then((m) => m.default),
  portfolio: () => import("../views/portfolio-view").then((m) => m.PortfolioView),
  tail: () => import("../views/tail-risk-view").then((m) => m.TailRiskView),
  bonds: () => import("../views/bonds").then((m) => m.BondView),
  calendar: () => import("../views/calendar").then((m) => m.CalendarView),
  fund: () => import("../views/fund").then((m) => m.FundView),
  options: () => import("../views/options").then((m) => m.OptionsView),
} as const;

export type LazyViewId = keyof typeof viewLoaders;
