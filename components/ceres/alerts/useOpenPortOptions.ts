"use client";

import { useSetAtom } from "jotai";
import { startTransition, useCallback } from "react";

import { currentViewAtom, portfolioOptionsRequestAtom, portfolioTabRequestAtom } from "../atoms";

/** Jump to PORT → OPTIONS, the open option lots. A transition, like useOpenRisk. */
export function useOpenPortOptions() {
  const setView = useSetAtom(currentViewAtom);
  const requestTab = useSetAtom(portfolioTabRequestAtom);
  const request = useSetAtom(portfolioOptionsRequestAtom);
  return useCallback(() => {
    startTransition(() => {
      request(true);
      requestTab("portfolio");
      setView("portfolio");
    });
  }, [setView, requestTab, request]);
}
