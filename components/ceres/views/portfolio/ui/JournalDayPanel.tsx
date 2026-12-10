"use client";
// PORT → ANALYTICS → DAY: what happened on one day of the book — the trades closed
// (the heatmap cell's rows), opened, the risk decisions, thesis notes, CAL events
// and the market that day. Read-only; one call, GET /api/v2/journal/day/{day}
// (backend/trade_journal.py). Plan: memory/plans/trade-journal.md (step 1).
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { useOpenCalendar, useOpenTools } from "../../../alerts/useOpenTools";
import { type Colors, fmtAmt, fmtPx, fmtQty } from "../helpers";
import type { JournalClosed, JournalDay, JournalOpened } from "../types";
import { shiftDay } from "./DailyPnlHeatmap";

const pnlColor = (v: number | null | undefined) =>
  v == null || v === 0 ? undefined : v > 0 ? "#22c55e" : "#ef4444";

function Section({
  title,
  count,
  colors,
  children,
}: {
  title: string;
  count?: number;
  colors: Colors;
  children: ReactNode;
}) {
  return (
    <div className="mb-2.5">
      <div
        className="text-[8px] font-bold tracking-wider mb-1 pb-0.5"
        style={{ color: colors.textDimmed, borderBottom: `1px solid ${colors.border}` }}
      >
        {title}
        {count != null && <span className="ml-1 font-normal">{count}</span>}
      </div>
      {children}
    </div>
  );
}

function Why({ label, text, colors }: { label: string; text: string | null; colors: Colors }) {
  if (!text) return null;
  return (
    <div className="truncate" style={{ color: colors.textSecondary }} title={text}>
      <span style={{ color: colors.textDimmed }}>{label}: </span>
      {text}
    </div>
  );
}

function ClosedRow({
  r,
  colors,
  money,
  base,
}: {
  r: JournalClosed;
  colors: Colors;
  money: (v: number, signed?: boolean) => string;
  base: string;
}) {
  const showNative = r.pnl_native != null && r.currency && r.currency !== base;
  return (
    <div className="py-1" style={{ borderBottom: `1px solid ${colors.borderFaint}` }}>
      <div className="flex items-baseline gap-2">
        <span className="font-bold" style={{ color: colors.text }}>
          {r.label}
        </span>
        <span style={{ color: colors.textDimmed }}>{r.account}</span>
        <span className="ml-auto tabular-nums font-bold" style={{ color: pnlColor(r.pnl) }}>
          {money(r.pnl, true)}
        </span>
      </div>
      <div className="flex flex-wrap gap-x-2 tabular-nums" style={{ color: colors.textSecondary }}>
        {r.price_entry != null && (
          <span>
            {fmtPx(r.price_entry)} → {r.price_exit != null ? fmtPx(r.price_exit) : "?"}
          </span>
        )}
        {r.volume != null && <span>× {fmtQty(r.volume)}</span>}
        {r.held_days != null && <span>held {r.held_days}d</span>}
        {r.price_stoploss != null && <span>stop {fmtPx(r.price_stoploss)}</span>}
        {showNative && (
          <span style={{ color: pnlColor(r.pnl_native) }}>
            {(r.pnl_native ?? 0) >= 0 ? "+" : "−"}
            {fmtAmt(Math.abs(r.pnl_native ?? 0))} {r.currency}
          </span>
        )}
        {r.pnl_percent != null && (
          <span style={{ color: pnlColor(r.pnl_percent) }}>
            {r.pnl_percent >= 0 ? "+" : ""}
            {fmtAmt(r.pnl_percent)}%
          </span>
        )}
        {r.strategy_name && <span style={{ color: colors.textDimmed }}>{r.strategy_name}</span>}
      </div>
      <Why label="entry" text={r.entry_trigger} colors={colors} />
      <Why label="exit" text={r.exit_trigger} colors={colors} />
      <Why label="note" text={r.note} colors={colors} />
    </div>
  );
}

