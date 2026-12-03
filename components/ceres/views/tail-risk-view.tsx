"use client";

/**
 * TAIL — Risk Monitor v2.
 *
 * Reads /api/tail-risk/signals, which reports six risk *dimensions* rather than
 * a flat list of signals. The point of the grouping is diagnostic: knowing that
 * three VIX signals are lit tells you far less than knowing whether the stress
 * is confined to equity vol or has also reached credit, cross-asset vol and
 * correlation.
 *
 * Signals are tri-state. `unknown` means the data behind it could not be
 * verified and is rendered as such — never as a quiet "—" that reads like calm.
 *
 * Macro context (FOMC/CPI/NFP/PCE/GDP calendar, Fed, curve, regime) sits beside
 * the dimensions and is NOT counted in the risk level. Inside an event window
 * the VIX signals carry an EVENT tag: a vol bid into a scheduled release is the
 * market pricing that release, not independent evidence of stress.
 */

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, RefreshCw } from "lucide-react";
import {
  Bar,
  BarChart,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  SHAPE_COLOR,
  SHAPE_HINT,
  SHAPE_LABEL,
  termYRange,
  vixTermShape,
} from "../lib/vix-term-shape";
import { CyclePanel } from "./tail/cycle";
import { type Decomposition, EnergySpreadsPanel, RealRatesPanel } from "./tail/decomposition";
import {
  EventStrip,
  KIND_COLOR,
  type MacroEvent,
  MacroPanel,
  MacroReadPanel,
  OilPanel,
  useMacroContext,
} from "./tail/macro-context";
import {
  type EventLogEntry,
  type MarketEvent,
  MarketEventsPanel,
  type RiskBasis,
} from "./tail/market-events";
import { PositioningPanel } from "./tail/positioning";
import { SectorRotationPanel } from "./tail/sector-rotation";

// ── Types ─────────────────────────────────────────────────────────────────────

type SignalState = "on" | "off" | "unknown";
type DimensionStatus = "ALERT" | "WATCH" | "NORMAL" | "UNKNOWN";
type RiskLevel = "HIGH" | "ELEVATED" | "CAUTION" | "NORMAL";

interface SignalStats {
  prec_is: number | null;
  rec_is: number | null;
  fires_is: number | null;
  fires_oos: number | null;
  prec_oos: number | null;
  prec_fwd: number | null;
  edge_fwd_pp: number | null;
  note: string | null;
}

interface Signal {
  id: string;
  label: string;
  dimension: string;
  rule: string;
  why: string;
  state: SignalState;
  active: boolean | null;
  value: number | string | null;
  detail: string | null;
  reason: string | null;
  validated: boolean;
  verdict: string;
  /** false = shown in its card but never counted toward the dimension status */
  counted?: boolean;
  stats: SignalStats | null;
}

interface Dimension {
  id: string;
  label: string;
  question: string;
  status: DimensionStatus;
  on_count: number;
  total: number;
  unknown_count: number;
  degraded: boolean;
  active_signals: string[];
  unknown_signals: string[];
}

interface VolRow {
  name: string;
  description: string;
  value: number | null;
  change_1d: number | null;
  z63: number | null;
  pctile_1y: number | null;
  ok: boolean;
  last_date: string | null;
  source: string | null;
  reason: string | null;
}

interface HistoryItem {
  date: string;
  signals_on: number;
  alert_dimensions: number;
}

interface DataHealth {
  ok: boolean;
  reference_date?: string | null;
  degraded: string[];
  degraded_count?: number;
  unknown_signals?: string[];
  sources?: Record<string, boolean>;
  indices?: { name: string; ok: boolean; reason: string | null; last_date: string | null }[];
}

