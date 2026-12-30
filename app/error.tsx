"use client";

/**
 * Last resort: a crash outside every part `ceres-terminal.tsx` wraps (the shell
 * itself, a provider). Without this file Next showed a blank page.
 * Parts of the screen have their own boundary — components/ceres/layout/error-boundary.tsx.
 */

import { describeCrash } from "@/components/ceres/lib/crash";
import { reportError } from "@/components/ceres/lib/report-error";
import { useEffect } from "react";

// Fixed on purpose: this page draws when the providers / theme themselves crashed.
const RED = "#ff5c5c"; // hex-ok: crash fallback, independent of the theme
const TEXT = "#d0d0d0"; // hex-ok: crash fallback, independent of the theme
const PAGE_BG = "#000"; // hex-ok: crash fallback, independent of the theme
const BOX_BG = "#0a0a0a"; // hex-ok: crash fallback, independent of the theme
const BOX_EDGE = "1px solid #5a2020"; // hex-ok: crash fallback, independent of the theme
const BTN = "#FF9800"; // hex-ok: crash fallback, independent of the theme
const BTN_EDGE = "1px solid #FF980088"; // hex-ok: crash fallback, independent of the theme

export default function TerminalError({ error, reset }: { error: Error; reset: () => void }) {
  const crash = describeCrash(error);
  useEffect(() => reportError("crash", error, "SHELL"), [error]);
  const btn = {
    fontSize: 10,
    fontWeight: 700,
    padding: "2px 8px",
    color: BTN,
    background: "transparent",
    border: BTN_EDGE,
    cursor: "pointer",
  } as const;
  return (
    <div
      role="alert"
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        background: PAGE_BG,
        fontFamily: "ui-monospace, Menlo, monospace",
      }}
    >
      <div style={{ maxWidth: 640, padding: 16, border: BOX_EDGE, background: BOX_BG }}>
        <div style={{ color: RED, fontWeight: 700, fontSize: 12, letterSpacing: "0.1em" }}>
          ⚠ ceres STOPPED
        </div>
        <div style={{ color: TEXT, fontSize: 11, margin: "8px 0", wordBreak: "break-word" }}>
          {crash.message}
        </div>
        <div style={{ display: "flex", gap: 6 }}>
          {!crash.staleBuild && (
            <button type="button" style={btn} onClick={reset}>
              RETRY
            </button>
          )}
          <button type="button" style={btn} onClick={() => window.location.reload()}>
            RELOAD
          </button>
        </div>
      </div>
    </div>
  );
}
