"use client";

/**
 * OPT → TAPE · HEDGE CHECK → POWER: how much weight the hedge check can bear
 * (`/api/tape/{symbol}/hedge-power`, `backend/analytics/hedge_power.py`, Rust
 * kernel `bt_native.hedgesim`). A Monte Carlo of a bar model calibrated on the
 * stock's own recorded days: how often the check says "convention" with no gamma
 * difference (false alarm), with a given share of the convention's hedge reaching
 * this tape (power), and with momentum that rises on short-gamma days alone
 * (confound); plus a permutation of the real days' labels. Context, never a trade.
 */

import { useQuery } from "@tanstack/react-query";
import { useAtomValue } from "jotai";
import { useEffect, useState } from "react";
import { tapeSourceAtom } from "../../atoms";
import { usRegularSessionOpen } from "../../lib/options-live";
import type { ceresColors } from "../../lib/theme-config";
import type { TapeGexBy } from "./tape-panel";

type Colors = typeof ceresColors.dark;

const ACCENT = "#FF9800";
const POS = "#26A69A";
const LS_OPEN = "bloomberg_opt_tape_power";

export interface PowerRow {
  days: number;
  studies: number;
  pReject: number | null;
  meanDiff: number | null;
  sdDiff: number | null;
  meanT: number | null;
}

export interface PowerScenario {
  name: string;
  kind: "falseAlarm" | "power" | "confound";
  byDays: PowerRow[];
  daysNeeded: number | null;
  share?: number;
  alpha?: number;
  gamma?: number;
  kappaShift?: number;
}

export interface HedgePower {
  symbol: string;
  engine: "rust" | "numpy";
  studies: number;
  tCrit: number;
  target: number;
  daysUsed: number;
  groupDays: { long: number; short: number; unknown: number };
  minDays: number;
  calibration: {
    lam: number;
    sig_e: number;
    rho: number;
    sig_n: number;
    kappa: number;
    gamma: number | null;
    bars: number;
    days: number;
    rows: number;
    hedgeShareOfVolume: number | null;
    gexDays: number;
    real: { b: number; seB: number; c: number; seC: number; sdF: number; sdR: number };
  } | null;
  check: {
    days: number;
    b: number | null;
    c: number | null;
    sdF: number | null;
    sdR: number | null;
    clippedShare: number;
  } | null;
  scenarios: PowerScenario[];
  detectable: { days: number; share: number | null }[];
  permutation: {
    t: number;
    perms: number;
    p: number;
    distinctLabelings: number;
    pFloor: number;
    longDays: number;
    shortDays: number;
  } | null;
  notes: string[];
  model: string;
  reading: string;
}

/** null = nothing stored for the symbol yet. */
export function useHedgePower(
  symbol: string | null,
  bar: number,
  flow: "all" | "quote",
  gex: TapeGexBy,
  enabled = true
) {
  const source = useAtomValue(tapeSourceAtom);
  return useQuery<HedgePower | null, Error>({
    queryKey: ["tape", "hedge-power", symbol, bar, flow, gex, source],
    queryFn: async ({ signal }) => {
      const qs = new URLSearchParams({ symbol: symbol ?? "", bar: String(bar), flow, gex, source });
      const res = await fetch(`/api/tape/hedge-power?${qs}`, { signal });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error ?? `Power failed (${res.status})`);
      return body.empty ? null : (body as HedgePower);
    },
    enabled: !!symbol && enabled,
    staleTime: 30 * 60_000,
    refetchInterval: () => (usRegularSessionOpen(new Date()) ? 30 * 60_000 : false),
    retry: false,
  });
}

const pct = (v: number | null | undefined, dp = 0) =>
  v == null || !Number.isFinite(v) ? "—" : `${(v * 100).toFixed(dp)}%`;
const num = (v: number | null | undefined, dp = 3) =>
  v == null || !Number.isFinite(v) ? "—" : v.toFixed(dp);
const shareLabel = (s: number) => `${+(s * 100).toPrecision(2)}%`;

function cellColor(s: PowerScenario, p: number | null, target: number, colors: Colors) {
  if (p == null) return colors.textSecondary;
  if (s.kind === "power") return p >= target ? POS : colors.text;
  // a false alarm or a confound that passes often is the warning here
  return p > 0.05 ? ACCENT : colors.textSecondary;
}

function rowLabel(s: PowerScenario) {
  if (s.kind === "falseAlarm") return "NO Γ DIFF";
  if (s.kind === "confound") return "MOMENTUM";
  return `HEDGE ${shareLabel(s.share ?? 0)}`;
}

function rowTitle(s: PowerScenario) {
  if (s.kind === "falseAlarm")
    return "No hedging on either side: how often the check still says 'convention' (a fair test ≈ 2–3%)";
  if (s.kind === "confound")
    return `No hedging; short-gamma days carry momentum κ + ${num(s.kappaShift, 4)}: how often that alone passes for hedging`;
  return `Long days +γ, short days −γ with ${shareLabel(s.share ?? 0)} of the convention's hedge reaching this tape, closed at α = ${s.alpha} a bar`;
}