interface TailRiskData {
  ok: boolean;
  error?: string;
  detail?: string;
  ts: string;
  data_date: string;
  risk_level: RiskLevel;
  risk_level_dimensions?: RiskLevel;
  risk_basis?: RiskBasis;
  events?: MarketEvent[];
  event_log?: EventLogEntry[];
  event_asof?: string | null;
  events_ok?: boolean;
  events_stale_hours?: number | null;
  event_partial?: boolean;
  decomposition?: Decomposition;
  alert_dimensions: string[];
  watch_dimensions: string[];
  dimensions: Dimension[];
  signals: Signal[];
  vol_table: VolRow[];
  vix_term: {
    vix9d: number | null;
    vix: number | null;
    vix3m: number | null;
    vix6m: number | null;
    backwardation_front: boolean | null;
    backwardation_back: boolean | null;
  };
  fear_greed: number | null;
  spy_rsi: number | null;
  sector_regime: string | null;
  sector_corr: number | null;
  crisis_level: number | null;
  dcc_v1_signal: string;
  dcc_v3_signal: string;
  history: HistoryItem[];
  data_health: DataHealth;
}

// ── Palette ───────────────────────────────────────────────────────────────────

const STATUS_COLOR: Record<DimensionStatus, { fg: string; bg: string; border: string }> = {
  ALERT: { fg: "#FF3333", bg: "#1a0000", border: "#4d0000" },
  WATCH: { fg: "#FFAA00", bg: "#151000", border: "#3d2a00" },
  NORMAL: { fg: "#44AA66", bg: "#040a06", border: "#16241a" },
  UNKNOWN: { fg: "#777777", bg: "#0a0a0a", border: "#222222" },
};

const RISK_COLOR: Record<RiskLevel, { fg: string; bg: string }> = {
  HIGH: { fg: "#FF2222", bg: "#1a0000" },
  ELEVATED: { fg: "#FF8800", bg: "#1a0a00" },
  CAUTION: { fg: "#FFCC00", bg: "#1a1500" },
  NORMAL: { fg: "#22CC66", bg: "#001a08" },
};

// ── Helpers ───────────────────────────────────────────────────────────────────

function fmt(v: number | string | null, digits = 2): string {
  if (v == null) return "--";
  if (typeof v === "string") return v;
  return v.toFixed(digits);
}

function signed(v: number | null, digits = 2): string {
  if (v == null) return "--";
  return `${v >= 0 ? "+" : ""}${v.toFixed(digits)}`;
}

// ── VIX term structure curve ── (label: lib/vix-term-shape.ts)────────────────────────────────────────────────

