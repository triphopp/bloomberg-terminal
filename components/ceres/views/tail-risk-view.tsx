"use client";

/**
 * TAIL — how stressed the market is, and the setting it happens in.
 *
 * Two tabs (2026-12-27), split where the page's one possible misreading was:
 *   NOW       everything counted in the risk level, and what to know today
 *   BACKDROP  cycle, macro, energy, positioning, rotation — never counted
 * Until then seventeen boxes of equal weight stood in one scroll and the reader
 * had to remember which half fed the level. Drawn as PORT → ANALYTICS / RISK are:
 * one column, no boxes, a picture left and its figures right, in English.
 *
 * The level counts risk *dimensions*, not signals: knowing that three VIX signals
 * are lit tells far less than knowing whether the stress is confined to equity
 * vol or has also reached credit, cross-asset vol and correlation. A signal whose
 * data could not be verified is `unknown` and says NO DATA — never calm.
 *
 * The view always opens on NOW: the level in the status strip leads here, and the
 * answer to it must be what is on screen.
 */

import { useIsFetching, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { useTabShortcuts } from "../hooks/useTabShortcuts";
import { apiGet } from "../lib/api";
import { BackdropTab } from "./tail/backdrop-tab";
import { NowTab } from "./tail/now-tab";
import type { TailRiskData } from "./tail/types";
import { LEVEL_TEXT } from "./tail/ui";

type TailTab = "now" | "backdrop";
const TABS: { id: TailTab; label: string }[] = [
  { id: "now", label: "NOW" },
  { id: "backdrop", label: "BACKDROP" },
];

/** First key of every request behind each tab, for REFRESH. */
const KEYS: Record<TailTab, string[]> = {
  now: ["tail-risk-signals", "tail-macro-context", "tail-risk"],
  backdrop: [
    "tail-risk-signals",
    "tail-macro-context",
    "cycle",
    "tail-sector-rotation",
    "cot-snapshot",
  ],
};

export function TailRiskView() {
  const [tab, setTab] = useState<TailTab>("now");
  useTabShortcuts(TABS, setTab);
  const client = useQueryClient();
  const { data, isLoading, error, refetch } = useQuery<TailRiskData>({
    queryKey: ["tail-risk-signals"],
    queryFn: () => apiGet("/api/tail-risk/signals"),
    staleTime: 240_000,
    refetchInterval: 300_000,
  });
  const mine = (key: readonly unknown[]) => KEYS[tab].includes(String(key[0]));
  const fetching = useIsFetching({ predicate: (q) => mine(q.queryKey) }) > 0;
  const level = data?.ok !== false ? data?.risk_level : undefined;

  return (
    <div className="flex h-full flex-col overflow-hidden bg-black font-mono text-bb-text">
      <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-bb-border px-3 py-1.5 text-[10px]">
        <span className="text-[12px] tracking-widest text-bb-accent">TAIL RISK</span>
        <div className="flex items-center gap-3">
          {TABS.map((t, i) => (
            <button
              key={t.id}
              type="button"
              aria-pressed={tab === t.id}
              onClick={() => setTab(t.id)}
              title={`Alt+${i + 1}`}
              className={`font-bold tracking-wider ${tab === t.id ? "text-bb-accent" : "text-bb-text-sec"}`}
            >
              {t.label}
            </button>
          ))}
        </div>
        {level && tab === "backdrop" && (
          <button
            type="button"
            onClick={() => setTab("now")}
            title="Why this level: NOW"
            className={`font-bold ${LEVEL_TEXT[level]}`}
          >
            {level}
          </button>
        )}
        <div className="ml-auto flex items-center gap-3 text-bb-text-sec">
          {data?.data_date && <span>DATA {data.data_date}</span>}
          <button
            type="button"
            disabled={fetching}
            onClick={() => client.invalidateQueries({ predicate: (q) => mine(q.queryKey) })}
            className="flex items-center gap-1"
          >
            <RefreshCw size={9} className={fetching ? "animate-spin" : ""} />
            {fetching ? "..." : "REFRESH"}
          </button>
        </div>
      </div>

      {/* Keyed: a tab opens at its top, not where the other one was left. */}
      <div key={tab} className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden">
        {tab === "now" ? (
          <NowTab data={data} error={error} loading={isLoading} onRetry={() => refetch()} />
        ) : (
          <BackdropTab decomposition={data?.decomposition} />
        )}
      </div>
    </div>
  );
}
