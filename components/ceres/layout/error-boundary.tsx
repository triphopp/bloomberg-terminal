"use client";

/**
 * Keeps one crashed part of the screen from taking the whole terminal with it.
 *
 * Until 2026-12-11 there was no error boundary anywhere: an exception thrown while
 * rendering any panel unmounted the whole React tree and left a blank page (the
 * alert ticker did it once on a 502 body, `useAlertRules` once on
 * `.filter is not a function`). Now `ceres-terminal.tsx` wraps each view, the
 * header, each piece of the bottom strip, the ASK dock and the chart windows, so a
 * crash shows here — what broke, RETRY, RELOAD — and the rest keeps working.
 *
 * `resetKey`: when it changes (another view, another symbol) the boundary clears
 * itself, so a crash on one page does not follow the user to the next.
 * `autoReload` (the view's boundary only): a view whose file went with a new build
 * loads that build by itself, once (lib/stale-build.ts). The other parts keep the
 * RELOAD button: when one of them fails the view beside it may hold a half-typed form.
 *
 * Colours are fixed on purpose: the fallback must not depend on the theme code
 * that may be what crashed.
 */

import { Component, type ErrorInfo, type ReactNode } from "react";
import { describeCrash } from "../lib/crash";
import { reportError } from "../lib/report-error";
import { type ReloadHost, reloadForNewBuild } from "../lib/stale-build";

type Variant = "view" | "strip" | "corner";

interface Props {
  /** What this part is called on screen: "NEWS", "TAIL RIBBON", "ASK". */
  name: string;
  variant?: Variant;
  resetKey?: unknown;
  autoReload?: ReloadHost;
  children: ReactNode;
}

interface State {
  error: unknown;
  /** Bumped by RETRY so the children mount fresh. */
  attempt: number;
  /** The automatic reload was not possible: show the box. */
  gaveUp: boolean;
}

// Fixed on purpose (see the header): this box must draw when the themed tree has crashed.
const RED = "#ff5c5c"; // hex-ok: crash fallback, independent of the theme
const DIM = "#8a8a8a"; // hex-ok: crash fallback, independent of the theme
const TEXT = "#d0d0d0"; // hex-ok: crash fallback, independent of the theme
const BOX_BG = "#0a0a0a"; // hex-ok: crash fallback, independent of the theme
const BOX_EDGE = "#5a2020"; // hex-ok: crash fallback, independent of the theme
const STRIP_EDGE = "1px solid #292929"; // hex-ok: crash fallback, independent of the theme
const BTN = "#FF9800"; // hex-ok: crash fallback, independent of the theme
const BTN_EDGE = "1px solid #FF980088"; // hex-ok: crash fallback, independent of the theme

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, attempt: 0, gaveUp: false };
  private waiting: AbortController | null = null;

  static getDerivedStateFromError(error: unknown): Partial<State> {
    return { error: error ?? new Error("unknown error"), gaveUp: false };
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    const { name, autoReload } = this.props;
    const report = () => {
      console.error(`[ceres] ${name} crashed`, error, info.componentStack);
      reportError("crash", error, name, info.componentStack);
    };
    if (!autoReload || !describeCrash(error).staleBuild) {
      report();
      return;
    }
    // An old page meeting a new build is no fault of the view: filed only when a reload
    // does not settle it.
    this.waiting?.abort();
    const waiting = new AbortController();
    this.waiting = waiting;
    void reloadForNewBuild(error, autoReload, waiting.signal).then((result) => {
      if (result !== "gave-up" || waiting.signal.aborted) return;
      report();
      this.setState({ gaveUp: true });
    });
  }

  componentWillUnmount() {
    this.waiting?.abort();
  }

  componentDidUpdate(prev: Props) {
    if (this.state.error && !Object.is(prev.resetKey, this.props.resetKey)) {
      this.waiting?.abort();
      this.setState({ error: null });
    }
  }

  private retry = () => this.setState((s) => ({ error: null, attempt: s.attempt + 1 }));

  render() {
    const { error, attempt, gaveUp } = this.state;
    if (!error) return <Frag key={attempt}>{this.props.children}</Frag>;

    const { name, variant = "view", autoReload } = this.props;
    const crash = describeCrash(error);
    if (crash.staleBuild && autoReload && !gaveUp) {
      return (
        <output className="flex h-full w-full items-center justify-center gap-2 p-6 font-mono">
          <span className="text-xs text-neutral-300">
            Loading the current version of ceres, then back to {name}…
          </span>
          <button type="button" onClick={() => window.location.reload()} style={btn}>
            RELOAD
          </button>
        </output>
      );
    }
    const buttons = (
      <span className="inline-flex shrink-0 gap-1">
        {!crash.staleBuild && (
          <button type="button" onClick={this.retry} style={btn}>
            RETRY
          </button>
        )}
        <button type="button" onClick={() => window.location.reload()} style={btn}>
          RELOAD
        </button>
      </span>
    );

    if (variant === "strip") {
      return (
        <div
          role="alert"
          title={`${crash.message}\n${crash.hint}`}
          className="flex h-full min-w-0 shrink-0 items-center gap-1.5 overflow-hidden px-2 font-mono"
          style={{ fontSize: 9, color: RED, borderRight: STRIP_EDGE }}
        >
          <span className="shrink-0 font-bold">⚠ {name}</span>
          <span className="min-w-0 truncate" style={{ color: DIM }}>
            {crash.message}
          </span>
          {buttons}
        </div>
      );
    }

    if (variant === "corner") {
      return (
        <div
          role="alert"
          className="fixed bottom-8 right-2 z-[70] flex max-w-[360px] items-center gap-2 border px-2 py-1 font-mono"
          style={{ fontSize: 10, color: RED, background: BOX_BG, borderColor: BOX_EDGE }}
          title={crash.hint}
        >
          <span className="shrink-0 font-bold">⚠ {name}</span>
          <span className="min-w-0 truncate" style={{ color: DIM }}>
            {crash.message}
          </span>
          {buttons}
        </div>
      );
    }

    return (
      <div role="alert" className="flex h-full w-full items-center justify-center p-6 font-mono">
        <div
          className="flex max-w-[640px] flex-col gap-2 border p-4"
          style={{ background: BOX_BG, borderColor: BOX_EDGE }}
        >
          <span className="font-bold tracking-widest" style={{ color: RED, fontSize: 12 }}>
            ⚠ {name} STOPPED
          </span>
          <span style={{ color: TEXT, fontSize: 11, wordBreak: "break-word" }}>
            {crash.message}
          </span>
          <span style={{ color: DIM, fontSize: 10 }}>{crash.hint}</span>
          <div className="mt-1">{buttons}</div>
        </div>
      </div>
    );
  }
}

/** A keyed fragment, so RETRY remounts the children instead of reusing their broken state. */
function Frag({ children }: { children: ReactNode }) {
  return <>{children}</>;
}

const btn: React.CSSProperties = {
  fontSize: 9,
  fontWeight: 700,
  letterSpacing: "0.08em",
  padding: "1px 6px",
  color: BTN,
  background: "transparent",
  border: BTN_EDGE,
  cursor: "pointer",
};
