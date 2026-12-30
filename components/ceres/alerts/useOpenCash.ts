"use client";

import { useSetAtom } from "jotai";
import { startTransition, useCallback } from "react";

import { cashRequestAtom, currentViewAtom, portfolioTabRequestAtom } from "../atoms";

/** Jump to PORT → CASH, at one loan (empty = the reserve) — the link behind a LOAN or
 *  RESERVE alert and a loan's day on the calendar. A transition, like useOpenRisk. */
export function useOpenCash() {
  const setView = useSetAtom(currentViewAtom);
  const requestTab = useSetAtom(portfolioTabRequestAtom);
  const request = useSetAtom(cashRequestAtom);
  return useCallback(
    (loanId: string) => {
      startTransition(() => {
        request({ loanId });
        requestTab("portfolio");
        setView("portfolio");
      });
    },
    [setView, requestTab, request]
  );
}
