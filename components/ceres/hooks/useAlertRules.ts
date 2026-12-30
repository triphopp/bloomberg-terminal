"use client";

/**
 * useAlertRules — CRUD + events for the Alert Rule Engine
 * (backend/routers/alert_rules.py, memory/plans/alert-rule-engine.md §6/§9.5).
 *
 *   const { rules, createRule } = useAlertRules();
 *   createRule.mutate({ name, scope, expr, trigger: "edge", cooldown_bars: 1, notify: ["ticker"] });
 */

import type { RuleNode } from "@/lib/alerts/ast";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiSend } from "../lib/api";

export type AlertScope = { type: "watchlist" } | { type: "symbols"; symbols: string[] };
export type AlertTrigger = "edge" | "level";
export type NotifyChannel = "ticker" | "toast" | "sound" | "webhook";

export interface AlertRule {
  id: string;
  name: string;
  enabled: boolean;
  scope: AlertScope;
  timeframe: string;
  expr: RuleNode;
  trigger: AlertTrigger;
  cooldownBars: number;
  maxFiresPerDay: number | null;
  notify: NotifyChannel[];
  webhookUrl: string | null;
  expiresAt: string | null;
  schemaVersion: number;
  createdAt: string;
  updatedAt: string;
  /** Why the last scan skipped this rule, or null. A rule that is `enabled:
   *  false` WITH a lastError was switched off by the scanner (its stored
   *  expression no longer parses), not by the user. */
  lastError: string | null;
  lastErrorAt: string | null;
}

export interface AlertRuleWithWarnings extends AlertRule {
  warnings: { kind: string; operandKey?: string; detail: string }[];
}

export interface CreateAlertRuleInput {
  name: string;
  scope: AlertScope;
  expr: RuleNode;
  timeframe?: string;
  enabled?: boolean;
  trigger?: AlertTrigger;
  cooldown_bars?: number;
  max_fires_per_day?: number | null;
  expires_at?: string | null;
  notify?: NotifyChannel[];
  webhook_url?: string | null;
}

export interface AlertEvent {
  id: number;
  ruleId: string;
  symbol: string;
  firedAt: string;
  barTime: string;
  snapshot: Record<string, number | null>;
  acked: boolean;
  /** null when the rule was deleted — the event is kept for audit (no FK). */
  ruleName: string | null;
  /** Render hints copied from the rule by the events endpoint's join.
   *  ticker/toast/sound are delivered here on the client; `webhook` is the
   *  backend's job (backend/alerts/notify.py) and is ignored by the UI. */
  notify: NotifyChannel[];
  notifiedAt: string | null;
  notifyError: string | null;
  /** This event's place among the same (rule, symbol)'s events of the last
   *  30 days, 1-based. TRADE GUARD / MARGIN pop only for the first few
   *  (lib/guard-inbox.ts). Missing from an older backend. */
  seq?: number | null;
}

const RULES_KEY = ["alert-rules"] as const;
const EVENTS_KEY = ["alert-events"] as const;

/**
 * The list endpoints answer with an array. When the Python backend is down the
 * Next proxy answers `{ error: "Backend unavailable" }` with a 503 — and a bare
 * `.then(r => r.json())` handed that object straight to callers, which then
 * blew up on `.filter is not a function` and took the whole terminal with it.
 * Fail the query instead (`apiGet` throws on a refusal, and a 200 that is not a
 * list throws here): React Query keeps the last good data and the UI degrades
 * to "no alerts" rather than a crash.
 */
async function getList<T>(url: string, signal?: AbortSignal): Promise<T[]> {
  const data = await apiGet<unknown>(url, signal);
  if (!Array.isArray(data)) throw new Error("Expected a list response");
  return data as T[];
}

export function useAlertRules() {
  const qc = useQueryClient();

  const query = useQuery<AlertRule[]>({
    queryKey: RULES_KEY,
    queryFn: ({ signal }) => getList<AlertRule>("/api/alerts/rules", signal),
    staleTime: 60_000,
  });

  // error-ok: AlertPickerDialog shows it (mutate's own onError)
  const createRule = useMutation({
    mutationFn: (body: CreateAlertRuleInput): Promise<AlertRuleWithWarnings> =>
      apiSend<AlertRuleWithWarnings>("/api/alerts/rules", "POST", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: RULES_KEY }),
  });

  // error-ok: AlertsOnSymbolSubmenu shows it
  const patchRule = useMutation({
    mutationFn: ({
      id,
      body,
    }: { id: string; body: Partial<CreateAlertRuleInput & { enabled: boolean }> }) =>
      apiSend(`/api/alerts/rules/${encodeURIComponent(id)}`, "PATCH", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: RULES_KEY }),
  });

  // error-ok: AlertsOnSymbolSubmenu shows it
  const deleteRule = useMutation({
    mutationFn: (id: string) => apiSend(`/api/alerts/rules/${encodeURIComponent(id)}`, "DELETE"),
    onSuccess: () => qc.invalidateQueries({ queryKey: RULES_KEY }),
  });

  return {
    rules: query.data ?? [],
    isLoading: query.isLoading,
    error: query.error,
    createRule,
    patchRule,
    deleteRule,
  };
}

/** Rules whose scope covers `symbol` — either scoped directly to it, or watchlist-wide. */
export function rulesForSymbol(rules: AlertRule[], symbol: string): AlertRule[] {
  return rules.filter(
    (r) =>
      r.scope.type === "watchlist" ||
      (r.scope.type === "symbols" && r.scope.symbols.includes(symbol))
  );
}

/**
 * A single-symbol rule's own `name` is generated as `"{symbol} · {desc}"`
 * (quickAlerts.ts / customCondition.ts) so it reads standalone in the rule
 * list. Anywhere the symbol is ALSO shown as its own field alongside the
 * rule name (event feed rows, the ticker pill, toasts) that prefix repeats
 * the symbol back — "SNDK  SNDK · RSI(14)…". Strip it there; leave rule
 * names untouched everywhere else.
 */
export function ruleDisplayName(ruleName: string | null, symbol: string): string {
  if (!ruleName) return "(deleted rule)";
  const prefix = `${symbol} · `;
  return ruleName.startsWith(prefix) ? ruleName.slice(prefix.length) : ruleName;
}

export function useAlertEvents(opts: { limit?: number; acked?: boolean; ruleId?: string } = {}) {
  const qc = useQueryClient();
  const params = new URLSearchParams();
  if (opts.limit) params.set("limit", String(opts.limit));
  if (opts.acked !== undefined) params.set("acked", String(opts.acked));
  if (opts.ruleId) params.set("rule_id", opts.ruleId);
  const qs = params.toString();

  const query = useQuery<AlertEvent[]>({
    queryKey: [...EVENTS_KEY, qs],
    queryFn: ({ signal }) => getList<AlertEvent>(`/api/alerts/events${qs ? `?${qs}` : ""}`, signal),
    staleTime: 30_000,
    refetchInterval: 60_000,
  });

  const ackEvents = useMutation({
    meta: { failed: "The alert was not acknowledged" },
    mutationFn: (ids: number[]) => apiSend("/api/alerts/events/ack", "POST", { ids }),
    onSuccess: () => qc.invalidateQueries({ queryKey: EVENTS_KEY }),
  });

  // `error`: an empty list with it is "not known", not "no alerts".
  return { events: query.data ?? [], isLoading: query.isLoading, error: query.error, ackEvents };
}
