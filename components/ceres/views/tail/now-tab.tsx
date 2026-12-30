"use client";

/**
 * TAIL → NOW: how stressed the market is today, why, and what changed.
 *
 *   six figures + the reason in words (lib/tail-brief.ts)
 *   WHY THIS LEVEL    the six dimensions, lit ones first │ volatility
 *   WHAT HAPPENED     named events, earlier sessions     │ just out, next dates
 *   LAST 90 SESSIONS  is today unusual                   │ counts, downloads
 *
 * Everything counted in the risk level is on this tab, and only here.
 */

import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { apiGet, errorText } from "../../lib/api";
import {
  type RecordedDay,
  changesSince,
  levelReason,
  levelRun,
  nextStep,
} from "../../lib/tail-brief";
import { SHAPE_LABEL, vixTermShape } from "../../lib/vix-term-shape";
import { ANALYTICS_SIDE_COLS, PAGE_COLUMN } from "../portfolio/constants";
import { Card, Kpi } from "../portfolio/ui/Section";
import { StableSlot } from "../portfolio/ui/StableSlot";
import { DimensionList } from "./dimensions";
import { HistorySection } from "./history";
import { DatesPanel, useMacroContext, windowLabel } from "./macro-context";
import { MarketEventsPanel } from "./market-events";
import type { TailRiskData } from "./types";
import { LEVEL_TEXT, STATUS_TONE, TONE_TEXT, TextButton, colors, md, signed } from "./ui";
import { SHAPE_TONE, VixTermCurve, VolBoard } from "./volatility";

/** The record behind "since yesterday" and the level strip: one row per session. */
const RECORD_DAYS = 130;

function useRecordedBoard(dataDate: string | undefined) {
  return useQuery<{ rows: RecordedDay[] }>({
    queryKey: ["tail-risk", "snapshots", dataDate],
    queryFn: ({ signal }) => {
      const from = new Date(`${dataDate}T00:00:00Z`);
      from.setUTCDate(from.getUTCDate() - RECORD_DAYS);
      return apiGet(
        `/api/tail-risk/snapshots?format=json&start=${from.toISOString().slice(0, 10)}`,
        signal
      );
    },
    enabled: !!dataDate,
    staleTime: 30 * 60_000,
  });
}

const METHOD =
  "A dimension is in ALERT with two of its signals on, on WATCH with one. Three dimensions in ALERT = HIGH, two = ELEVATED, one (or two on watch) = CAUTION: it counts dimensions, because three VIX signals firing together is one fact about equity volatility told three times. A named event can raise the level, never lower it: one SEVERE event = at least CAUTION, SEVERE with an ACTIVE one elsewhere = ELEVATED, SEVERE in three markets = HIGH; events have no backtest. 'Right 35%' = how often an SPY day of −3% or worse followed within 5 sessions (backtest of 2026-06-07). Volatility indices come from CBOE's daily files; a series behind VIX is shown as NO DATA, never carried forward.";

