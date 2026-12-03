"use client";

/**
 * PORT → RISK → สรุป: every TRADE GUARD / MARGIN alert not yet acknowledged,
 * one row per condition (rule × symbol). Since 2026-11-30 a condition pops on
 * every view only for its first few events (lib/guard-inbox.ts); this list is
 * where all of them — loud or quiet — are read and acknowledged, and the RISK
 * tab carries their count (`useGuardInbox().badge`).
 *
 * The alerts are about the personal book (guard_scheduler walks it), so a
 * fund's scope does not show them.
 */

import { useMemo } from "react";

import { describeGuard, headlineOf, nextStepOf, riskTargetOf } from "../../../alerts/guard-alert";
import { type AlertEvent, useAlertEvents } from "../../../hooks/useAlertRules";
import { GUARD_POPUP_LIMIT, guardBadge, guardConditions } from "../../../lib/guard-inbox";
import type { Colors } from "../helpers";

const LEVEL_COLOR = { RED: "#FF4444", YELLOW: "#FFB300", INFO: "#FF6600" } as const;

export function useGuardInbox() {
  const { events, ackEvents, isLoading } = useAlertEvents({ acked: false, limit: 300 });
  const guard = useMemo(
    () => events.filter((e) => e.ruleId.startsWith("guard:") || e.ruleId.startsWith("margin:")),
    [events]
  );
  const rows = useMemo(() => guardConditions(guard), [guard]);
  const badge = useMemo(() => guardBadge(guard), [guard]);
  return { rows, badge, ackEvents, isLoading };
}

/** Count after the RISK tab label, coloured by the worst open condition. */
export function GuardInboxBadge({ count, level }: ReturnType<typeof guardBadge>) {
  if (!count || !level) return null;
  const bg = level === "RED" ? "#7f1d1d" : "#78350f";
  const fg = level === "RED" ? "#fecaca" : "#fde68a";
  return (
    <span
      className="text-[8px] px-1 ml-1 font-bold align-middle"
      title={`${count} การแจ้งเตือน RISK ที่ยังไม่รับทราบ`}
      style={{ background: bg, color: fg }}
    >
      {count}
    </span>
  );
}

const when = (iso: string) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
};

export function GuardInboxPanel({
  colors,
  onOpen,
}: {
  colors: Colors;
  /** Switch to the RISK page where the event is acted on. */
  onOpen: (target: "summary" | "rebalance") => void;
}) {
  const { rows, ackEvents } = useGuardInbox();
  if (!rows.length) return null;
  const allIds = rows.flatMap((r) => r.ids);
  const quiet = rows.filter((r) => r.quiet).length;

  return (
    <div className="border font-mono" style={{ borderColor: colors.border }}>
      <div
        className="flex items-center gap-2 px-2 py-1 border-b text-[9px]"
        style={{ borderColor: colors.border }}
      >
        <span className="font-bold tracking-wide" style={{ color: colors.accent }}>
          การแจ้งเตือน RISK
        </span>
        <span style={{ color: colors.textSecondary }}>
          {rows.length} เรื่องยังไม่รับทราบ
          {quiet > 0 && ` · ${quiet} เงียบแล้ว (เด้งครบ ${GUARD_POPUP_LIMIT} ครั้ง)`}
        </span>
        <button
          type="button"
          className="ml-auto font-bold hover:opacity-80"
          style={{ color: colors.textSecondary }}
          disabled={ackEvents.isPending}
          onClick={() => ackEvents.mutate(allIds)}
        >
          รับทราบทั้งหมด
        </button>
      </div>
      <div className="max-h-56 overflow-y-auto">
        {rows.map((r) => {
          const e = r.latest as AlertEvent;
          const target = riskTargetOf(e);
          const step = nextStepOf(e);
          return (
            <div
              key={r.key}
              className="grid items-baseline gap-x-2 px-2 py-1 border-b text-[9px]"
              style={{
                borderColor: colors.border,
                gridTemplateColumns: "8px 64px 150px 1fr auto",
              }}
            >
              <span style={{ color: LEVEL_COLOR[r.level] }}>●</span>
              <span className="font-bold" style={{ color: "#FFB13B" }}>
                {e.symbol}
              </span>
              <span className="font-bold" style={{ color: LEVEL_COLOR[r.level] }}>
                {headlineOf(e)}
                {r.ids.length > 1 && (
                  <span style={{ color: colors.textSecondary }}> ×{r.ids.length}</span>
                )}
              </span>
              <span className="min-w-0" style={{ color: colors.text }}>
                {describeGuard(e)}
                <span style={{ color: colors.textSecondary }}>
                  {" · "}
                  {when(e.firedAt)}
                  {r.quiet && " · เงียบ"}
                </span>
                {step && (
                  <div className="truncate" style={{ color: colors.textSecondary }} title={step}>
                    {step}
                  </div>
                )}
              </span>
              <span className="flex gap-2 whitespace-nowrap">
                {target === "rebalance" && (
                  <button
                    type="button"
                    className="font-bold hover:opacity-80"
                    style={{ color: "#33DDFF" }}
                    onClick={() => onOpen("rebalance")}
                  >
                    REBALANCE →
                  </button>
                )}
                <button
                  type="button"
                  className="font-bold hover:opacity-80"
                  style={{ color: colors.textSecondary }}
                  disabled={ackEvents.isPending}
                  onClick={() => ackEvents.mutate(r.ids)}
                >
                  รับทราบ
                </button>
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
