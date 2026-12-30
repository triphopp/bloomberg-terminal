"use client";

import { Button } from "@/components/ui/button";
import { useAtom } from "jotai";
import { type ReactNode, useEffect } from "react";
import { GuardAlertModal } from "../alerts/GuardAlertModal";
import { errorAtom, isDarkModeAtom } from "../atoms";
import { GlobalSearch } from "../core/global-search";
import { KeyboardShortcuts } from "../core/keyboard-shortcuts";
import { QuickCash } from "../core/quick-cash";
import { ShortcutIndicator } from "../core/shortcut-indicator";
import { ceresColors } from "../lib/theme-config";
import { SettingsWindow } from "../settings/SettingsWindow";
import { ErrorBoundary } from "./error-boundary";

type TerminalLayoutProps = {
  children: ReactNode;
  shortcuts: Array<{
    key: string;
    ctrlKey?: boolean;
    action: () => void;
    description: string;
  }>;
};

export function TerminalLayout({ children, shortcuts }: TerminalLayoutProps) {
  // Use Jotai atoms directly instead of props
  const [isDarkMode] = useAtom(isDarkModeAtom);
  const [error, setError] = useAtom(errorAtom);

  const colors = isDarkMode ? ceresColors.dark : ceresColors.light;

  // Dark mode is permanent (isDarkModeAtom defaults true, no toggle UI left
  // to flip it) — this just keeps the body class in sync for any CSS that
  // still keys off it.
  useEffect(() => {
    document.body.classList.toggle("dark", isDarkMode);
    document.body.classList.toggle("light", !isDarkMode);
  }, [isDarkMode]);

  return (
    <div
      // 100dvh, not h-screen: on a phone 100vh includes the area under the
      // browser toolbar, which pushed the bottom nav off-screen.
      className="h-[100dvh] w-screen overflow-hidden flex flex-col font-mono"
      style={{ backgroundColor: colors.background, color: colors.text }}
    >
      {children}

      {/* Global Search overlay — available from any view */}
      <GlobalSearch />

      {/* Recording money that moved — available from any view */}
      <ErrorBoundary name="RECORD MONEY" variant="corner">
        <QuickCash />
      </ErrorBoundary>

      <ErrorBoundary name="SETTINGS" variant="corner">
        <SettingsWindow />
      </ErrorBoundary>

      {/* RED TRADE GUARD / MARGIN events (stop hit, day-loss cap, liquidation) */}
      <GuardAlertModal />

      {/* Keyboard shortcuts */}
      <KeyboardShortcuts shortcuts={shortcuts} isEnabled={true} />

      {/* Error Message */}
      {error && (
        <div className="p-2 bg-red-500 text-white text-xs fixed bottom-0 left-0 right-0 z-50">
          Error: {error}
          <Button
            variant="ghost"
            size="sm"
            className="ml-2 h-4 text-white hover:bg-red-600"
            onClick={() => setError(null)}
          >
            Dismiss
          </Button>
        </div>
      )}

      {/* Shortcut indicator */}
      <ShortcutIndicator isDarkMode={isDarkMode} />
    </div>
  );
}
