// Pure types — no "use client" needed

export interface Account {
  id: string;
  name: string;
  broker: string;
  country: string;
  currency: string;
  account_type: string;
  /** Sub-account tags its trades carry, e.g. "Finansia (1000002)". */
  sub_ports?: string[];
}

export interface Trade {
  id: string;
  account_id: string;
  symbol: string;
  sector: string;
  date_entry: string;
  date_exit?: string;
  price_entry: number;
  price_exit?: number;
  price_stoploss?: number;
  price_target?: number;
  volume: number;
  amount?: number;
  amount_base?: number;
  pnl_amount?: number;
  pnl_base?: number;
  win_loss: "W" | "L" | "P";
  pnl_percent?: number;
  currency: string;
  exchange_rate: number;
  exit_exchange_rate?: number;
  price_entry_base?: number;
  price_exit_base?: number;
  strategy_name?: string;
  entry_trigger?: string;
  exit_trigger?: string;
  market_trend?: string;
  note?: string;
  is_reinvest?: number;
  /** Broker commission + VAT on the buy, instrument currency. Not in the cost basis. */
  fee_entry?: number | null;
  /** Broker fees on the sale (commission, VAT, SEC, TAF). Already inside pnl_amount. */
  fee_exit?: number | null;
  /** "TRANSFER_IN" = received in kind at a takeover; price_entry is then the fair value that day. */
  acquisition_type?: string | null;
  /** Previous owner's cost of a transferred lot (memo, never rebased). */
  original_price_entry?: number | null;
  /** Fair value on the transfer date (memo, never rebased). */
  transfer_price_entry?: number | null;
  current_price?: number;
  /** Yahoo symbol the price comes from — the key for the live quote stream. */
  yf_symbol?: string | null;
  unrealized_pnl?: number;
  unrealized_pct?: number;
  unrealized_pnl_thb?: number;
  unrealized_pnl_base?: number;
  cost_basis_base?: number;
  market_value_base?: number;
  acc_currency?: string;
  pos_currency?: string; // instrument's native ccy (per market), may differ from acc_currency
  acc_name?: string;
  prev_close?: number;
  day_pnl?: number;
  day_pnl_thb?: number;
  day_pnl_base?: number;
  day_pct?: number;
  /** Quote is from a finished session, not today's — day_pnl* are null in that case */
  day_stale?: boolean;
  /** Exchange-local date of that finished session, e.g. "2026-07-31" */
  day_session_date?: string | null;
}

export interface CashEntry {
  id: string;
  account_id: string;
  date: string;
  income: number;
  investment: number;
  exchange_rate: number;
  note: string;
  entry_type?: string;
  linked_id?: string;
  /** Direction, derived server-side — legacy 'CASH' rows carry it only in the sign of `investment`. */
  flow_type?: CashFlowType;
}

export type CashFlowType = "DEPOSIT" | "WITHDRAW" | "TRANSFER_IN" | "TRANSFER_OUT";

/** What the CASH form posts. `amount` is always positive; the type gives the sign. */
export interface CashFlowForm {
  account_id: string;
  date: string;
  flow_type: "DEPOSIT" | "WITHDRAW";
  amount: number;
  note: string;
  /** Kept on edit so a legacy row's Excel gross is not overwritten. */
  income?: number;
}

export interface Dividend {
  id: string;
  account_id: string;
  asset: string;
  ex_date: string;
  pay_date: string;
  amount_per_unit: number;
  amount_per_unit_base?: number;
  total_received: number;
  total_received_base?: number;
  reinvested_amount: number;
  reinvested_amount_base?: number;
  reinvest_asset: string;
  reinvest_price: number;
  reinvest_units: number;
  currency: string;
}

