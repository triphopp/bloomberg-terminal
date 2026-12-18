"use client";

import { useIsMobile } from "@/hooks/use-mobile";
import { useAtomValue, useSetAtom } from "jotai";
import { MessageSquare, Search, Settings } from "lucide-react";
import type React from "react";
import { askBusyAtom, askDrawerShownAtom } from "../ask";
import { mktHeaderSlotAtom } from "../atoms/header-slot";
import { ceresColors } from "../lib/theme-config";
import { ProviderSwitch } from "./provider-switch";
import { SyncStatus } from "./sync-status";
import { handleViewLinkClick } from "./view-navigation";

export interface NavItem {
  id: string;
  label: string;
  shortcut: string;
  /** One line for the help panel. */
  description?: string;
  href: string;
  onClick: () => void;
}

type TerminalHeaderProps = {
  isDarkMode: boolean;
  currentView: string;
  navItems: NavItem[];
  onSearchClick: () => void;
  onHelpClick: () => void;
  onAskClick: () => void;
  showYTD: boolean;
  onYTDToggle: () => void;
  centerSlot?: React.ReactNode;
  /** Just left of the status controls; gives way when the row is tight. */
  rightSlot?: React.ReactNode;
  onSettingsClick?: () => void;
  onBack?: () => void;
};

