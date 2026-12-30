/** Shapes of /api/tail-risk/signals and of the board recorded once per session. */

import type { DimensionStatus, RiskLevel, SignalState } from "../../lib/tail-brief";
import type { Decomposition } from "./decomposition";
import type { EventLogEntry, MarketEvent, RiskBasis } from "./market-events";

export interface SignalStats {
  prec_is: number | null;
  rec_is: number | null;
  fires_is: number | null;
  fires_oos: number | null;
  prec_oos: number | null;
  prec_fwd: number | null;
  edge_fwd_pp: number | null;
  note: string | null;
}

export interface Signal {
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
  /** false = shown in its dimension but never counted toward its status */
  counted?: boolean;
  stats: SignalStats | null;
}

export interface Dimension {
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

export interface VolRow {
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

export interface HistoryItem {
  date: string;
  signals_on: number;
  alert_dimensions: number;
}

export interface DataHealth {
  ok: boolean;
  reference_date?: string | null;
  degraded: string[];
  degraded_count?: number;
  unknown_signals?: string[];
  sources?: Record<string, boolean>;
  indices?: { name: string; ok: boolean; reason: string | null; last_date: string | null }[];
}

export interface VixTerm {
  vix9d: number | null;
  vix: number | null;
  vix3m: number | null;
  vix6m: number | null;
  backwardation_front: boolean | null;
  backwardation_back: boolean | null;
}

export interface TailRiskData {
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
  vix_term: VixTerm;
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
