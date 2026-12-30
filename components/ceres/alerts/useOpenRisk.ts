"use client";

import { useSetAtom } from "jotai";
import { startTransition, useCallback } from "react";

import { currentViewAtom, portfolioTabRequestAtom } from "../atoms";

/**
 * Jump to PORT → RISK, the link behind a TRADE GUARD / MARGIN alert (toast,
 * ticker chip, alert list). RISK is one page (2026-12-27).
 * A transition: the view swap renders off the click, not inside it.
 */
export function useOpenRisk() {
  const setView = useSetAtom(currentViewAtom);
  const requestTab = useSetAtom(portfolioTabRequestAtom);
  return useCallback(() => {
    startTransition(() => {
      requestTab("risk");
      setView("portfolio");
    });
  }, [setView, requestTab]);
}
