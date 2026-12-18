"use client";

/**
 * OPT → TAPE · HEDGE CHECK → DEALER SIGN: the probability that dealers were net
 * long gamma on each recorded day (`/api/tape/{symbol}/dealer-posterior`,
 * `backend/analytics/dealer_posterior.py`, Rust `bt_native.hedgesim.day_b`).
 * Prior = the options (flow-signed GEX, else half way to the convention);
 * posterior = after the stock's own tape; REACH = how much of the dealers'
 * hedging reaches this tape, learnt from all days. Never used to sort the days of
 * the hedge check above (it reads the same b). Context, never a trade.
 */

import { useQuery } from "@tanstack/react-query";
import { useAtomValue } from "jotai";
import { useEffect, useState } from "react";
import { tapeSourceAtom } from "../../atoms";
import { usRegularSessionOpen } from "../../lib/options-live";
import type { ceresColors } from "../../lib/theme-config";

type Colors = typeof ceresColors.dark;

const ACCENT = "#FF9800";
const POS = "#26A69A";
const NEG = "#EF5350";
const LS_OPEN = "bloomberg_opt_tape_posterior";

interface Dist {
  mean: number;
  sd: number;
  pLong: number;
}

export interface PosteriorDay {
  date: string;
  gexNet?: number | null;
  gexGross?: number | null;
  flowNet?: number | null;
  signedShare?: number | null;
  flowPairs?: number | null;
  rows?: number;
  b?: number | null;
  seB?: number | null;
  xConvention?: number;
  xFlow?: number | null;
  prior?: Dist | null;
  posterior?: Dist | null;
  tapeLongVsShort?: number | null;
}

export interface DealerPosterior {
  symbol: string;
  engine: "rust" | "numpy";
  settings: { convWeight: number; flowSd: number; reach: number[]; simDays: number };
  daysUsed: number;
  calibration: { days: number; rows: number; bars: number } | null;
  reach: { share: number; prior: number; posterior: number | null }[];
  days: PosteriorDay[];
  table: { days: number; bars: number; points: number; gammaMax: number } | null;
  notes: string[];
  model: string;
  reading: string;
}