function OpenedRow({ r, colors }: { r: JournalOpened; colors: Colors }) {
  return (
    <div className="py-1" style={{ borderBottom: `1px solid ${colors.borderFaint}` }}>
      <div className="flex items-baseline gap-2">
        <span className="font-bold" style={{ color: colors.text }}>
          {r.label}
        </span>
        <span style={{ color: colors.textDimmed }}>{r.account}</span>
        <span className="ml-auto" style={{ color: colors.textDimmed }}>
          {r.instrument === "option" ? r.side : r.status}
        </span>
      </div>
      <div className="flex flex-wrap gap-x-2 tabular-nums" style={{ color: colors.textSecondary }}>
        {r.volume != null && <span>{fmtQty(r.volume)}</span>}
        {r.price_entry != null && <span>@ {fmtPx(r.price_entry)}</span>}
        {r.price_stoploss != null && <span>stop {fmtPx(r.price_stoploss)}</span>}
        {r.price_target != null && <span>target {fmtPx(r.price_target)}</span>}
        {r.strategy_name && <span style={{ color: colors.textDimmed }}>{r.strategy_name}</span>}
      </div>
      <Why label="entry" text={r.entry_trigger ?? null} colors={colors} />
      <Why label="note" text={r.note} colors={colors} />
    </div>
  );
}