export function TerminalHeader({
  isDarkMode,
  currentView,
  navItems,
  onSearchClick,
  onHelpClick,
  onAskClick,
  showYTD,
  onYTDToggle,
  centerSlot,
  rightSlot,
  onSettingsClick,
  onBack,
}: TerminalHeaderProps) {
  const colors = isDarkMode ? ceresColors.dark : ceresColors.light;
  // ASK: lit while the drawer is open (a view with its own ASK column has the
  // conversation on the page, so nothing is lit there); the dot is an answer still coming in.
  const askOpen = useAtomValue(askDrawerShownAtom);
  const askBusy = useAtomValue(askBusyAtom);
  const askIcon = (size: string) => (
    <span className="relative flex items-center">
      <MessageSquare
        className={size}
        style={{ color: askOpen ? colors.accent : colors.textSecondary }}
      />
      {askBusy && (
        <span
          className="absolute -top-0.5 -right-1 inline-block rounded-full animate-pulse"
          style={{ width: 4, height: 4, background: colors.accent }}
        />
      )}
    </span>
  );
  const sep = `1px solid ${colors.border}33`;
  const isMobile = useIsMobile();
  const setMktSlot = useSetAtom(mktHeaderSlotAtom);
  const onMarket = currentView === "market";

  // Phone: nav lives in <MobileNav> at the bottom, and the key-indicator strip,
  // provider/sync lights, HELP and Esc have no room (or no keyboard) — keep the
  // current view's name plus the two controls a thumb needs.
  if (isMobile) {
    const active = navItems.find((n) => n.id === currentView);
    return (
      <div
        className="font-mono select-none flex items-center h-10 px-1"
        style={{ backgroundColor: colors.background, borderBottom: `1px solid ${colors.border}` }}
      >
        {onBack && (
          <button
            type="button"
            onClick={onBack}
            className="h-10 px-2 text-[12px]"
            style={{ color: colors.textSecondary }}
            aria-label="Back"
          >
            ←
          </button>
        )}
        <span
          className="px-2 text-[12px] font-bold tracking-widest truncate"
          style={{ color: colors.accent }}
        >
          {active?.label ?? currentView.toUpperCase()}
        </span>
        <div className="ml-auto flex items-center">
          <button
            type="button"
            onClick={onAskClick}
            className="h-10 w-10 flex items-center justify-center"
            aria-label="Ask"
            aria-pressed={askOpen}
          >
            {askIcon("h-4 w-4")}
          </button>
          <button
            type="button"
            onClick={onSearchClick}
            className="h-10 w-10 flex items-center justify-center"
            aria-label="Search"
          >
            <Search className="h-4 w-4" style={{ color: colors.accent }} />
          </button>
          {onSettingsClick && currentView === "market" && (
            <button
              type="button"
              onClick={onSettingsClick}
              className="h-10 w-10 flex items-center justify-center"
              aria-label="Layout settings"
            >
              <Settings className="h-4 w-4" style={{ color: colors.textSecondary }} />
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div
      // The sides take equal shares, so the centre slot sits in the middle of the
      // window; when there is no room for that it gives way, never overlaps.
      // On MKT the centre is the chart's symbol and price: it starts right after
      // the nav and takes all the room there is.
      className={`font-mono select-none grid items-stretch ${
        onMarket
          ? "grid-cols-[max-content_minmax(0,1fr)_max-content]"
          : "grid-cols-[minmax(max-content,1fr)_minmax(0,auto)_minmax(max-content,1fr)]"
      }`}
      style={{
        backgroundColor: colors.background,
        borderBottom: `1px solid ${colors.border}`,
        height: 22,
        minHeight: 22,
      }}
    >
      {/* LEFT — nav items */}
      <div className="flex items-center">
        {navItems.map((item) => {
          const isActive = currentView === item.id;
          return (
            <a
              key={item.id}
              href={item.href}
              onClick={(event) => handleViewLinkClick(event, item.href, item.onClick)}
              className="flex items-center gap-0 px-1.5 h-full whitespace-nowrap transition-colors"
              style={{
                backgroundColor: isActive ? colors.accent : "transparent",
                color: isActive ? "#000" : colors.textSecondary,
                fontWeight: isActive ? 700 : 400,
                fontSize: 10,
                borderRight: sep,
              }}
              title={`${item.label} (${item.shortcut})`}
              aria-current={isActive ? "page" : undefined}
            >
              <span
                className="font-bold mr-0.5"
                style={{ color: isActive ? "#000" : colors.accent, fontSize: 9 }}
              >
                {item.shortcut}
              </span>
              <span>{item.label}</span>
            </a>
          );
        })}
      </div>

      {/* CENTER — on MKT the chart's symbol and price, drawn by MarketView
          (atoms/header-slot.ts); on other views their subtitle */}
      <div className="min-w-0 overflow-hidden flex items-center">
        <div
          ref={setMktSlot}
          data-ask-screen-extra
          className={onMarket ? "flex-1 min-w-0 flex items-center pl-2" : "hidden"}
        />
        {centerSlot}
      </div>

      {/* RIGHT — status controls, always visible */}
      <div className="flex items-center justify-end">
        {rightSlot}
        {/* Quote provider switch + health */}
        <ProviderSwitch isDarkMode={isDarkMode} />

        {/* Portfolio cloud-sync status (hidden when sync disabled) */}
        <SyncStatus isDarkMode={isDarkMode} />

        {/* %YTD / %DAILY toggle — collapsed to a status light like the
            provider/sync chips; hover to read the mode, click (or "Y") to
            flip it. */}
        <button
          type="button"
          onClick={onYTDToggle}
          className="flex items-center justify-center px-2 h-full transition-opacity hover:opacity-100"
          style={{ borderLeft: sep, opacity: 0.85 }}
          title={`Showing ${showYTD ? "%YTD" : "%Daily"} — click to switch (Y)`}
        >
          <span
            className="inline-block rounded-full"
            style={{ width: 6, height: 6, background: showYTD ? colors.positive : colors.accent }}
          />
        </button>

        {/* Esc:back — sub-views only, clickable when onBack provided */}
        {currentView !== "market" &&
          (onBack ? (
            <button
              type="button"
              onClick={onBack}
              className="px-2 text-[8px] h-full flex items-center hover:opacity-80 transition-opacity"
              style={{ color: colors.textSecondary, opacity: 0.5, borderLeft: sep }}
              title="Back (Esc)"
            >
              ← ESC
            </button>
          ) : (
            <span
              className="px-2 text-[8px] h-full flex items-center"
              style={{ color: colors.textSecondary, opacity: 0.4, borderLeft: sep }}
            >
              Esc:back
            </span>
          ))}

        <button
          type="button"
          onClick={onHelpClick}
          className="flex items-center gap-0.5 px-1.5 h-full transition-colors hover:opacity-70"
          style={{ color: colors.textSecondary, fontSize: 9, borderLeft: sep }}
          title="Keyboard shortcuts (?)"
        >
          <span className="font-bold" style={{ color: colors.accent, fontSize: 8 }}>
            ?
          </span>
          <span>HELP</span>
        </button>

        {/* Quick ASK — the NEWS chat as a drawer over the right edge of any view */}
        <button
          type="button"
          onClick={onAskClick}
          className="flex items-center px-2 h-full transition-colors hover:opacity-70"
          style={{ borderLeft: sep }}
          title={`Ask (C)${askBusy ? " — answering…" : ""}`}
          aria-label="Ask"
          aria-pressed={askOpen}
        >
          {askIcon("h-2.5 w-2.5")}
        </button>

        {/* Search */}
        <button
          type="button"
          onClick={onSearchClick}
          className="flex items-center gap-1 px-2 h-full transition-colors hover:opacity-70"
          style={{
            color: colors.textSecondary,
            fontSize: 9,
            borderLeft: sep,
            backgroundColor: `${colors.accent}08`,
          }}
          title="Search (/ or Ctrl+K)"
        >
          <Search className="h-2.5 w-2.5" style={{ color: colors.accent }} />
          <span className="hidden sm:inline">Search</span>
          <kbd
            className="hidden sm:inline px-1 py-0 font-mono ml-0.5"
            style={{ background: `${colors.border}66`, color: colors.textSecondary, fontSize: 8 }}
          >
            /
          </kbd>
        </button>

        {/* Layout settings — market view only */}
        {onSettingsClick && currentView === "market" && (
          <button
            type="button"
            onClick={onSettingsClick}
            className="flex items-center gap-0.5 px-1.5 h-full transition-colors hover:opacity-70"
            style={{ color: colors.textSecondary, fontSize: 9, borderLeft: sep }}
            title="Layout settings"
          >
            <Settings className="h-2.5 w-2.5" />
          </button>
        )}
      </div>
    </div>
  );
}
