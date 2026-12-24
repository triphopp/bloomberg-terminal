import { atomWithStorage } from "jotai/utils";
import type { CashFlowForm, Dividend } from "./types";

// ── Column definitions ──────────────────────────────────────────────────────

export const ALL_COLS = [
  "SYMBOL",
  "SECTOR",
  "ENTRY",
  "CURRENT",
  "VOL",
  "COST",
  "% PORT",
  "DAY P&L",
  "UNREAL",
  "% RTN",
  "TARGET",
  "S/L",
  "STRATEGY",
] as const;
export type ColName = (typeof ALL_COLS)[number];
/** The positions table, in order — one set on every machine (the COLS picker and
 *  DENSE went 2026-12-19). TARGET and STRATEGY are defined but not shown. */
export const POSITION_COLS: ColName[] = [
  "SYMBOL",
  "SECTOR",
  "ENTRY",
  "CURRENT",
  "VOL",
  "COST",
  "% PORT",
  "DAY P&L",
  "UNREAL",
  "% RTN",
  "S/L",
];

// ── Group colors (for OpenPositionsTab) ─────────────────────────────────────

// No red or green in either palette (2026-12-08): those are P&L, and a red
// account name over red losses read as one more loss. Account and sub-port
// headers are painted solid in a dark shade of these (OpenPositionsTab).
export const GROUP_COLORS: Record<string, string> = {
  Finansia: "#3b82f6", // blue
  Dime: "#f59e0b", // amber
  InnovestX: "#06b6d4", // cyan
};

// Accents for an account's sub-ports, given out in sorted order — none shared
// with an account above. Never key them by account number: the repo is public.
const SUBPORT_PALETTE = ["#38bdf8", "#8b5cf6", "#d946ef"]; // sky · violet · fuchsia

/** The accent of `sub` among the sub-ports on screen (sorted, `subPortsIn`). */
export const subPortColor = (sub: string | null, all: string[], fallback: string): string => {
  const i = sub ? all.indexOf(sub) : -1;
  return i < 0 ? fallback : SUBPORT_PALETTE[i % SUBPORT_PALETTE.length];
};

/** Solid header background: the colour mixed into black (pct = how much colour). */
export const headerShade = (color: string, pct: number) =>
  `color-mix(in srgb, ${color} ${pct}%, #000)`;

// ── Sector lists ─────────────────────────────────────────────────────────────

export const TH_SECTORS = [
  // Agriculture & Food
  "AGRI",
  "FOOD",
  // Consumer Products
  "FASHION",
  "HOME",
  "PERSON",
  "MEDIA",
  "COMM",
  "HELTH",
  "TOURISM",
  // Financials
  "BANK",
  "FIN",
  "INSUR",
  // Industrials
  "AUTO",
  "ENERG",
  "PETRO",
  "MINE",
  "PACK",
  "PAPER",
  "STEEL",
  "HARDW",
  // Property & Construction
  "CONS",
  "CONMAT",
  "PFUND",
  "PROP",
  // Technology
  "ICT",
  "ETRON",
  // Transport & Services
  "TRANS",
  "PROF",
  // Instruments
  "ETF",
  "DW",
  "WARRANT",
  "BOND",
  // Other
  "CRYPTO",
  "Other",
];

export const US_SECTORS = [
  "Communication Services",
  "Consumer Discretionary",
  "Consumer Staples",
  "Energy",
  "Financials",
  "Health Care",
  "Industrials",
  "Information Technology",
  "Materials",
  "Real Estate",
  "Utilities",
  "ETF",
  // Split out of ETF: a 3x or a -1x fund is a different risk from an index ETF.
  // The backend sets these from Yahoo's fund category / name (sector_map.etf_kind).
  "ETF - Leveraged",
  "ETF - Inverse",
  "Fixed Income",
  "Crypto",
  "Other",
];

export const SECTORS_BY_ACCOUNT: Record<string, string[]> = {
  finansia: TH_SECTORS,
  dime: US_SECTORS,
  innovestx: ["CRYPTO", "ETF", "Other"],
};

export const SECTORS_BY_CURRENCY: Record<string, string[]> = {
  THB: TH_SECTORS,
  USD: US_SECTORS,
};

export const STRATEGIES = [
  "Breakout",
  "Trend Following",
  "Mean Reversion",
  "Swing",
  "Momentum",
  "Value",
  "Core",
  "Dividend",
  "Scalp",
  "Options Play",
  "Other",
];

// ── Blank form states ─────────────────────────────────────────────────────────

export const BLANK_CASH: CashFlowForm = {
  account_id: "",
  date: "",
  flow_type: "DEPOSIT",
  amount: 0,
  note: "",
};

export const BLANK_DIV: Omit<Dividend, "id"> = {
  account_id: "finansia",
  asset: "",
  ex_date: "",
  pay_date: "",
  amount_per_unit: 0,
  total_received: 0,
  reinvested_amount: 0,
  reinvest_asset: "",
  reinvest_price: 0,
  reinvest_units: 0,
  currency: "THB",
};

export const BLANK_FORM = {
  account_id: "finansia",
  symbol: "",
  sector: "",
  date_entry: "",
  date_exit: "",
  price_entry: "",
  price_exit: "",
  price_stoploss: "",
  price_target: "",
  volume: "",
  pnl_amount: "",
  win_loss: "P",
  pnl_percent: "",
  strategy_name: "",
  entry_trigger: "",
  exit_trigger: "",
  note: "",
  is_option: false,
  is_reinvest: false,
  option_type: "Call",
  option_direction: "Long",
  // Blank = the broker fee estimate (Dime); a typed number is kept as is.
  fee_entry: "",
  fee_exit: "",
};

// ── Sub-accounts ──────────────────────────────────────────────────────────────
// Sub-ports work for any account, not just Finansia. Persisted per account_id —
// "+ Add new sub-port" in the UI appends here; the ones already in the book come
// with the account (`Account.sub_ports`). No account number in the code.

export const ACCOUNT_NAMES: Record<string, string> = {
  finansia: "Finansia",
  dime: "Dime",
  innovestx: "InnovestX",
};

export const subPortsAtom = atomWithStorage<Record<string, string[]>>("bloomberg_sub_ports", {});

// ── Chart colors ──────────────────────────────────────────────────────────────

export const ALLOC_COLORS = [
  "#ff9900",
  "#60a5fa",
  "#4ade80",
  "#f472b6",
  "#a78bfa",
  "#34d399",
  "#fb923c",
  "#818cf8",
];

/** ANALYTICS page layout (2026-12-09): the one pattern every section follows —
 *  its picture on the left, its own figures in a fixed right column (the same
 *  width everywhere, so the right edges line up down the page). */
export const ANALYTICS_SIDE_COLS =
  "grid grid-cols-1 gap-x-10 gap-y-6 xl:grid-cols-[minmax(0,1fr)_340px]";

/** The column of a PORT page that reads as notes (ANALYTICS 2026-12-09, RISK 2026-12-22):
 *  a margin each side, a width that stops growing, sections spaced instead of boxed. */
export const PAGE_COLUMN =
  "mx-auto w-full max-w-[1560px] px-4 md:px-8 xl:px-14 py-5 flex flex-col gap-9";