export function useDealerPosterior(
  symbol: string | null,
  bar: number,
  flow: "all" | "quote",
  enabled = true
) {
  const source = useAtomValue(tapeSourceAtom);
  return useQuery<DealerPosterior | null, Error>({
    queryKey: ["tape", "dealer-posterior", symbol, bar, flow, source],
    queryFn: async ({ signal }) => {
      const qs = new URLSearchParams({ symbol: symbol ?? "", bar: String(bar), flow, source });
      const res = await fetch(`/api/tape/dealer-posterior?${qs}`, { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `Dealer sign failed (${res.status})`);
      return body.empty ? null : (body as DealerPosterior);
    },
    enabled: !!symbol && enabled,
    staleTime: 30 * 60_000,
    refetchInterval: () => (usRegularSessionOpen(new Date()) ? 30 * 60_000 : false),
    retry: false,
  });
}

const pct = (v: number | null | undefined, dp = 0) =>
  v == null || !Number.isFinite(v) ? "—" : `${(v * 100).toFixed(dp)}%`;
const sgn = (v: number | null | undefined, dp = 2) =>
  v == null || !Number.isFinite(v) ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(dp)}`;
const shareLabel = (s: number) => (s === 0 ? "0" : `${+(s * 100).toPrecision(2)}%`);

function pColor(p: number | null | undefined, colors: Colors) {
  if (p == null) return colors.textSecondary;
  if (p >= 0.7) return POS;
  if (p <= 0.3) return NEG;
  return colors.text;
}

export function TapePosterior({
  symbol,
  bar,
  flow,
  colors,
}: {
  symbol: string;
  bar: number;
  flow: "all" | "quote";
  colors: Colors;
}) {
  const [open, setOpen] = useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    try {
      return localStorage.getItem(LS_OPEN) !== "0";
    } catch {
      return true;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(LS_OPEN, open ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [open]);
  const q = useDealerPosterior(symbol, bar, flow, open);
  const dp = q.data ?? null;
  const sec = { color: colors.textSecondary };
  const best = dp?.reach.reduce<number | null>(
    (m, r) => (r.posterior != null && (m == null || r.posterior > m) ? r.posterior : m),
    null
  );

  return (
    <div className="px-2 py-1.5 space-y-1 border-b" style={{ borderColor: colors.border }}>
      <div className="flex items-center gap-2">
        <span className="font-bold" style={{ color: ACCENT }}>
          DEALER SIGN
        </span>
        <span style={sec}>
          P(dealers net long Γ) · options prior × tape
          {dp ? ` · ${dp.engine}` : ""}
        </span>
        <button
          type="button"
          className="ml-auto"
          aria-pressed={open}
          onClick={() => setOpen((o) => !o)}
          style={{ color: open ? ACCENT : colors.textSecondary }}
          title="Show or hide the dealer-sign posterior"
        >
          {open ? "HIDE" : "SHOW"}
        </button>
      </div>
      {!open ? null : q.isPending ? (
        <div style={sec}>Computing…</div>
      ) : q.error ? (
        <div style={sec}>Dealer sign unavailable. {q.error.message}</div>
      ) : !dp ? (
        <div style={sec}>No prints recorded yet.</div>
      ) : (
        <>
          {dp.notes.map((n) => (
            <div key={n} style={{ color: ACCENT }}>
              {n}
            </div>
          ))}
          {dp.reach.some((r) => r.posterior != null) && (
            <div
              className="flex flex-wrap gap-x-3 tabular-nums"
              title="Share of the dealers' hedging that reaches this stock's tape — flat prior, posterior from all days"
            >
              <span style={sec}>REACH</span>
              {dp.reach.map((r) => (
                <span key={r.share}>
                  <span style={sec}>{shareLabel(r.share)} </span>
                  <span
                    style={{
                      color: r.posterior != null && r.posterior === best ? ACCENT : colors.text,
                    }}
                  >
                    {pct(r.posterior)}
                  </span>
                </span>
              ))}
            </div>
          )}
          {dp.days.some((d) => d.prior) && (
            <table className="w-full text-[10px] tabular-nums">
              <thead>
                <tr style={sec}>
                  <th className="text-left font-normal">DATE</th>
                  <th
                    className="text-right font-normal"
                    title="Convention net ÷ gross (dealers long calls, short puts)"
                  >
                    CONV x
                  </th>
                  <th
                    className="text-right font-normal"
                    title="Flow-signed net ÷ gross, and the share of the gross gamma resting on signed flow"
                  >
                    FLOW x · s
                  </th>
                  <th className="text-right font-normal" title="P(long) from the options alone">
                    PRIOR
                  </th>
                  <th
                    className="text-right font-normal"
                    title="The day's own slope of next-bar flow on the last move"
                  >
                    b
                  </th>
                  <th
                    className="text-right font-normal"
                    title="P(long) after the day's tape; ± = sd of dealers' net ÷ gross"
                  >
                    POSTERIOR
                  </th>
                </tr>
              </thead>
              <tbody>
                {dp.days.map((d) => (
                  <tr key={d.date}>
                    <td style={{ color: colors.text }}>{d.date}</td>
                    <td className="text-right">{sgn(d.xConvention)}</td>
                    <td className="text-right">
                      {d.xFlow == null ? (
                        <span style={sec}>—</span>
                      ) : (
                        <>
                          {sgn(d.xFlow)}
                          <span style={sec}> · {pct(d.signedShare)}</span>
                        </>
                      )}
                    </td>
                    <td className="text-right" style={{ color: pColor(d.prior?.pLong, colors) }}>
                      {pct(d.prior?.pLong)}
                    </td>
                    <td className="text-right">{sgn(d.b, 4)}</td>
                    <td
                      className="text-right"
                      style={{ color: pColor(d.posterior?.pLong, colors) }}
                    >
                      {pct(d.posterior?.pLong)}
                      <span style={sec}>{d.posterior ? ` ±${d.posterior.sd.toFixed(2)}` : ""}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="text-[10px]" style={sec}>
            {dp.reading}
          </div>
          <div className="text-[10px]" style={sec}>
            {dp.model}
          </div>
        </>
      )}
    </div>
  );
}