export function TapePower({
  symbol,
  bar,
  flow,
  gexBy,
  colors,
}: {
  symbol: string;
  bar: number;
  flow: "all" | "quote";
  gexBy: TapeGexBy;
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
  const q = useHedgePower(symbol, bar, flow, gexBy, open);
  const pw = q.data ?? null;
  const sec = { color: colors.textSecondary };
  const cal = pw?.calibration;
  const ds = pw?.scenarios[0]?.byDays.map((r) => r.days) ?? [];
  const have = pw ? Math.min(pw.groupDays.long, pw.groupDays.short) : 0;
  const at = (d: number) => pw?.detectable.find((x) => x.days === d)?.share;

  return (
    <div className="px-2 py-1.5 space-y-1 border-b" style={{ borderColor: colors.border }}>
      <div className="flex items-center gap-2">
        <span className="font-bold" style={{ color: ACCENT }}>
          POWER
        </span>
        <span style={sec}>
          how often the check would see it · Monte Carlo
          {pw ? ` ${pw.studies}× · ${pw.engine}` : ""}
        </span>
        <button
          type="button"
          className="ml-auto"
          aria-pressed={open}
          onClick={() => setOpen((o) => !o)}
          style={{ color: open ? ACCENT : colors.textSecondary }}
          title="Show or hide the power study"
        >
          {open ? "HIDE" : "SHOW"}
        </button>
      </div>
      {!open ? null : q.isPending ? (
        <div style={sec}>Simulating…</div>
      ) : q.error ? (
        <div style={sec}>Power unavailable. {q.error.message}</div>
      ) : !pw ? (
        <div style={sec}>No prints recorded yet.</div>
      ) : (
        <>
          {pw.notes.map((n) => (
            <div key={n} style={{ color: ACCENT }}>
              {n}
            </div>
          ))}
          {pw.scenarios.length > 0 && (
            <table className="w-full text-[10px] tabular-nums">
              <thead>
                <tr style={sec}>
                  <th
                    className="text-left font-normal"
                    title={`Share of simulated studies with t > ${pw.tCrit} (short − long, one-sided), by days a group`}
                  >
                    P(t &gt; {pw.tCrit}) · DAYS / GROUP
                  </th>
                  {ds.map((d) => (
                    <th
                      key={d}
                      className="text-right font-normal"
                      style={{ color: have >= d ? ACCENT : undefined }}
                      title={have >= d ? `Both groups have ${d}+ real days` : undefined}
                    >
                      {d}D
                    </th>
                  ))}
                  <th className="text-right font-normal" title="Days a group before 80%">
                    80% AT
                  </th>
                </tr>
              </thead>
              <tbody>
                {pw.scenarios.map((s) => (
                  <tr key={s.name}>
                    <td title={rowTitle(s)} style={{ color: colors.text }}>
                      {rowLabel(s)}
                    </td>
                    {s.byDays.map((r) => (
                      <td
                        key={r.days}
                        className="text-right"
                        style={{ color: cellColor(s, r.pReject, pw.target, colors) }}
                        title={`mean short − long ${num(r.meanDiff, 4)} ± ${num(r.sdDiff, 4)} · mean t ${num(r.meanT, 1)} · ${r.studies} studies`}
                      >
                        {pct(r.pReject)}
                      </td>
                    ))}
                    <td className="text-right" style={sec}>
                      {s.daysNeeded == null ? `>${ds[ds.length - 1] ?? ""}` : `${s.daysNeeded}D`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {pw.detectable.length > 0 && (
            <div>
              <span style={sec}>SEES ≥80% WITH </span>
              {[20, 60].map((d, i) => (
                <span key={d}>
                  {i > 0 && <span style={sec}> · </span>}
                  {at(d) == null ? "—" : `≥${shareLabel(at(d) as number)}`}
                  <span style={sec}> of the convention&apos;s hedge at {d}D</span>
                </span>
              ))}
            </div>
          )}
          {pw.permutation && (
            <div title="The real days' long / short labels shuffled: share of shuffles with t at least the observed one">
              <span style={sec}>PERMUTATION </span>t {num(pw.permutation.t, 2)} · p{" "}
              {num(pw.permutation.p, 3)}
              <span style={sec}>
                {" "}
                · {pw.permutation.longDays}L / {pw.permutation.shortDays}S days ·{" "}
                {pw.permutation.distinctLabelings.toLocaleString()} labelings (p ≥{" "}
                {num(pw.permutation.pFloor, 4)})
              </span>
            </div>
          )}
          {cal && pw.check && (
            <div
              style={sec}
              title="Bar model fitted to the stored days; the null simulated and measured the same way"
            >
              CALIBRATED {cal.days}D · {cal.rows} bars · λ {num(cal.lam, 2)} · σe{" "}
              {num(cal.sig_e, 2)} · ρ {num(cal.rho)} · σn {num(cal.sig_n)} · κ {num(cal.kappa, 4)} ·
              γ {num(cal.gamma, 3)} · REAL b {num(cal.real.b, 4)} c {num(cal.real.c)} sd f{" "}
              {num(cal.real.sdF)} sd r {num(cal.real.sdR, 2)} → SIM b {num(pw.check.b, 4)} c{" "}
              {num(pw.check.c)} sd f {num(pw.check.sdF)} sd r {num(pw.check.sdR, 2)}
            </div>
          )}
          <div className="text-[10px]" style={sec}>
            {pw.reading}
          </div>
          <div className="text-[10px]" style={sec}>
            {pw.model}
          </div>
        </>
      )}
    </div>
  );
}
