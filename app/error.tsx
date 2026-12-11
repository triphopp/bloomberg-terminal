"use client";

/**
 * Last resort: a crash outside every part `ceres-terminal.tsx` wraps (the shell
 * itself, a provider). Without this file Next showed a blank page.
 * Parts of the screen have their own boundary — components/ceres/layout/error-boundary.tsx.
 */

import { describeCrash } from "@/components/ceres/lib/crash";

export default function TerminalError({ error, reset }: { error: Error; reset: () => void }) {
  const crash = describeCrash(error);
  const btn = {
    fontSize: 10,
    fontWeight: 700,
    padding: "2px 8px",
    color: "#FF9800",
    background: "transparent",
    border: "1px solid #FF980088",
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
        background: "#000",
        fontFamily: "ui-monospace, Menlo, monospace",
      }}
    >
      <div
        style={{ maxWidth: 640, padding: 16, border: "1px solid #5a2020", background: "#0a0a0a" }}
      >
        <div style={{ color: "#ff5c5c", fontWeight: 700, fontSize: 12, letterSpacing: "0.1em" }}>
          ⚠ ceres STOPPED
        </div>
        <div style={{ color: "#d0d0d0", fontSize: 11, margin: "8px 0", wordBreak: "break-word" }}>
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
