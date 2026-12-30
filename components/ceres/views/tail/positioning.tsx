"use client";

/**
 * POSITIONING — who holds the futures (CFTC Commitments of Traders).
 *
 * The FLOW / POSITIONING dimension infers positioning from price (RSI, volume,
 * Fear & Greed). This panel shows the positions themselves: net of leveraged
 * funds (managed money for commodities) and asset managers as % of open
 * interest, placed within their own 3-year range.
 *
 * Context, not a trigger: a crowded book is the fuel for a forced unwind, but
 * it can stay crowded for months. The matching `cot_crowding` signal is shown
 * in its dimension card and NOT counted in the risk level: the 2026-09-25
 * backtest (backtest-idea/06_cot_crowding) found it WEAK against SPY tail days —
 * some flag is lit most weeks. Weekly and 3 days late by design — the header
 * says so.
 */

import {
  type CotContract,
  type CotGroupStats,
  cotExtreme,
  fmtContracts,
  useCotSnapshot,
} from "../../hooks/useCot";
import { errorText } from "../../lib/api";
import { Card } from "../portfolio/ui/Section";
import { Waiting, colors, md, signed } from "./ui";

const CLASS_ORDER: CotContract["class"][] = ["rates", "vol", "equity", "fx", "crypto", "commod"];
const CLASS_LABEL: Record<CotContract["class"], string> = {
  rates: "RATES",
  vol: "VOL",
  equity: "EQUITY",
  fx: "FX",
  crypto: "CRYPTO",
  commod: "COMMOD",
};

const COLS =
  "grid grid-cols-[84px_44px_minmax(0,1fr)_44px_minmax(0,1fr)] items-center gap-x-2 md:grid-cols-[96px_46px_minmax(0,1fr)_46px_minmax(0,1fr)_38px]";

const NOTE =
  "Net position as a share of open interest; the dot is where that stands within the contract's own last three years, 0 = most short, 100 = most long. Amber = crowded: percentile at 5 or below, 95 or above, or z of 2 or more. A crowded book is fuel for a forced unwind, but it can stay crowded for months: against SPY tail days the flag tested WEAK (2026-09-25), it is on most weeks. Funds short Treasuries are mostly the hedge leg of the basis trade, not a bet on falling prices. Positions are normally as of Tuesday, released Friday 15:30 ET.";

/** Net % of open interest, then its place in the three-year range. */
function Group({ g, who }: { g: CotGroupStats | undefined; who: string }) {
  if (!g) {
    return (
      <>
        <span className="text-right text-bb-text-dim">—</span>
        <span />
      </>
    );
  }
  const ex = cotExtreme(g);
  const dot = ex ? "bg-amber-400" : "bg-bb-text-sec";
  const title = `${who}: net ${fmtContracts(g.net)} contracts · week ${fmtContracts(g.d_net)} · z ${g.z ?? "—"} · percentile ${g.pct ?? "—"} of ${g.n} weeks · traders long ${g.traders_long ?? "—"}, short ${g.traders_short ?? "—"}`;
  return (
    <>
      <span
        className={`text-right tabular-nums ${ex ? "font-bold text-amber-400" : "text-bb-text-sec"}`}
        title={title}
      >
        {signed(g.net_oi, 0, "%")}
      </span>
      <span className="relative block h-[10px]" title={title}>
        <span className="absolute inset-x-0 top-1/2 h-px bg-bb-border" />
        <span className="absolute left-1/2 top-[2px] h-[6px] w-px bg-bb-border" />
        {g.pct != null && (
          <>
            {/* Beside the dot, not in it: a round chip with text inside loses its fill (globals.css). */}
            <span className="sr-only">percentile {Math.round(g.pct)}</span>
            <span
              className={`absolute top-1/2 h-[7px] w-[7px] -translate-x-1/2 -translate-y-1/2 rounded-full ${dot}`}
              style={{ left: `${g.pct}%` }}
            />
          </>
        )}
      </span>
    </>
  );
}

export function PositioningPanel({ enabled = true }: { enabled?: boolean }) {
  const { data, isLoading, error } = useCotSnapshot(enabled);
  if (isLoading || !data) {
    return <Waiting title="WHO IS CROWDED" error={error ? errorText(error) : null} />;
  }
  if (!data.contracts?.length) {
    return (
      <Waiting
        title="WHO IS CROWDED"
        error={
          data.status?.running
            ? "first pull of the CFTC history, about a minute"
            : (data.status?.last_error ?? "CFTC did not answer")
        }
      />
    );
  }

  const behind =
    data.as_of && data.status?.expected_as_of && data.as_of < data.status.expected_as_of;
  const rows = [...data.contracts].sort(
    (a, b) => CLASS_ORDER.indexOf(a.class) - CLASS_ORDER.indexOf(b.class)
  );

  return (
    <Card
      title="WHO IS CROWDED"
      sub={
        <>
          CFTC futures positions of {md(data.as_of)}
          {behind && (
            <span className="text-amber-400"> · {md(data.status.expected_as_of)} is due</span>
          )}
        </>
      }
      note={NOTE}
      colors={colors}
    >
      <div className="font-mono text-[10px]">
        <div className="pb-3">
          {data.flags.length === 0 ? (
            <span className="text-bb-text-sec">Nobody is at an extreme of three years</span>
          ) : (
            data.flags.map((f) => (
              <div key={`${f.id}-${f.contract}`} className="py-[1px]" title={f.why}>
                <b className="text-amber-400">{f.contract_label}</b> {f.label}{" "}
                <span className="text-bb-text-sec">
                  · z {signed(f.z, 1)} · percentile {Math.round(f.pct)}
                </span>
              </div>
            ))
          )}
        </div>
        <div className={`${COLS} pb-1 text-[8px] text-bb-text-sec opacity-75`}>
          <span />
          <span className="text-right">FUNDS</span>
          <span className="flex justify-between">
            <span>most short</span>
            <span>most long</span>
          </span>
          <span className="text-right">ASSET M.</span>
          <span className="flex justify-between">
            <span>most short</span>
            <span>most long</span>
          </span>
          <span
            className="hidden text-right md:block"
            title="Gross short of the four largest traders, % of open interest"
          >
            TOP 4 S
          </span>
        </div>
        {rows.map((c, i) => (
          <div key={c.code}>
            {(i === 0 || rows[i - 1].class !== c.class) && (
              <div className="pt-1 text-[8px] text-bb-text-sec opacity-60">
                {CLASS_LABEL[c.class]}
              </div>
            )}
            <div className={`${COLS} py-[1px]`}>
              <span className="truncate" title={`Open interest ${fmtContracts(c.oi)}`}>
                {c.label}
              </span>
              <Group
                g={c.groups[c.focus]}
                who={c.focus === "mm" ? "Managed money" : "Leveraged funds"}
              />
              <Group g={c.groups.am} who="Asset managers" />
              <span className="hidden text-right tabular-nums text-bb-text-sec md:block">
                {c.conc4_short == null ? "—" : `${c.conc4_short.toFixed(0)}%`}
              </span>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}
