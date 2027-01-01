"use client";
import { type Colors, fmtAmt, fmtPct } from "../helpers";
import type { BookYear, BookYears } from "../queries";
import { noNavNote, startedLate } from "../year-view";
import { Card } from "./Section";

/** PORT → ANALYTICS → YEAR BY YEAR: the years of the book side by side. Picking one moves the page to it. */
export function YearTable({
  tabs,
  right,
  data,
  error,
  year,
  onPick,
  currency,
  colors,
}: {
  /** The tabs of the card it is one of. */
  tabs: React.ReactNode;
  right?: React.ReactNode;
  data: BookYears | undefined;
  /** Why it could not be read; the figures are then unknown, not zero. */
  error: string | null;
  year: string;
  onPick: (year: string) => void;
  currency: string;
  colors: Colors;
}) {
  const rows = data ? [...data.years, data.total] : [];
  const corrected = rows.some((r) => r.adjustment);
  const navCols = corrected ? 9 : 8;
  const bench = data?.benchmark || "INDEX";
  const head = (label: string, title?: string) => (
    <th key={label} className="py-1 px-2 font-normal text-right whitespace-nowrap" title={title}>
      {label}
    </th>
  );
  return (
    <Card
      colors={colors}
      title="YEAR BY YEAR"
      tabs={tabs}
      right={right}
      sub={`${currency} · click a year to see the page for it`}
      note="RETURN is time-weighted, the same curve as GROWTH and INDEX on the chosen basis (RESTATED / OBSERVED): deposits and withdrawals do not move it, and the years multiply to ALL. STD = the sample standard deviation of the returns from one day on record to the next, ×√252: PORT STD of INDEX for that year; hover it for the index over the same days. Each year is measured from the last day of the year before; the first one from the first day with a NAV on record. PROFIT = NAV at the end − NAV at the start − net deposits − cash corrections. REALIZED is the year's closed trades less the buy fees paid in it, so the years add up to REALIZED at the top of the page. DIVIDENDS count on the day they are paid. A year before daily NAV was kept has no NAV and no return here; its closed trades and dividends are still shown."
    >
      {error ? (
        <p role="alert" className="text-[10px] font-mono text-bb-warn">
          Not read: {error}
        </p>
      ) : !data ? (
        <p className="text-[10px] font-mono text-bb-text-sec">loading…</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[960px] text-[10px] font-mono tabular-nums">
            <thead>
              <tr className="text-[9px] text-bb-text-sec border-b border-bb-border-mid">
                <th className="py-1 pr-2 font-normal text-left sticky left-0 bg-black">YEAR</th>
                {head("NAV START")}
                {head("NET DEPOSITS", "Deposits less withdrawals")}
                {corrected &&
                  head(
                    "CORRECTIONS",
                    "Corrections of the cash figure (PORT → CASH): neither money moved nor profit"
                  )}
                {head("PROFIT", "NAV end − NAV start − net deposits − corrections")}
                {head("NAV END")}
                {head("RETURN", "Time-weighted, as the GROWTH curve")}
                {head(
                  "STD",
                  "How much the daily returns spread, annualised (×√252), as PORT STD in INDEX"
                )}
                {head(bench, `${bench} over the same days, in ${currency}`)}
                {head(`VS ${bench}`, "Return less the index, in percentage points")}
                {head("REALIZED", "Closed trades less the buy fees paid in the year")}
                {head("WIN RATE", "Winning closed trades ÷ closed trades")}
                {head("DIVIDENDS", "Received in the year")}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <YearLine
                  key={r.year}
                  row={r}
                  picked={r.year === year}
                  onPick={onPick}
                  corrected={corrected}
                  navCols={navCols}
                  lastNav={data.total.end}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

const tone = (v: number | null) =>
  v == null || v === 0 ? "text-bb-text-sec" : v > 0 ? "text-bb-up-soft" : "text-bb-down-soft";

function YearLine({
  row: r,
  picked,
  onPick,
  corrected,
  navCols,
  lastNav,
}: {
  row: BookYear;
  picked: boolean;
  onPick: (year: string) => void;
  corrected: boolean;
  navCols: number;
  lastNav: string | null;
}) {
  const late = startedLate(r);
  const cell = "py-1 px-2 text-right whitespace-nowrap";
  const plain = (v: number | null, signed = false) => (
    <td className={cell}>{v == null ? "—" : `${signed && v > 0 ? "+" : ""}${fmtAmt(v)}`}</td>
  );
  const gain = (v: number | null, pct = false) => (
    <td className={`${cell} font-bold ${tone(v)}`}>
      {v == null ? "—" : pct ? fmtPct(v) : `${v > 0 ? "+" : ""}${fmtAmt(v)}`}
    </td>
  );
  const total = r.year === "ALL";
  return (
    <tr
      className={`border-b border-bb-border ${total ? "border-t border-t-bb-border-mid" : ""} ${picked ? "bg-bb-hover" : ""}`}
    >
      <td
        className={`py-1 pr-2 text-left sticky left-0 whitespace-nowrap ${picked ? "bg-bb-hover" : "bg-black"}`}
      >
        <button
          type="button"
          onClick={() => onPick(r.year)}
          aria-pressed={picked}
          className={`font-bold ${picked ? "text-bb-accent" : "text-bb-text"}`}
        >
          {r.year}
        </button>
        {late && (
          <span className="block sm:inline sm:ml-1.5 text-[9px] text-bb-text-sec">{late}</span>
        )}
      </td>
      {r.end_nav == null ? (
        <td colSpan={navCols} className="py-1 px-2 text-left text-bb-text-sec">
          {noNavNote(r.year, lastNav)}
        </td>
      ) : (
        <>
          {plain(r.start_nav)}
          {plain(r.net_flow, true)}
          {corrected && plain(r.adjustment, true)}
          {gain(r.profit)}
          {plain(r.end_nav)}
          {gain(r.return_pct, true)}
          <td
            className={cell}
            title={r.bench_std_pct == null ? undefined : `Index ${fmtAmt(r.bench_std_pct)}%`}
          >
            {r.std_pct == null ? "—" : `${fmtAmt(r.std_pct)}%`}
          </td>
          <td className={cell}>{r.bench_pct == null ? "—" : fmtPct(r.bench_pct)}</td>
          {gain(r.excess_pct, true)}
        </>
      )}
      <td
        className={`${cell} font-bold ${tone(r.realized)}`}
        title={r.entry_fees ? `After ${fmtAmt(r.entry_fees)} of buy fees` : undefined}
      >
        {r.realized > 0 ? "+" : ""}
        {fmtAmt(r.realized)}
      </td>
      <td className={cell} title={`${r.wins} won · ${r.losses} lost`}>
        {r.win_rate == null ? "no closes" : `${fmtAmt(r.win_rate)}%`}
        {r.closed > 0 && <span className="ml-1 text-[9px] text-bb-text-sec">of {r.closed}</span>}
      </td>
      <td className={cell}>{fmtAmt(r.dividends)}</td>
    </tr>
  );
}
