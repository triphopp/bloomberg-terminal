import { useCallback, useRef } from "react";
import { viewLoaders } from "../layout/view-loaders";

// The same loaders ceres-terminal.tsx hands to dynamic(): one import() per view,
// so a prefetch warms the very chunk the view opens with (view-loaders.ts says why).
// Fire-and-forget; a failed chunk load is left to the normal navigation.
const prefetchLoaders: Record<string, () => void> = Object.fromEntries(
  Object.entries(viewLoaders).map(([id, load]) => [
    id,
    () => {
      load().catch(() => {});
    },
  ])
);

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