function Headline({ data, recorded }: { data: TailRiskData; recorded: RecordedDay[] | undefined }) {
  const vol = new Map(data.vol_table.map((r) => [r.name, r]));
  const sig = new Map(data.signals.map((s) => [s.id, s]));
  const dim = new Map(data.dimensions.map((d) => [d.id, d]));
  const vix = vol.get("VIX");
  const skew = vol.get("SKEW");
  const hy = sig.get("hy_spread");
  const shape = vixTermShape(data.vix_term);
  const run = recorded?.length ? levelRun(data, recorded) : null;
  const change = recorded ? changesSince(data, recorded) : null;
  const reason = levelReason(data);
  const step = nextStep(data);
  const volSub = (r: typeof vix) =>
    r?.ok
      ? `${signed(r.change_1d)} on the day · percentile ${r.pctile_1y?.toFixed(0) ?? "—"} of 1Y`
      : undefined;
  const tone = (id: string) => TONE_TEXT[STATUS_TONE[dim.get(id)?.status ?? "UNKNOWN"]];
  const corrLit = sig.get("dcc_v1")?.state === "on" || sig.get("dcc_hmm")?.state === "on";
  const noData = data.signals.filter((s) => s.state === "unknown");

  return (
    <div className="font-mono">
      <div className="grid grid-cols-2 gap-x-6 gap-y-3 border-b border-bb-border-mid pb-4 md:grid-cols-3 xl:grid-cols-6">
        <Kpi
          label="RISK LEVEL"
          value={<span className={LEVEL_TEXT[data.risk_level]}>{data.risk_level}</span>}
          sub={
            run
              ? run.sessions === 1 && !run.atLeast
                ? "new this session"
                : `since ${md(run.since)}${run.atLeast ? " or earlier" : ""}`
              : `session of ${md(data.data_date)}`
          }
          colors={colors}
        />
        <Kpi
          label="VIX"
          value={
            <span className={tone("equity_vol")}>
              {vix?.ok ? (vix.value?.toFixed(2) ?? "NO DATA") : "NO DATA"}
            </span>
          }
          sub={volSub(vix)}
          title="Expected S&P 500 volatility over 30 days"
          colors={colors}
        />
        <Kpi
          label="VIX CURVE"
          value={<span className={TONE_TEXT[SHAPE_TONE[shape]]}>{SHAPE_LABEL[shape]}</span>}
          sub={`30 days ${data.vix_term.vix?.toFixed(1) ?? "—"} · 3 months ${data.vix_term.vix3m?.toFixed(1) ?? "—"}`}
          colors={colors}
        />
        <Kpi
          label="CRASH INSURANCE · SKEW"
          value={
            <span className={sig.get("skew_elevated")?.state === "on" ? "text-amber-400" : ""}>
              {skew?.ok ? (skew.value?.toFixed(2) ?? "NO DATA") : "NO DATA"}
            </span>
          }
          sub={volSub(skew)}
          title="How much more far out-of-the-money puts cost than at-the-money ones; the signal's line is 145"
          colors={colors}
        />
        <Kpi
          label="CREDIT · HY SPREAD"
          value={
            <span className={tone("credit_stress")}>
              {typeof hy?.value === "number" ? `${hy.value.toFixed(2)}%` : "NO DATA"}
            </span>
          }
          sub={`${dim.get("credit_stress")?.on_count ?? "—"} of ${dim.get("credit_stress")?.total ?? "—"} credit signals on`}
          title="What junk bonds pay above Treasuries"
          colors={colors}
        />
        <Kpi
          label="CORRELATION"
          value={
            <span className={corrLit ? "text-bb-down-soft" : "text-bb-up-soft"}>
              {data.dcc_v1_signal}
            </span>
          }
          sub={`second model says ${data.dcc_v3_signal}`}
          title="Whether stocks, bonds, gold and credit have started to move together: when they do, spreading risk stops helping"
          colors={colors}
        />
      </div>

      <div className="flex flex-col gap-1.5 pt-4 text-[10px] text-bb-text-sec">
        <p>
          <b className={LEVEL_TEXT[data.risk_level]}>{data.risk_level}</b>
          {reason.raisedBy.length > 0 && (
            <>
              {" "}
              because of an event: <b className="text-bb-text">{reason.raisedBy.join(", ")}</b> (the
              dimensions alone say {reason.withoutEvents})
            </>
          )}
          {reason.raisedBy.length === 0 && reason.alert.length === 0 && reason.watch.length === 0
            ? " · no dimension is lit"
            : null}
          {reason.alert.map((d) => (
            <span key={d.id}>
              {" · "}
              <b className="text-bb-down-soft">{d.label}</b> in alert:{" "}
              <span className="text-bb-text">{d.signals.join(", ")}</span>
            </span>
          ))}
          {reason.watch.map((d) => (
            <span key={d.id}>
              {" · "}
              <b className="text-amber-400">{d.label}</b> on watch:{" "}
              <span className="text-bb-text">{d.signals.join(", ")}</span>
            </span>
          ))}
        </p>
        <p>
          {change == null ? null : change.none ? (
            <>Nothing turned on or off since {md(change.since)}</>
          ) : (
            <>
              Since {md(change.since)}
              {change.level && (
                <>
                  {" · level "}
                  <b className={LEVEL_TEXT[change.level.from]}>{change.level.from}</b> →{" "}
                  <b className={LEVEL_TEXT[change.level.to]}>{change.level.to}</b>
                </>
              )}
              {change.on.length > 0 && (
                <>
                  {" · turned on: "}
                  <b className="text-bb-down-soft">{change.on.join(", ")}</b>
                </>
              )}
              {change.off.length > 0 && (
                <>
                  {" · turned off: "}
                  <b className="text-bb-up-soft">{change.off.join(", ")}</b>
                </>
              )}
              {change.eventsNew.length > 0 && (
                <>
                  {" · new event: "}
                  <b className="text-bb-text">{change.eventsNew.join(", ")}</b>
                </>
              )}
              {change.eventsOver.length > 0 && ` · over: ${change.eventsOver.join(", ")}`}
            </>
          )}
          {step && `${change ? " · " : ""}${step}`}
        </p>
        {noData.length > 0 && (
          <p
            className="text-amber-400"
            title={noData.map((s) => `${s.label}: ${s.reason}`).join("\n")}
          >
            {noData.length} of {data.signals.length} signals could not be read (
            {noData.map((s) => s.label).join(", ")}): NO DATA, not safe
          </p>
        )}
      </div>
    </div>
  );
}

