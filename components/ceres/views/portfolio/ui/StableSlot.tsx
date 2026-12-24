"use client";

/**
 * A place on the page that keeps its height while its content loads.
 *
 * PORT → RISK asks five endpoints; each answered on its own, so every block
 * grew from one line to its full size at another moment and pushed the rest
 * down, several times, on each visit. A slot remembers how tall its content was
 * last time (per browser) and holds that much room until the content is ready.
 * Ready with nothing to show → the slot leaves no gap.
 */

import { type ReactNode, useEffect, useRef } from "react";

const KEY = "bloomberg_slot_heights";

let cache: Record<string, number> | null = null;

function heights(): Record<string, number> {
  if (cache) return cache;
  cache = {};
  if (typeof window === "undefined") return cache;
  try {
    cache = JSON.parse(localStorage.getItem(KEY) ?? "{}") as Record<string, number>;
  } catch {
    /* a broken store is an empty one */
  }
  return cache;
}

function remember(id: string, h: number) {
  const all = heights();
  if (all[id] === h) return;
  all[id] = h;
  try {
    localStorage.setItem(KEY, JSON.stringify(all));
  } catch {
    /* ignore */
  }
}

export function StableSlot({
  id,
  ready,
  fallback = 0,
  children,
}: {
  /** Unique on the page; add the account when its content depends on it. */
  id: string;
  /** Everything the content waits for has answered (or failed). */
  ready: boolean;
  /** Height held on the very first visit, px. */
  fallback?: number;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!ready || !el || typeof ResizeObserver === "undefined") return;
    let t: ReturnType<typeof setTimeout> | undefined;
    // Settled heights only: a section opening or a chart mounting reports many.
    const ro = new ResizeObserver(() => {
      clearTimeout(t);
      t = setTimeout(() => remember(id, Math.round(el.getBoundingClientRect().height)), 400);
    });
    ro.observe(el);
    return () => {
      clearTimeout(t);
      ro.disconnect();
    };
  }, [id, ready]);

  const held = ready ? 0 : (heights()[id] ?? fallback);
  return (
    <div
      ref={ref}
      aria-busy={!ready}
      className={held ? "min-w-0" : "min-w-0 empty:hidden"}
      style={held ? { minHeight: held } : undefined}
    >
      {children}
    </div>
  );
}
