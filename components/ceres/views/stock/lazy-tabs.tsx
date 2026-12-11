"use client";

/**
 * Company panels that more than one view shows, each loaded through this one `import()`:
 * DCF, MARKET STATE and RATE STRESS (the stock page and NEWS → WATCHLIST) and the company
 * outlook (the stock page and NEWS → POLYMARKET).
 *
 * Turbopack copies a module into every lazy view that imports it statically. Before
 * 2026-12-11 the stock page imported these panels and WATCHLIST loaded them lazily, so DCF and
 * RATE STRESS were emitted 3 times and the outlook 4 times, and opening one view after the
 * other downloaded them again. Through here DCF and RATE STRESS are one chunk each; the outlook
 * is two small ones (~6 KB, the views differ in what they have loaded already).
 *
 * Measure before moving a panel here (`next build`, then count the chunk files that hold the
 * panel): MARKET STATE was emitted twice when lazy on both sides and once when the stock page
 * imports it statically, so the stock page keeps that static import.
 */

import dynamic from "next/dynamic";

const PanelLoading = () => (
  <div className="py-16 text-center text-[10px] opacity-60 font-mono">LOADING…</div>
);

const SmallLoading = () => (
  <div className="py-2 text-center text-[9px] opacity-60 font-mono">LOADING…</div>
);

export const DcfTab = dynamic(() => import("./dcf").then((m) => m.DcfTab), {
  loading: PanelLoading,
});

export const MarketStateTab = dynamic(
  () => import("./market-state").then((m) => m.MarketStateTab),
  { loading: PanelLoading }
);

export const RateStressTab = dynamic(() => import("./rate-stress").then((m) => m.RateStressTab), {
  loading: PanelLoading,
});

export const CompanyOutlookPanel = dynamic(
  () => import("../../core/company-outlook-panel").then((m) => m.CompanyOutlookPanel),
  { loading: SmallLoading }
);
