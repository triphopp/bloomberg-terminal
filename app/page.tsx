"use client";

import { Provider } from "jotai";
import dynamic from "next/dynamic";
import { BootScreen } from "../components/ceres/core/boot-screen";
import { QueryClientProvider } from "../components/ceres/providers/query-client-provider";
import { StorageHandoff } from "./storage-handoff";

/**
 * The terminal renders client-side only.
 *
 * Every panel restores its layout from localStorage in a `useState` initializer
 * (watchlist height, regime mode, column sets, …). On the server that storage
 * does not exist, so SSR emits the defaults while the very first client render
 * emits the saved values — React sees two different trees and reports a
 * hydration mismatch, which it then repairs by throwing the SSR output away.
 * The markup was never useful anyway: every number on screen arrives from React
 * Query after mount. Skipping SSR removes that whole class of mismatch instead
 * of patching each panel.
 */
const CeresTerminal = dynamic(() => import("@/components/ceres/layout/ceres-terminal"), {
  ssr: false,
  loading: () => <BootScreen />,
});

export default function Home() {
  return (
    <Provider>
      <QueryClientProvider>
        {/* Saved settings move from the old host first (lib/storage-handoff.ts). */}
        <StorageHandoff fallback={<BootScreen />}>
          <CeresTerminal />
        </StorageHandoff>
      </QueryClientProvider>
    </Provider>
  );
}
