import { useCallback, useRef } from "react";

// Keep in sync with dynamic() imports in bloomberg-terminal.tsx
// Each import() triggers a chunk download; fire-and-forget, errors are silent
const prefetchLoaders: Record<string, () => void> = {
  news: () => {
    import("../views/news-view");
  },
  heatmap: () => {
    import("../views/heatmap-view");
  },
  stock: () => {
    import("../views/stock-view");
  },
  bonds: () => {
    import("../views/bonds");
  },
  portfolio: () => {
    import("../views/portfolio-view");
  },
  calendar: () => {
    import("../views/calendar");
  },
  fund: () => {
    import("../views/fund");
  },
  options: () => {
    import("../views/options");
  },
};

export function useViewPrefetch() {
  const prefetchTimers = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());

  const prefetch = useCallback((viewId: string) => {
    const loader = prefetchLoaders[viewId];
    if (!loader) return;
    try {
      loader();
    } catch {
      /* chunk load failure → normal navigation fallback handles it */
    }
  }, []);

  // Prefetch after a short hover — avoids triggering on rapid mouse movement
  const prefetchOnHover = useCallback(
    (viewId: string) => {
      const existing = prefetchTimers.current.get(viewId);
      if (existing) clearTimeout(existing);

      const timer = setTimeout(() => prefetch(viewId), 200);
      prefetchTimers.current.set(viewId, timer);
    },
    [prefetch]
  );

  const cancelHoverPrefetch = useCallback((viewId: string) => {
    const existing = prefetchTimers.current.get(viewId);
    if (existing) {
      clearTimeout(existing);
      prefetchTimers.current.delete(viewId);
    }
  }, []);

  // Prefetch tier-1 views (most-used) when idle. PORTFOLIO earns its place here
  // even though it is not opened as often as the rest: it is the heaviest view
  // to bring up, so paying for its chunk while the terminal is idle is what
  // makes pressing P feel instant.
  const prefetchTier1 = useCallback(() => {
    if (typeof requestIdleCallback !== "undefined") {
      requestIdleCallback(() => {
        prefetch("stock");
        prefetch("portfolio");
      });
    }
  }, [prefetch]);

  return { prefetch, prefetchOnHover, cancelHoverPrefetch, prefetchTier1 };
}