export interface AccountStat {
  account: Account;
  total_trades: number;
  open_count: number;
  wins: number;
  losses: number;
  win_rate: number;
  pnl_native: number;
  pnl_base: number;
  pnl_economic_native?: number;
  pnl_economic_base?: number;
  ytd_realized_native?: number;
  ytd_realized_base?: number;
  ytd_economic_realized_native?: number;
  ytd_economic_realized_base?: number;
  ytd_closed?: number;
  total_income: number;
  total_income_base?: number;
  total_invested: number;
  total_invested_base?: number;
  total_dividends: number;
  total_dividends_base?: number;
  // Options are valued by the same backend path as equities. Market value is
  // what the book is worth; delta notional is what it is exposed to.
  options_open_count?: number;
  options_mv_base?: number;
  options_cost_base?: number;
  options_unrealized_base?: number;
  options_realized_base?: number;
  options_delta_notional_base?: number;
  /** Cost basis of everything still open (equity + options), entry-date FX. */
  open_cost_base?: number;
  /** DERIVED idle cash, not a ledger balance: invested + realized + dividends
   *  − open cost. Blind to commissions, taxes and margin interest that were
   *  never recorded, so it is an estimate — label it as one wherever shown. */
  cash_base?: number;
  /** cash_base before reconciliation offsets — the pure trade-log derivation. */
  cash_derived_base?: number;
  /** Sum of the user's cash reconciliation offsets, at today's FX. */
  cash_adjustment_base?: number;
  /** Effective date of the latest reconciliation, null if never reconciled. */
  cash_reconciled_at?: string | null;
}

/** One row-level change from `/audit-events` (trigger-written, every money table). */
export interface AuditEvent {
  event_id: string;
  table_name: string;
  row_id: string;
  account_id: string | null;
  action: "INSERT" | "UPDATE" | "DELETE";
  reason: string | null;
  created_at: string;
  old: Record<string, unknown> | null;
  new: Record<string, unknown> | null;
  changed?: Record<string, { old: unknown; new: unknown }>;
}

/** One cash EDIT: the offset that brought derived cash to the broker balance. */
export interface CashAdjustment {
  id: string;
  account_id: string;
  date: string;
  amount: number;
  currency: string;
  target_balance: number | null;
  derived_before: number | null;
  note: string;
  category?: string;
  created_at: string;
}

export interface Summary {
  accounts: AccountStat[];
  total_pnl_base: number;
  total_economic_pnl_base?: number;
  total_ytd_realized_base?: number;
  total_ytd_economic_realized_base?: number;
  ytd_year?: number;
  global_win_rate: number;
  base_currency: string;
  thb_per_usd: number;
  total_options_mv_base?: number;
  total_options_unrealized_base?: number;
  total_options_realized_base?: number;
  total_options_delta_notional_base?: number;
  total_open_cost_base?: number;
  total_cash_base?: number;
  total_cash_derived_base?: number;
  total_cash_adjustment_base?: number;
  /** False once every active account has been reconciled at least once. */
  cash_is_estimate?: boolean;
}

// Legacy — used by theses
export interface Transaction {
  id: string;
  symbol: string;
  type: "buy" | "sell";
  shares: number;
  price: number;
  date: string;
  commission: number;
  notes: string;
  created_at: string;
}

export interface KO {
  id: string;
  title: string;
  content: string;
  probability: string;
  monitor: string;
}

export interface ThesisData {
  symbol: string;
  file: string;
  meta: { title: string; status: string; confidence: string; last_updated: string; tags: string[] };
  sections: Record<string, string>;
  condition_killers: KO[];
  raw_body: string;
}

// TradeEditModal internal state
export interface TradeEditState {
  symbol: string;
  sector: string;
  date_entry: string;
  price_entry: string;
  price_stoploss: string;
  price_target: string;
  volume: string;
  strategy_name: string;
  entry_trigger: string;
  market_trend: string;
  note: string;
  date_exit: string;
  price_exit: string;
  pnl_amount: string;
  win_loss: string;
  pnl_percent: string;
  exit_trigger: string;
}

// PORT → ANALYTICS → DAY (GET /api/v2/journal/day/{day}, backend/trade_journal.py)
export interface JournalClosed {
  id: string | null;
  instrument: "stock" | "option";
  symbol: string;
  label: string;
  account_id: string;
  account: string;
  currency: string | null;
  date_entry: string | null;
  date_exit: string | null;
  held_days: number | null;
  price_entry: number | null;
  price_exit: number | null;
  price_stoploss: number | null;
  price_target: number | null;
  volume: number | null;
  pnl: number; // report currency
  pnl_native: number | null;
  pnl_percent: number | null;
  win_loss: string | null;
  strategy_name: string | null;
  entry_trigger: string | null;
  exit_trigger: string | null;
  note: string | null;
}