export function NowTab({
  data,
  error,
  loading,
  onRetry,
}: {
  data: TailRiskData | undefined;
  error: unknown;
  loading: boolean;
  onRetry: () => void;
}) {
  const { data: macro } = useMacroContext();
  // `signals` rather than `data`: the endpoint used to be able to answer `{}`,
  // which is truthy and sailed straight into a render crash.
  const board = data && data.ok !== false && Array.isArray(data.signals) ? data : null;
  const record = useRecordedBoard(board?.data_date);
  const win = windowLabel(macro);
  const sensitive = useMemo(() => new Set(macro?.event_sensitive_signals ?? []), [macro]);

  if (!board) {
    return (
      <div className={PAGE_COLUMN}>
        {loading ? (
          <span className="font-mono text-[10px] text-bb-text-sec">Reading the market…</span>
        ) : (
          <div className="flex flex-col items-start gap-2 font-mono text-[10px]">
            <span className="text-bb-down-soft">
              The board could not be computed —{" "}
              {data?.detail ?? (error ? errorText(error) : "no answer")}
            </span>
            <TextButton onClick={onRetry}>RETRY</TextButton>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className={PAGE_COLUMN}>
      <StableSlot id="tail-headline" ready={!record.isPending} fallback={140}>
        <Headline data={board} recorded={record.data?.rows} />
      </StableSlot>

      <Card
        title="WHY THIS LEVEL"
        sub="six dimensions of stress · click one to open it"
        note={METHOD}
        colors={colors}
      >
        <div className={ANALYTICS_SIDE_COLS}>
          <DimensionList
            dimensions={board.dimensions}
            signals={board.signals}
            eventTagFor={(id) => (win && sensitive.has(id) ? win : null)}
          />
          {/* Under the list on a middle width, the curve and the table stand side by side. */}
          <div className="grid min-w-0 grid-cols-1 content-start gap-x-10 gap-y-4 md:grid-cols-2 xl:grid-cols-1">
            <VixTermCurve term={board.vix_term} />
            <VolBoard rows={board.vol_table} />
          </div>
        </div>
      </Card>

      <Card
        title="WHAT HAPPENED AND WHAT IS NEXT"
        sub="unusual moves across markets, named by rule"
        note="Each market's move over 1 and 5 sessions is measured against its own moves of the past year. 2σ = WATCH; 3σ, or 2σ with two confirmations = ACTIVE; 4σ, or 3σ with two = SEVERE. The rules have no backtest. The dates on the right are not counted in the level."
        colors={colors}
      >
        <div className={ANALYTICS_SIDE_COLS}>
          <MarketEventsPanel
            events={board.events}
            log={board.event_log}
            asof={board.event_asof}
            ok={board.events_ok}
            staleHours={board.events_stale_hours}
            partial={board.event_partial}
          />
          <DatesPanel ctx={macro} />
        </div>
      </Card>

      <HistorySection
        history={board.history}
        recorded={record.data?.rows ?? []}
        events={macro?.calendar?.past ?? []}
      />
    </div>
  );
}
