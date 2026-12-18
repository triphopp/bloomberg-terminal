"use client";

/**
 * ToolFolder — one category of chart tools behind one toolbar button.
 *
 * Closed it is a folder, its name and how many of its tools are on; open it
 * lists the tools by name, each with its own control. It stays open while tools
 * are switched, so several can be set in one visit, and closes on a click
 * outside or when `closeWhen` turns true (a drawing tool waits for a click on
 * the chart, which the panel would cover).
 */

import { Folder, FolderOpen } from "lucide-react";
import type React from "react";
import { useEffect } from "react";
import type { ThemeColors } from "../lib/theme-config";
import { useAnchoredPanel } from "./useAnchoredPanel";

export function ToolFolder({
  label,
  active,
  colors,
  closeWhen = false,
  busy,
  children,
}: {
  label: string;
  /** Names of the tools that are on. Counted on the button, read out in full. */
  active: string[];
  colors: ThemeColors;
  closeWhen?: boolean;
  /** A tool waiting for clicks on the chart: the button says so, and cancels it. */
  busy?: { text: string; onCancel: () => void } | null;
  children: React.ReactNode;
}) {
  const { open, setOpen, toggle, pos, wrapRef, triggerRef } = useAnchoredPanel();
  useEffect(() => {
    if (closeWhen) setOpen(false);
  }, [closeWhen, setOpen]);

  const lit = open || busy != null || active.length > 0;
  const Icon = open ? FolderOpen : Folder;
  return (
    <div className="shrink-0" ref={wrapRef}>
      <button
        ref={triggerRef}
        type="button"
        className="flex items-center gap-0.5 whitespace-nowrap px-1 py-0 font-mono text-[8px] font-normal hover:opacity-70"
        style={{ color: lit ? colors.accent : colors.textSecondary }}
        aria-expanded={open}
        title={
          busy
            ? "Click the chart to place the point — click here to cancel"
            : active.length
              ? `${label} — on: ${active.join(", ")}`
              : label
        }
        onClick={busy ? busy.onCancel : toggle}
      >
        <Icon className="h-2.5 w-2.5" />
        {busy ? busy.text : label}
        {!busy && active.length > 0 && (
          <>
            <span className="font-bold">{active.length}</span>
            {/* The names, for a screen reader and for ASK's read_screen: the
                tools themselves are not on the page while the folder is shut. */}
            <span className="sr-only">on: {active.join(", ")}</span>
          </>
        )}
      </button>
      {open && pos && (
        <div
          className="fixed z-50 w-max min-w-[200px] border py-1 font-mono text-[9px] shadow-xl"
          style={{
            // Kept on screen when the folder sits near the right edge.
            left: `max(4px, min(${pos.left}px, calc(100vw - 380px)))`,
            top: pos.top,
            bottom: pos.bottom,
            background: colors.surface,
            borderColor: colors.border,
          }}
        >
          {children}
        </div>
      )}
    </div>
  );
}

/**
 * One tool: its name, then its control. A <label>, so a click on the name
 * presses the first button of the control.
 */
export function ToolRow({
  name,
  off = false,
  children,
}: {
  name: string;
  /** Not available on this symbol — the control's tooltip says why. */
  off?: boolean;
  children: React.ReactNode;
}) {
  return (
    // biome-ignore lint/a11y/noLabelWithoutControl: the control is the button in `children`
    <label
      className={`flex items-center justify-between gap-4 whitespace-nowrap px-2 py-1 ${
        off ? "cursor-not-allowed opacity-50" : "cursor-pointer hover:bg-white/5"
      }`}
    >
      <span>{name}</span>
      <span className="flex items-center gap-0.5">{children}</span>
    </label>
  );
}