function VixTermCurve({ term }: { term: TailRiskData["vix_term"] }) {
  const pts = [
    { label: "9D", value: term.vix9d },
    { label: "30D", value: term.vix },
    { label: "3M", value: term.vix3m },
    { label: "6M", value: term.vix6m },
  ];
  const usable = pts.filter((p) => p.value != null) as { label: string; value: number }[];
  // The word on the box: BACKWARDATION only when 30D > 3M; a 9D-over-30D
  // kink is FRONT KINK (lib/vix-term-shape.ts). The FRONT/BACK flags below
  // still show each comparison as the backend reports it.
  const shape = vixTermShape(term);
  const inverted = shape === "BACKWARDATION";
  const shapeColor = SHAPE_COLOR[shape];

  const W = 200;
  const H = 66;
  const PAD_X = 18;
  const PAD_Y = 10;

  let path = "";
  let coords: { x: number; y: number; p: { label: string; value: number } }[] = [];
  if (usable.length >= 2) {
    // At least 4 VIX points tall: a 1-point spread must not look like a spike.
    const [min, max] = termYRange(usable.map((p) => p.value));
    const span = max - min || 1;
    coords = usable.map((p, i) => ({
      x: PAD_X + (i * (W - PAD_X * 2)) / (usable.length - 1),
      y: PAD_Y + (1 - (p.value - min) / span) * (H - PAD_Y * 2),
      p,
    }));
    path = coords
      .map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`)
      .join(" ");
  }

  return (
    <div
      className="flex flex-col gap-1 p-2 border"
      style={{
        borderColor: inverted ? "#CC2200" : shape === "FRONT_KINK" ? "#3d2a00" : "#1e1e1e",
        backgroundColor: inverted ? "#140000" : "#070707",
      }}
      title={SHAPE_HINT[shape]}
    >
      <div className="flex items-center justify-between">
        <span style={{ color: "#888", fontSize: 10, letterSpacing: "0.12em" }}>VIX TERM</span>
        <span style={{ color: shapeColor, fontSize: 9, fontWeight: "bold" }}>
          {SHAPE_LABEL[shape]}
        </span>
      </div>

      {coords.length >= 2 ? (
        <svg width="100%" viewBox={`0 0 ${W} ${H}`} style={{ display: "block" }}>
          <title>VIX term structure</title>
          <path d={path} fill="none" stroke={inverted ? "#FF4444" : "#FFD700"} strokeWidth={1.2} />
          {coords.map((c) => (
            <g key={c.p.label}>
              <circle cx={c.x} cy={c.y} r={2} fill={inverted ? "#FF4444" : "#FFD700"} />
              <text
                x={c.x}
                y={c.y - 5}
                textAnchor="middle"
                fill="#CCCCCC"
                style={{ fontSize: 9, fontFamily: "monospace" }}
              >
                {c.p.value.toFixed(1)}
              </text>
              <text
                x={c.x}
                y={H - 1}
                textAnchor="middle"
                fill="#555"
                style={{ fontSize: 9, fontFamily: "monospace" }}
              >
                {c.p.label}
              </text>
            </g>
          ))}
        </svg>
      ) : (
        <div style={{ color: "#555", fontSize: 10, padding: "12px 0", textAlign: "center" }}>
          TERM STRUCTURE UNAVAILABLE
        </div>
      )}

      <div className="flex justify-between" style={{ fontSize: 9 }}>
        <span style={{ color: term.backwardation_front ? "#FFB300" : "#333" }}>
          FRONT {term.backwardation_front == null ? "N/A" : term.backwardation_front ? "INV" : "OK"}
        </span>
        <span style={{ color: term.backwardation_back ? "#FF4444" : "#333" }}>
          BACK {term.backwardation_back == null ? "N/A" : term.backwardation_back ? "INV" : "OK"}
        </span>
      </div>
    </div>
  );
}

// ── Volatility board ──────────────────────────────────────────────────────────

function VolBoard({ rows }: { rows: VolRow[] }) {
  return (
    <div className="flex flex-col gap-1 p-2 border" style={{ borderColor: "#1e1e1e" }}>
      <span style={{ color: "#888", fontSize: 10, letterSpacing: "0.12em" }}>VOL BOARD</span>
      <div
        className="grid items-center"
        style={{ gridTemplateColumns: "48px 1fr 50px 42px 34px", fontSize: 9, color: "#666" }}
      >
        <span>INDEX</span>
        <span className="text-right">LEVEL</span>
        <span className="text-right">Δ1D</span>
        <span className="text-right">Z63</span>
        <span className="text-right">%ILE</span>
      </div>
      {rows.map((r) => {
        const hot = r.z63 != null && r.z63 > 1.5;
        return (
          <div
            key={r.name}
            className="grid items-center"
            style={{
              gridTemplateColumns: "48px 1fr 50px 42px 34px",
              fontSize: 10.5,
              lineHeight: 1.6,
              opacity: r.ok ? 1 : 0.45,
            }}
            title={r.ok ? `${r.description} · ${r.source} · ${r.last_date}` : (r.reason ?? "")}
          >
            <span style={{ color: hot ? "#FF8800" : "#999", fontWeight: hot ? "bold" : "normal" }}>
              {r.name}
            </span>
            {r.ok ? (
              <>
                <span className="text-right" style={{ color: "#FFD700" }}>
                  {fmt(r.value)}
                </span>
                <span
                  className="text-right"
                  style={{
                    color: r.change_1d == null ? "#444" : r.change_1d >= 0 ? "#FF6666" : "#44AA66",
                  }}
                >
                  {signed(r.change_1d)}
                </span>
                <span className="text-right" style={{ color: hot ? "#FF8800" : "#777" }}>
                  {fmt(r.z63)}
                </span>
                <span className="text-right" style={{ color: "#666" }}>
                  {r.pctile_1y == null ? "--" : r.pctile_1y.toFixed(0)}
                </span>
              </>
            ) : (
              <span className="col-span-4 text-right" style={{ color: "#B06000", fontSize: 9 }}>
                NO DATA
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ── Dimension card ────────────────────────────────────────────────────────────

function SignalRow({ sig, eventTag }: { sig: Signal; eventTag?: string | null }) {
  const dot = sig.state === "on" ? "#FF4444" : sig.state === "unknown" ? "#B06000" : "#243024";
  const labelColor =
    sig.state === "on" ? "#FFCC44" : sig.state === "unknown" ? "#8a6a3a" : "#6a6a6a";

  return (
    <div
      className="flex items-center gap-1.5"
      style={{ lineHeight: 1.7 }}
      title={[
        sig.rule,
        sig.why,
        sig.detail,
        sig.validated
          ? `${sig.verdict}${
              sig.stats
                ? ` · IS precision ${((sig.stats.prec_is ?? 0) * 100).toFixed(0)}% · recall ${(
                    (sig.stats.rec_is ?? 0) * 100
                  ).toFixed(0)}%`
                : ""
            }`
          : "UNVALIDATED — ไม่มี backtest",
        sig.counted === false ? "CONTEXT — แสดงเป็นหลักฐาน ไม่นับในสถานะมิติ/risk level" : null,
        sig.reason ? `Unavailable: ${sig.reason}` : null,
      ]
        .filter(Boolean)
        .join("\n")}
    >
      <span
        style={{
          width: 5,
          height: 5,
          borderRadius: "50%",
          backgroundColor: dot,
          flexShrink: 0,
        }}
      />
      <span className="truncate" style={{ color: labelColor, fontSize: 10.5 }}>
        {sig.label}
      </span>

      {sig.counted === false && (
        <span
          style={{ color: "#6a6a6a", fontSize: 8.5, flexShrink: 0 }}
          title="Context only — not counted toward the dimension status or the risk level"
        >
          CTX
        </span>
      )}

      {eventTag && (
        <span
          style={{
            color: "#000",
            backgroundColor: "#FF8800",
            fontSize: 8.5,
            padding: "0 2px",
            flexShrink: 0,
          }}
          title={`Event window: ${eventTag}. ${sig.state === "on" ? "This firing may be the market pricing the event rather than stress." : "Expect this signal to be noisy around the event."}`}
        >
          EVENT
        </span>
      )}

      <span className="ml-auto flex items-center gap-1.5 shrink-0">
        {sig.state === "unknown" ? (
          <span style={{ color: "#B06000", fontSize: 9 }}>NO DATA</span>
        ) : (
          <>
            {sig.value != null && (
              <span style={{ color: "#AAA", fontSize: 10 }}>
                {typeof sig.value === "number" ? sig.value.toFixed(2) : sig.value}
              </span>
            )}
          </>
        )}
      </span>
    </div>
  );
}

function DimensionCard({
  dim,
  signals,
  eventTagFor,
}: {
  dim: Dimension;
  signals: Signal[];
  eventTagFor: (id: string) => string | null;
}) {
  const c = STATUS_COLOR[dim.status];
  const members = signals.filter((s) => s.dimension === dim.id);

  return (
    <div
      className="flex flex-col p-2 border"
      style={{ borderColor: c.border, backgroundColor: c.bg }}
      title={dim.question}
    >
      <div className="flex items-center gap-2">
        <span style={{ color: c.fg, fontSize: 11, fontWeight: "bold", letterSpacing: "0.1em" }}>
          {dim.label}
        </span>
        <span style={{ color: c.fg, fontSize: 9 }}>{dim.status}</span>
        <span className="ml-auto" style={{ color: "#666", fontSize: 9 }}>
          {dim.on_count}/{dim.total}
          {dim.degraded ? ` · ${dim.unknown_count} ?` : ""}
        </span>
      </div>

      <div className="flex flex-col" style={{ borderTop: "1px solid #141414", paddingTop: 2 }}>
        {members.map((s) => (
          <SignalRow key={s.id} sig={s} eventTag={eventTagFor(s.id)} />
        ))}
      </div>
    </div>
  );
}

// ── History ───────────────────────────────────────────────────────────────────

/**
 * The two downloads behind the chart. SIGNALS = the 13 series signals rebuilt
 * day by day from their daily data (years back, same frames as the chart);
 * BOARD = the whole board as recorded once per market date, the only history
 * of credit / DCC / regime / events / the risk level (backend/tail_snapshots.py).
 */
function HistoryExports() {
  const { data } = useQuery<{ count: number; first: string | null; last: string | null }>({
    queryKey: ["tail-risk", "snapshots", "summary"],
    queryFn: () => fetch("/api/tail-risk/snapshots/summary").then((r) => r.json()),
    staleTime: 10 * 60_000,
  });
  const link = { color: "#33DDFF", fontSize: 9, letterSpacing: "0.08em" } as const;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5" style={{ fontSize: 9 }}>
      <a
        href="/api/tail-risk/history"
        download
        style={link}
        title="ทุกวันที่มีข้อมูล (vol 5 ปี · SPY/AGG 2 ปี): สัญญาณ 13 ตัว 1/0/ว่าง=ยังไม่มีข้อมูล + ค่าที่ใช้ตัดสิน — คำนวณจากกฎและข้อมูลชุดเดียวกับกราฟ"
      >
        DOWNLOAD SIGNALS CSV
      </a>
      <a
        href="/api/tail-risk/snapshots"
        download
        style={link}
        title="กระดานทั้งหมดที่บันทึกไว้ วันละแถว: risk level, events, credit, DCC, regime, Fear & Greed และทุกสัญญาณ — ย้อนหลังไม่ได้ เริ่มนับจากวันที่เริ่มบันทึก"
      >
        DOWNLOAD BOARD CSV
      </a>
      <span style={{ color: "#555" }}>
        {data == null
          ? ""
          : data.count
            ? `board recorded ${data.count} day${data.count === 1 ? "" : "s"} since ${data.first}`
            : "board recording starts today"}
      </span>
    </div>
  );
}

function HistoryChart({ history, events }: { history: HistoryItem[]; events: MacroEvent[] }) {
  // Only high-impact events, and only on dates the chart actually has a bar for
  // — a category axis silently drops a ReferenceLine whose x is not a category.
  const dates = new Set(history.map((h) => h.date));
  const marks = events.filter((e) => e.impact === "high" && dates.has(e.date));
  return (
    <ResponsiveContainer width="100%" height={78}>
      <BarChart data={history} barSize={2} margin={{ top: 2, right: 2, bottom: 0, left: -24 }}>
        <XAxis
          dataKey="date"
          tickFormatter={(d: string) => d.slice(5)}
          tick={{ fill: "#3a3a3a", fontSize: 9 }}
          interval={19}
          axisLine={false}
          tickLine={false}
        />
        <YAxis
          tick={{ fill: "#3a3a3a", fontSize: 9 }}
          axisLine={false}
          tickLine={false}
          allowDecimals={false}
        />
        <Tooltip
          contentStyle={{ backgroundColor: "#0d0d0d", border: "1px solid #2a2a2a", fontSize: 11 }}
          labelStyle={{ color: "#888" }}
          // The bars are coloured only through <Cell>, so the series has no colour and
          // recharts would draw this line black on the dark box.
          itemStyle={{ color: "#ddd" }}
          formatter={(v: number, name: string) => [
            v,
            name === "signals_on" ? "Signals on" : "Alert dimensions",
          ]}
        />
        {marks.map((e) => (
          <ReferenceLine
            key={`${e.date}-${e.kind}`}
            x={e.date}
            stroke={KIND_COLOR[e.kind]}
            strokeOpacity={0.45}
            strokeDasharray="2 2"
          />
        ))}
        <Bar dataKey="signals_on" radius={[1, 1, 0, 0]}>
          {history.map((h) => (
            <Cell
              key={h.date}
              fill={
                h.alert_dimensions >= 2
                  ? "#FF3333"
                  : h.alert_dimensions === 1
                    ? "#FF8800"
                    : "#3a5540"
              }
            />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

// ── Data health strip ─────────────────────────────────────────────────────────

function HealthStrip({ health, signals }: { health: DataHealth; signals: Signal[] }) {
  const unknown = signals.filter((s) => s.state === "unknown");
  if (unknown.length === 0) return null;

  const bySignal = unknown.map((s) => `${s.label}: ${s.reason ?? "unavailable"}`);
  const downSources = Object.entries(health.sources ?? {})
    .filter(([, ok]) => !ok)
    // "cboe_vol_indices" is the whole vol feed; say WHICH index is missing —
    // MOVE comes from Yahoo, and one absent index is not CBOE being offline.
    .map(([name]) =>
      name === "cboe_vol_indices" && health.degraded.length > 0
        ? `vol index ${health.degraded.join(", ")}`
        : name
    );

  return (
    <div
      className="shrink-0 flex items-start gap-1.5 px-3 py-1 border-b"
      style={{ borderColor: "#2a1a00", backgroundColor: "#0f0900" }}
      title={bySignal.join("\n")}
    >
      <AlertTriangle size={9} style={{ color: "#B06000", marginTop: 1, flexShrink: 0 }} />
      <span style={{ color: "#B06000", fontSize: 9.5, fontWeight: "bold" }}>DEGRADED</span>
      <span style={{ color: "#7a5a2a", fontSize: 9.5 }}>
        {unknown.length} signal{unknown.length > 1 ? "s" : ""} could not be evaluated
        {downSources.length > 0 ? ` — no data from: ${downSources.join(", ")}` : ""}. They are
        reported as NO DATA, not as safe.
      </span>
    </div>
  );
}

// ── Main view ─────────────────────────────────────────────────────────────────

/** A rule across the page with one label on it.
 *
 *  The view had three kinds of card stacked in one 208px column — evidence that
 *  IS counted in the risk level, context that deliberately is NOT, and the
 *  method note — with nothing marking where one kind ended and the next began.
 *  A reader who cannot see that boundary reads the macro panels as inputs to the
 *  composite, which is the one misreading this whole view is built to avoid. */
function SectionRule({ label, note }: { label: string; note?: string }) {
  return (
    <div className="flex items-baseline gap-2 pt-1">
      <span style={{ color: "#7a7a7a", fontSize: 10, letterSpacing: "0.18em" }}>{label}</span>
      {note && <span style={{ color: "#5a5a5a", fontSize: 9 }}>{note}</span>}
      <div className="flex-1" style={{ height: 1, background: "#181818" }} />
    </div>
  );
}

export function TailRiskView() {
  const { data, isLoading, error, refetch, isFetching } = useQuery<TailRiskData>({
    queryKey: ["tail-risk-signals"],
    queryFn: () => fetch("/api/tail-risk/signals").then((r) => r.json()),
    staleTime: 240_000,
    refetchInterval: 300_000,
  });
  const { data: macro } = useMacroContext();

  if (isLoading) {
    return (
      <div
        className="flex-1 flex items-center justify-center font-mono"
        style={{ color: "#666", fontSize: 12 }}
      >
        LOADING VOLATILITY SURFACE...
      </div>
    );
  }

  // `!data.signals` rather than `!data`: the endpoint used to be able to answer
  // with `{}`, which is truthy and sailed straight into a render crash.
  if (error || !data || data.ok === false || !Array.isArray(data.signals)) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center gap-2 font-mono">
        <span style={{ color: "#FF4444", fontSize: 12 }}>SIGNAL COMPUTATION FAILED</span>
        {data?.detail && (
          <span style={{ color: "#555", fontSize: 10, maxWidth: 460, textAlign: "center" }}>
            {data.detail}
          </span>
        )}
        <button
          type="button"
          onClick={() => refetch()}
          style={{ color: "#666", fontSize: 11, border: "1px solid #333", padding: "2px 8px" }}
        >
          RETRY
        </button>
      </div>
    );
  }

  const risk = RISK_COLOR[data.risk_level] ?? RISK_COLOR.NORMAL;

  const eventWindow = macro?.calendar?.event_window;
  const sensitive = new Set(macro?.event_sensitive_signals ?? []);
  const windowLabel = eventWindow?.active
    ? eventWindow.events.map((e) => `${e.kind} ${e.date.slice(5)}`).join(", ")
    : null;
  const eventTagFor = (id: string) => (windowLabel && sensitive.has(id) ? windowLabel : null);
  const chartEvents = [...(macro?.calendar?.past ?? []), ...(macro?.calendar?.upcoming ?? [])];

  return (
    <div className="flex flex-col h-full font-mono bg-black text-white overflow-hidden">
      {/* ── Status bar ───────────────────────────────────────────────────── */}
      <div
        className="shrink-0 flex items-center gap-3 px-3 py-1.5 border-b"
        style={{ borderColor: "#1a1a1a", backgroundColor: risk.bg }}
      >
        <span style={{ color: risk.fg, fontSize: 12, fontWeight: "bold", letterSpacing: "0.12em" }}>
          {data.risk_level}
        </span>
        <span style={{ color: "#555", fontSize: 11 }}>|</span>

        <div className="flex items-center gap-1">
          {data.dimensions.map((d) => {
            const c = STATUS_COLOR[d.status];
            return (
              <span
                key={d.id}
                className="px-1"
                style={{
                  color: c.fg,
                  border: `1px solid ${c.border}`,
                  backgroundColor: c.bg,
                  fontSize: 9,
                  letterSpacing: "0.05em",
                }}
                title={`${d.question} — ${d.status} (${d.on_count}/${d.total})`}
              >
                {d.label}
              </span>
            );
          })}
        </div>

        <span style={{ color: "#555", fontSize: 10 }}>
          {data.alert_dimensions.length} alert · {data.watch_dimensions.length} watch
        </span>

        <div className="ml-auto flex items-center gap-2">
          <span style={{ color: "#5a5a5a", fontSize: 10 }}>DATA {data.data_date}</span>
          <button
            type="button"
            onClick={() => refetch()}
            disabled={isFetching}
            className="flex items-center gap-1 px-2 py-0.5 border"
            style={{ borderColor: "#2a2a2a", color: "#666", fontSize: 10 }}
          >
            <RefreshCw size={8} className={isFetching ? "animate-spin" : ""} />
            {isFetching ? "..." : "REFRESH"}
          </button>
        </div>
      </div>

      <HealthStrip health={data.data_health} signals={data.signals} />
      <EventStrip ctx={macro} />

      <div className="flex-1 min-h-0 overflow-y-auto">
        <div className="flex gap-2 p-2 pb-6 min-h-full">
          {/* ── Left: raw volatility surface ──────────────────────────────── */}
          <div className="w-60 shrink-0 flex flex-col gap-2">
            <VixTermCurve term={data.vix_term} />
            <VolBoard rows={data.vol_table} />
          </div>

          {/* ── Right: dimensions, then evidence, then context, each named ── */}
          <div className="flex-1 min-w-0 flex flex-col gap-2">
            <SectionRule label="MARKET EVENTS" note="กดการ์ดเพื่อดูรายละเอียด" />
            <MarketEventsPanel
              events={data.events}
              log={data.event_log}
              asof={data.event_asof}
              basis={data.risk_basis}
              ok={data.events_ok}
              staleHours={data.events_stale_hours}
              partial={data.event_partial}
            />

            <SectionRule label="RISK DIMENSIONS" note="นับใน risk level" />
            <div
              className="grid gap-2 content-start items-start"
              style={{ gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))" }}
            >
              {data.dimensions.map((dim) => (
                <DimensionCard
                  key={dim.id}
                  dim={dim}
                  signals={data.signals}
                  eventTagFor={eventTagFor}
                />
              ))}
            </div>

            <SectionRule label="EVIDENCE" note="ตัวเลขเบื้องหลัง" />
            <div
              className="grid gap-2 content-start items-start"
              style={{ gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))" }}
            >
              <RealRatesPanel rows={data.decomposition?.real_rates} />
              <EnergySpreadsPanel rows={data.decomposition?.energy} />
              <div className="flex flex-col gap-1 p-2 border" style={{ borderColor: "#1e1e1e" }}>
                <span style={{ color: "#888", fontSize: 10, letterSpacing: "0.12em" }}>
                  CONTEXT
                </span>
                {[
                  {
                    label: "FEAR & GREED",
                    val: data.fear_greed,
                    warn: (data.fear_greed ?? 50) < 25,
                  },
                  { label: "SPY RSI 14", val: data.spy_rsi, warn: (data.spy_rsi ?? 50) < 35 },
                  {
                    label: "SECTOR REGIME",
                    val: data.sector_regime,
                    warn: data.sector_regime === "CONVERGENT",
                  },
                  {
                    label: "SECTOR CORR",
                    val: data.sector_corr,
                    warn: (data.sector_corr ?? 0) > 0.65,
                  },
                  {
                    label: "CRISIS LEVEL",
                    val: data.crisis_level,
                    warn: (data.crisis_level ?? 0) >= 2,
                  },
                  {
                    label: "DCC V1 / HMM",
                    val: `${data.dcc_v1_signal} / ${data.dcc_v3_signal}`,
                    warn: data.dcc_v1_signal !== "NORMAL" || data.dcc_v3_signal !== "NORMAL",
                  },
                ].map(({ label, val, warn }) => (
                  <div key={label} className="flex justify-between items-center gap-2">
                    <span style={{ color: "#6a6a6a", fontSize: 9.5 }}>{label}</span>
                    <span
                      className="truncate"
                      style={{
                        color: val == null ? "#333" : warn ? "#FF8800" : "#888",
                        fontSize: 10,
                        fontWeight: warn ? "bold" : "normal",
                      }}
                    >
                      {val == null ? "NO DATA" : typeof val === "number" ? val.toFixed(2) : val}
                    </span>
                  </div>
                ))}
              </div>

              <div
                className="flex flex-col gap-1 p-2 border"
                style={{ borderColor: "#1e1e1e" }}
                title="แท่ง = จำนวนสัญญาณ vol/flow ที่ติดในวันนั้น · สี = จำนวนมิติที่ ALERT · เส้นประ = FOMC / CPI / NFP · credit และ correlation ไม่มีย้อนหลัง"
              >
                <span style={{ color: "#888", fontSize: 10, letterSpacing: "0.12em" }}>
                  90D SIGNAL HISTORY
                </span>
                <HistoryChart history={data.history} events={chartEvents} />
                <HistoryExports />
              </div>
            </div>

            <SectionRule label="POSITIONING" note="CFTC รายสัปดาห์ · บริบท ไม่นับใน risk level" />
            <div
              className="grid gap-2 content-start items-start"
              style={{ gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))" }}
            >
              <PositioningPanel />
            </div>

            <SectionRule
              label="BUSINESS CYCLE"
              note="ตัวชี้วัดทางการ อ่านตามนิยามต้นทาง · บริบท ไม่นับใน risk level"
            />
            <CyclePanel />

            <SectionRule label="MACRO & ROTATION" note="บริบท ไม่นับใน risk level" />
            <div
              className="grid gap-2 content-start items-start"
              style={{ gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))" }}
            >
              <MacroReadPanel ctx={macro} />
              <OilPanel ctx={macro} />
              <SectorRotationPanel />
              <MacroPanel ctx={macro} />
            </div>

            <details style={{ color: "#666", fontSize: 10 }}>
              <summary className="cursor-pointer" style={{ letterSpacing: "0.18em" }}>
                METHOD
              </summary>
              <div className="p-2">
                <p style={{ color: "#555", fontSize: 10, lineHeight: 1.6 }}>
                  Market events score each input's <b>move</b> — the z of its 1- and 5-session
                  change against its own trailing year of changes — and name the combination
                  (trigger + confirmations, with the readings that did not confirm shown as
                  CHECKED). Severity: 2σ = WATCH, 3σ or 2σ with two confirmations = ACTIVE, 4σ or 3σ
                  with two = SEVERE. Events set a floor under the risk level per channel: one SEVERE
                  channel = CAUTION, SEVERE plus ACTIVE in another = ELEVATED, SEVERE in three =
                  HIGH. No backtest. Risk level counts <b>dimensions</b> in ALERT, not raw signals —
                  three VIX signals firing together is one observation about equity vol, restated
                  three ways. Verdicts (USEFUL / SENSITIVE / WEAK / MIXED) come from the 2026-06-07
                  backtest at L2 (−3%) with a 5-day lookahead; signals marked UNVAL have no backtest
                  behind them and are shown as raw evidence only. Volatility indices are sourced
                  from CBOE daily files, not Yahoo, and any series lagging VIX is reported as NO
                  DATA rather than carried forward.
                </p>
              </div>
            </details>
          </div>
        </div>
      </div>
    </div>
  );
}
