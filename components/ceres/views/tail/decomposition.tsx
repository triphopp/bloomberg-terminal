"use client";

/**
 * Two decompositions the event classifier reads, shown as numbers:
 *
 *   REAL RATES — nominal = real (TIPS) + breakeven. A yield move the
 *   breakeven did not share is a real-rate move: policy or term premium,
 *   not inflation fear. That distinction decides whether gold and long-
 *   duration equities should be hurt, and is invisible in the nominal alone.
 *
 *   ENERGY — crude → refined products. Crack spreads ($/bbl) are what fuel
 *   buyers pay above crude; a diesel crack at the top of its range reaches
 *   freight costs and CPI without crude moving at all.
 *
 * Source: `decomposition` on /api/tail-risk/signals. REAL rows marked EST are
 * carried past FRED's last DFII print with nominal − breakeven; changes on a
 * futures-roll session are blanked (ROLL) because they measure the contract
 * switch, not the market.
 */

import { Sub, md, signed } from "./ui";

export interface DecompRow {
  key: string;
  label: string;
  short?: string;
  value: number | null;
  unit?: string;
  level_unit?: string;
  change?: number | null;
  change5?: number | null;
  z1?: number | null;
  pctile_1y?: number | null;
  date?: string | null;
  estimated?: boolean;
  roll_day?: boolean;
}

export interface Decomposition {
  real_rates?: DecompRow[];
  energy?: DecompRow[];
}

const COLS = "grid grid-cols-[minmax(0,1fr)_58px_58px_40px_34px] items-baseline gap-x-1 text-right";

const chg = (v: number | null | undefined, unit: string | undefined) =>
  signed(v, unit === "bp" ? 1 : 2, unit === "%" || unit === "bp" ? unit : "");

function level(r: DecompRow): string {
  if (r.value == null) return "—";
  if (r.level_unit === "%") return `${r.value.toFixed(2)}%`;
  if (r.level_unit === "$") return `$${r.value.toFixed(2)}`;
  return r.value.toFixed(r.value < 10 ? 3 : 2);
}

function Row({ r, indent, refDate }: { r: DecompRow; indent?: boolean; refDate?: string | null }) {
  // A slow series still on an earlier session than the row it sits under.
  const lag = refDate && r.date && r.date !== refDate ? md(r.date) : null;
  const hot = r.z1 != null && Math.abs(r.z1) >= 2;
  const high = r.pctile_1y != null && r.pctile_1y >= 90;
  return (
    <div
      className={`${COLS} py-[2px]`}
      title={`${r.label}${r.date ? ` · ${r.date}` : ""}${r.change5 != null ? ` · 5 days ${chg(r.change5, r.unit)}` : ""}`}
    >
      <span className={`truncate text-left ${indent ? "pl-3 text-bb-text-sec" : "text-bb-text"}`}>
        {r.short ?? r.label}
        {lag && <span className="text-[8px] text-amber-400"> {lag}</span>}
        {r.estimated && (
          <span
            className="text-[8px] text-amber-400"
            title="FRED has not published this session: last TIPS print + change in nominal − change in breakeven"
          >
            {" "}
            EST
          </span>
        )}
      </span>
      <span className="font-bold text-bb-text">{level(r)}</span>
      <span
        className={
          r.roll_day || r.change == null || r.change === 0
            ? "text-bb-text-sec"
            : r.change > 0
              ? "text-bb-down-soft"
              : "text-bb-up-soft"
        }
        title={
          r.roll_day ? "The futures contract changed this session: move not counted" : undefined
        }
      >
        {r.roll_day ? "ROLL" : chg(r.change, r.unit)}
      </span>
      <span className={hot ? "font-bold text-amber-400" : "text-bb-text-sec"}>
        {r.z1 == null ? "" : signed(r.z1, 1, "σ")}
      </span>
      <span className={high ? "font-bold text-amber-400" : "text-bb-text-sec"}>
        {r.pctile_1y?.toFixed(0) ?? ""}
      </span>
    </div>
  );
}

function Header({ title }: { title: string }) {
  return (
    <div className={`${COLS} pb-1 text-[8px] text-bb-text-sec opacity-75`}>
      <span className="text-left">{title}</span>
      <span>LEVEL</span>
      <span>1 DAY</span>
      <span title="How unusual the day's move is, in standard deviations">MOVE</span>
      <span title="Percentile of the level within its last year">PCT</span>
    </div>
  );
}

/** Nominal = real + breakeven, per tenor, with the split of today's move. */
export function RealRates({ rows }: { rows: DecompRow[] | undefined }) {
  const by = new Map((rows ?? []).map((r) => [r.key, r]));
  const tenors = [
    { t: "5Y", n: by.get("UST5Y"), r: by.get("REAL5"), b: by.get("BE5") },
    { t: "10Y", n: by.get("UST10Y"), r: by.get("REAL10"), b: by.get("BE10") },
  ];
  return (
    <div className="font-mono text-[10px] tabular-nums">
      <Sub>Real rates: yield = real rate + expected inflation (BE)</Sub>
      {!rows?.length && <span className="text-amber-400">NO DATA</span>}
      {rows?.length ? <Header title="TREASURY" /> : null}
      {tenors.map(({ t, n, r, b }) => {
        const dr = r?.change ?? null;
        const db = b?.change ?? null;
        // Only split a move whose three legs are the same session — intraday
        // nominal against yesterday's TIPS print is two different days.
        const sameDay = !!n?.date && n.date === r?.date && n.date === b?.date;
        const split =
          sameDay && dr != null && db != null && n?.change
            ? Math.abs(dr) >= Math.abs(db)
              ? "The real rate moved it"
              : "Expected inflation moved it"
            : null;
        return (
          <div key={t} className="pb-1.5">
            {n && <Row r={n} />}
            {r && <Row r={r} indent refDate={n?.date} />}
            {b && <Row r={b} indent refDate={n?.date} />}
            {split && <div className="pl-3 text-[9px] text-bb-text">{split}</div>}
          </div>
        );
      })}
    </div>
  );
}

const SPREADS = new Set(["BRENT_WTI", "DIESEL_CRACK", "GAS_CRACK", "CRACK_321"]);

/** Crude, products and the margins between them. */
export function EnergySpreads({ rows }: { rows: DecompRow[] | undefined }) {
  return (
    <div className="font-mono text-[10px] tabular-nums">
      <Sub>Crude, fuel and the margin between them ($/bbl)</Sub>
      {rows?.length ? (
        <>
          <Header title="FUTURES" />
          {rows.map((r) => (
            <Row key={r.key} r={r} indent={SPREADS.has(r.key)} />
          ))}
        </>
      ) : (
        <span className="text-amber-400">NO DATA</span>
      )}
    </div>
  );
}