export interface JournalOpened {
  id: string;
  instrument: "stock" | "option";
  symbol: string;
  label: string;
  account_id: string;
  account: string | null;
  currency: string | null;
  status?: "OPEN" | "CLOSED";
  side?: "BUY" | "SELL";
  price_entry: number | null;
  volume: number | null;
  multiplier?: number | null;
  price_stoploss?: number | null;
  price_target?: number | null;
  strategy_name?: string | null;
  entry_trigger?: string | null;
  note: string | null;
}

export interface JournalDecision {
  id: string;
  kind: string;
  decision: string;
  symbol: string | null;
  reason: string;
  account_id: string | null;
  created_at: string;
  review_on: string | null;
  source: string;
}

export interface JournalThesisItem {
  type: "note" | "event";
  id: string;
  thesis_id: string;
  symbol: string;
  thesis_title: string;
  kind: string;
  title: string;
  body: string;
  watch_date: string | null;
  at: string;
}

export interface JournalCalendarEvent {
  id: string;
  date: string;
  category: "MACRO" | "COMPANY" | "THESIS" | "PORT";
  kind: string;
  tag?: string | null;
  title: string;
  symbol?: string | null;
  impact?: string | null;
  detail?: string | null;
  estimated?: boolean | null;
  source?: string | null;
}

export interface JournalMarketRow {
  symbol: string;
  label: string;
  close: number | null;
  prev_close: number | null;
  change_pct: number | null;
  status: "ok" | "closed" | "missing";
}

export interface JournalDay {
  day: string;
  weekday: string;
  account_id: string;
  base_currency: "THB" | "USD";
  summary: {
    pnl: number;
    closed: number;
    wins: number;
    losses: number;
    opened: number;
    decisions: number;
    thesis: number;
  };
  closed: JournalClosed[];
  opened: JournalOpened[];
  decisions: JournalDecision[];
  thesis: JournalThesisItem[];
  calendar: JournalCalendarEvent[];
  market: JournalMarketRow[];
  market_pending: boolean;
  notes: string[];
}

// ── Reinvested dividends — GET /api/v2/portfolio/dividends/reinvest (backend/dividend_reinvest.py)
export interface ReinvestLot {
  id: string;
  account_id: string;
  symbol: string;
  currency: string;
  date_entry: string;
  date_exit: string | null;
  open: boolean;
  volume: number;
  buy_price: number;
  cost: number;
  price: number | null;
  price_date: string | null;
  value: number | null;
  price_gain: number | null;
  dividends: number;
  dividends_ttm: number;
  paid: { ex_date: string; pay_date: string; amount: number; share: number }[];
  total_gain: number | null;
  total_return_pct: number | null;
  yield_on_cost_pct: number | null;
  benchmark: string | null;
  benchmark_name: string | null;
  benchmark_from: string | null;
  benchmark_to: string | null;
  benchmark_value: number | null;
  benchmark_gain: number | null;
  benchmark_return_pct: number | null;
  excess_vs_benchmark: number | null;
}

export interface ReinvestTotals {
  currency: string;
  lots: number;
  open_lots: number;
  cost: number;
  priced_cost: number;
  value: number;
  dividends: number;
  dividends_ttm: number;
  open_cost: number;
  bench_cost: number;
  bench_gain: number;
  excess_cost: number;
  excess: number;
  unpriced: number;
  benchmark: string | null;
  benchmark_name: string | null;
  price_gain: number;
  total_gain: number;
  total_return_pct: number | null;
  yield_on_cost_ttm_pct: number | null;
  benchmark_return_pct: number | null;
  excess_pct: number | null;
}

export interface ReinvestYear {
  currency: string;
  year: string;
  received: number;
  from_reinvested: number;
  from_original: number;
  reinvested: number;
  from_reinvested_pct: number | null;
  reinvest_rate_pct: number | null;
}

export interface DividendReinvest {
  scope: string;
  as_of: string;
  lots: ReinvestLot[];
  totals: ReinvestTotals[];
  years: ReinvestYear[];
  pending: string[];
}
