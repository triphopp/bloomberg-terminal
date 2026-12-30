"use client";

/**
 * SECTOR ROTATION — where the US sector complex's turnover is moving.
 *
 * Called ROTATION and not FLOW on purpose. Every buy is a sale, so a share of
 * dollar volume says where attention concentrated, never that money entered a
 * sector on net. The one measure that would earn the word "flow" is
 * creation/redemption, which nobody publishes as history — so the app records
 * the AUM of the eleven funds itself, and the footer says how long that record
 * has been running. Until it has two days there is nothing to show, and saying
 * so is better than dressing turnover up as flow.
 *
 * What it is here to answer for TAIL: is the tape moving toward the sectors
 * people hold while de-risking. That is one number — the tilt — and the rows
 * below it are the evidence, not the point.
 */

import { useQuery } from "@tanstack/react-query";
import { apiGet, errorText } from "../../lib/api";
import { Card, LedgerRow } from "../portfolio/ui/Section";
import { TONE_TEXT, type Tone, Waiting, colors, signed } from "./ui";

interface TiltRow {
  symbol: string;
  name: string;
  bucket: "defensive" | "cyclical" | "unaligned";
  share_pct: number | null;
  delta_bp: number | null;
  z: number | null;
  rel_return_bp: number | null;
  quadrant: string | null;
  mom_dir: string | null;
}

interface TiltData {
  as_of: string | null;
  window_days: number;
  bench: string;
  basis: string;
  basis_note: string;
  tilt: {
    state: string | null;
    tone: Tone;
    bp: number | null;
    z: number | null;
    band_bp: number;
    rule: string;
    defensive: string[];
    cyclical: string[];
    unaligned: string[];
  };
  rows: TiltRow[];
  quadrants: Record<string, number>;
  breadth: { above_bench: number; total: number };
  aum: {
    available: boolean;
    days_stored?: number;
    window_days?: number;
    first_day?: string | null;
    last_day?: string | null;
    note?: string;
    rows?: {
      symbol: string;
      aum: number;
      flow_shares_method: number | null;
      flow_return_method: number | null;
    }[];
    coverage?: { days: number; first: string | null; last: string | null };
    error?: string;
  };
  error?: string;
}

/** Defensive money is the risk-off side, so it reads red the way a lit signal
 *  does; cyclical is green. The colour is about what the move MEANS for tail
 *  risk, not about whether the number is positive. */
const BUCKET: Record<TiltRow["bucket"], { fill: string; text: string; word: string }> = {
  defensive: { fill: "bg-bb-down-soft", text: "text-bb-down-soft", word: "defensive" },
  cyclical: { fill: "bg-bb-up-soft", text: "text-bb-up-soft", word: "cyclical" },
  unaligned: { fill: "bg-bb-text-sec", text: "text-bb-text-sec", word: "neither side" },
};

export function useSectorRotation(window = 20) {
  return useQuery<TiltData>({
    queryKey: ["tail-sector-rotation", window],
    queryFn: () => apiGet(`/api/rotation/tilt?window=${window}`),
    staleTime: 15 * 60_000,
    refetchInterval: 30 * 60_000,
  });
}

const bp = (v: number | null | undefined) => signed(v == null ? null : Math.round(v), 0, " bp");

const NOTE =
  "Bars: change in each sector ETF's share of the group's traded value against the window before. Every buy is a sale, so this says where trading concentrated, never that money came in. Net creation of ETF shares is the real flow; nobody publishes its history, so this app has recorded the funds' size itself since it began. No backtest; not counted in the risk level.";

export function SectorRotationPanel({ window = 20 }: { window?: number }) {
  const { data, isLoading, error } = useSectorRotation(window);
  if (isLoading || !data) {
    return <Waiting title="WHERE TRADING MOVED" error={error ? errorText(error) : null} />;
  }
  if (data.error || !data.rows?.length) {
    return <Waiting title="WHERE TRADING MOVED" error={data.error ?? "no sectors came back"} />;
  }

  const t = data.tilt;
  // One scale for every bar, so the rows are comparable to each other.
  const scale = Math.max(1, ...data.rows.map((r) => Math.abs(r.delta_bp ?? 0)));
  const days = data.aum?.coverage?.days ?? data.aum?.days_stored ?? 0;
  const flows = data.aum?.available
    ? (data.aum.rows ?? [])
        .slice(0, 2)
        .map(
          (f) =>
            `${f.symbol} ${signed((f.flow_shares_method ?? f.flow_return_method ?? 0) / 1e6, 0, "M")}`
        )
        .join(" · ")
    : "";

  return (
    <Card
      title="WHERE TRADING MOVED"
      sub={`US sectors · share of traded value, ${data.window_days} sessions`}
      note={NOTE}
      colors={colors}
    >
      <div className="font-mono text-[10px]">
        <div className="pb-3" title={t.rule}>
          Tilt <b className={TONE_TEXT[t.tone ?? "unknown"]}>{t.state ?? "NO DATA"}</b>
          {t.bp != null && (
            <span className="text-bb-text-sec">
              {" "}
              · {bp(Math.abs(t.bp)).replace("+", "")} toward {t.bp > 0 ? "defensive" : "cyclical"}{" "}
              sectors
              {t.z != null && ` · z ${signed(t.z, 1)} of a year`}
            </span>
          )}
        </div>
        {data.rows.map((r) => {
          const d = r.delta_bp ?? 0;
          const w = `${(Math.abs(d) / scale) * 50}%`;
          const b = BUCKET[r.bucket];
          return (
            <div
              key={r.symbol}
              className="grid grid-cols-[34px_minmax(80px,150px)_minmax(0,1fr)_58px] items-center gap-x-2 py-[2px]"
              title={`${r.name}, ${b.word} · ${r.share_pct ?? "—"}% of the group's traded value · z ${r.z ?? "—"} · return against ${data.bench} ${bp(r.rel_return_bp)} · RRG ${r.quadrant ?? "—"}`}
            >
              <span className="text-bb-text-sec">{r.symbol}</span>
              <span className="truncate">{r.name}</span>
              <span className="relative block h-[8px]">
                <span className="absolute inset-y-0 left-1/2 w-px bg-bb-border" />
                <span
                  className={`absolute inset-y-[1px] ${b.fill}`}
                  style={d >= 0 ? { left: "50%", width: w } : { right: "50%", width: w }}
                />
              </span>
              <span className={`text-right tabular-nums ${b.text}`}>{bp(r.delta_bp)}</span>
            </div>
          );
        })}
        <div className="flex gap-4 pb-2 pt-1 text-[8px] text-bb-text-sec">
          <span>
            <span className="text-bb-down-soft">■</span> defensive
          </span>
          <span>
            <span className="text-bb-up-soft">■</span> cyclical
          </span>
          <span>
            <span className="text-bb-text-sec">■</span> neither
          </span>
        </div>
        <LedgerRow
          label={`Sectors ahead of ${data.bench}`}
          value={`${data.breadth.above_bench} of ${data.breadth.total}`}
          rule
          colors={colors}
        />
        <LedgerRow
          label="Rotation map (RRG)"
          value={["Leading", "Improving", "Weakening", "Lagging"]
            .map((q) => `${q} ${data.quadrants[q] ?? 0}`)
            .join(" · ")}
          colors={colors}
        />
        <LedgerRow
          label="Net ETF creation, $"
          hint={`recorded ${days} days`}
          value={flows || "not enough days yet"}
          colors={colors}
        />
      </div>
    </Card>
  );
}