export function JournalDayPanel({
  day,
  accountId,
  currency,
  colors,
  money,
  onSelect,
}: {
  day: string;
  accountId: string;
  currency: "THB" | "USD";
  colors: Colors;
  money: (v: number, signed?: boolean) => string;
  onSelect: (day: string | null) => void;
}) {
  const openTools = useOpenTools();
  const openCalendar = useOpenCalendar();
  const { data, isLoading, error } = useQuery<JournalDay>({
    queryKey: ["journal-day", day, accountId, currency],
    queryFn: async () => {
      const qs = new URLSearchParams({ base_currency: currency });
      if (accountId !== "all") qs.set("account_id", accountId);
      const r = await fetch(`/api/v2/journal/day/${day}?${qs}`);
      const body = await r.json();
      if (!r.ok) throw new Error(body?.detail ?? body?.error ?? `HTTP ${r.status}`);
      return body as JournalDay;
    },
    staleTime: 60_000,
    // Market closes missing for the day are fetched behind the request: ask again
    // a few times while the backend says so.
    refetchInterval: (q) =>
      q.state.data?.market_pending && q.state.dataUpdateCount < 8 ? 4_000 : false,
  });

  const today = new Date();
  const todayStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  const next = shiftDay(day, 1);
  const s = data?.summary;
  const empty =
    data &&
    !data.closed.length &&
    !data.opened.length &&
    !data.decisions.length &&
    !data.thesis.length;

  return (
    <div
      className="mt-2 pt-2 font-mono text-[9px]"
      style={{ borderTop: `1px solid ${colors.borderMid}`, color: colors.textSecondary }}
    >
      {/* header */}
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 mb-2">
        <span className="flex items-baseline gap-1.5">
          <button
            type="button"
            aria-label="previous day"
            onClick={() => onSelect(shiftDay(day, -1))}
            style={{ color: colors.textSecondary }}
          >
            ◀
          </button>
          <span className="text-[11px] font-bold" style={{ color: colors.text }}>
            {day}
          </span>
          <span style={{ color: colors.textDimmed }}>{data?.weekday ?? ""}</span>
          <button
            type="button"
            aria-label="next day"
            onClick={() => next <= todayStr && onSelect(next)}
            style={{ color: next <= todayStr ? colors.textSecondary : colors.textDisabled }}
          >
            ▶
          </button>
        </span>
        {s && (
          <>
            <span className="text-[11px] font-bold tabular-nums" style={{ color: pnlColor(s.pnl) }}>
              {s.closed ? money(s.pnl, true) : "no close"}
            </span>
            {s.closed > 0 && (
              <span>
                {s.wins}W / {s.losses}L
              </span>
            )}
            {s.opened > 0 && <span>{s.opened} opened</span>}
          </>
        )}
        <span className="ml-auto flex flex-wrap gap-x-3">
          {data?.market.map((m) => (
            <span
              key={m.symbol}
              title={
                m.status === "ok"
                  ? `${m.symbol} close ${fmtAmt(m.close ?? 0)}`
                  : m.status === "closed"
                    ? `${m.symbol}: no session that day`
                    : `${m.symbol}: close not stored${data.market_pending ? " — fetching" : ""}`
              }
            >
              <span style={{ color: colors.textDimmed }}>{m.label} </span>
              {m.status === "ok" && m.change_pct != null ? (
                <span
                  className="tabular-nums"
                  style={{ color: pnlColor(m.symbol === "^VIX" ? -m.change_pct : m.change_pct) }}
                >
                  {m.symbol === "^VIX" && m.close != null ? `${fmtAmt(m.close)} ` : ""}
                  {m.change_pct >= 0 ? "+" : ""}
                  {fmtAmt(m.change_pct)}%
                </span>
              ) : (
                <span style={{ color: colors.textDisabled }}>
                  {m.status === "closed" ? "shut" : data.market_pending ? "…" : "—"}
                </span>
              )}
            </span>
          ))}
          <button
            type="button"
            aria-label="close the day"
            onClick={() => onSelect(null)}
            style={{ color: colors.textSecondary }}
          >
            ✕
          </button>
        </span>
      </div>

      {isLoading && <div style={{ color: colors.textDimmed }}>loading {day}…</div>}
      {error && (
        <div style={{ color: colors.negativeAlt }}>
          {(error as Error).message || "could not load the day"}
        </div>
      )}
      {empty && (
        <div className="mb-2" style={{ color: colors.textDimmed }}>
          No trades, decisions or thesis notes on {day}.
        </div>
      )}

      {data && (
        <div
          className={`grid grid-cols-1 gap-x-4 ${
            (data.closed.length || data.opened.length) &&
            (data.decisions.length || data.thesis.length || data.calendar.length)
              ? "md:grid-cols-2"
              : ""
          }`}
        >
          <div className="min-w-0">
            {data.closed.length > 0 && (
              <Section title="CLOSED" count={data.closed.length} colors={colors}>
                {data.closed.map((r, i) => (
                  <ClosedRow
                    key={`${r.id ?? r.label}-${i}`}
                    r={r}
                    colors={colors}
                    money={money}
                    base={data.base_currency}
                  />
                ))}
              </Section>
            )}
            {data.opened.length > 0 && (
              <Section title="OPENED" count={data.opened.length} colors={colors}>
                {data.opened.map((r) => (
                  <OpenedRow key={r.id} r={r} colors={colors} />
                ))}
              </Section>
            )}
          </div>
          <div className="min-w-0">
            {data.decisions.length > 0 && (
              <Section title="DECISIONS" count={data.decisions.length} colors={colors}>
                {data.decisions.map((d) => (
                  <div key={d.id} className="py-0.5">
                    <span style={{ color: colors.accent }}>
                      {d.kind} {d.decision}
                    </span>{" "}
                    {d.symbol && <span style={{ color: colors.text }}>{d.symbol} </span>}
                    <span style={{ color: colors.textDimmed }}>{d.created_at.slice(11, 16)}</span>
                    <div style={{ color: colors.textSecondary }}>{d.reason}</div>
                  </div>
                ))}
              </Section>
            )}
            {data.thesis.length > 0 && (
              <Section title="THESIS" count={data.thesis.length} colors={colors}>
                {data.thesis.map((t) => (
                  <button
                    type="button"
                    key={`${t.type}-${t.id}`}
                    className="block w-full text-left py-0.5"
                    title="open in PORT → TOOLS → THESES"
                    onClick={() =>
                      openTools({
                        sub: "theses",
                        thesisId: t.thesis_id,
                        thesisSub: t.type === "note" ? "notes" : "thesis",
                        noteId: t.type === "note" ? t.id : undefined,
                      })
                    }
                  >
                    <span style={{ color: colors.text }}>{t.symbol}</span>{" "}
                    <span style={{ color: colors.accent }}>{t.kind}</span>{" "}
                    <span style={{ color: colors.textSecondary }}>{t.title}</span>
                    {t.body && (
                      <div className="truncate" style={{ color: colors.textDimmed }}>
                        {t.body}
                      </div>
                    )}
                  </button>
                ))}
              </Section>
            )}
            {data.calendar.length > 0 && (
              <Section title="CALENDAR" count={data.calendar.length} colors={colors}>
                {data.calendar.map((e) => (
                  <button
                    type="button"
                    key={e.id}
                    className="block w-full text-left py-0.5 truncate"
                    title={e.detail ?? "open this day in CAL"}
                    onClick={() => openCalendar({ date: e.date })}
                  >
                    <span
                      style={{ color: e.impact === "high" ? colors.accent : colors.textDimmed }}
                    >
                      {e.kind}
                    </span>{" "}
                    {e.symbol && <span style={{ color: colors.text }}>{e.symbol} </span>}
                    <span style={{ color: colors.textSecondary }}>
                      {e.title}
                      {e.estimated ? " ≈" : ""}
                    </span>
                  </button>
                ))}
              </Section>
            )}
          </div>
        </div>
      )}
      {data?.notes.map((n) => (
        <div key={n} style={{ color: colors.textDimmed }}>
          {n}
        </div>
      ))}
    </div>
  );
}
