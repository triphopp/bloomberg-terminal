/** GET /api/calendar — backend/calendar_feed.py. */
import type { components } from "@/lib/api-types.gen";

export type EarningsBrief = components["schemas"]["EarningsBrief"];
export type CompanyGuided = components["schemas"]["CompanyGuided"];
export type CalMetric = components["schemas"]["CalMetric"];
export type CalNote = components["schemas"]["CalNote"];

export type CalCategory = "MACRO" | "COMPANY" | "THESIS" | "PORT";

export interface CalThesis {
  id: string;
  symbol: string;
  title: string;
  status: string;
  /** How the event reached this thesis: its own note, a question or tracked
   *  number of it, or only the same symbol. Absent on the pick list. */
  via?: "note" | "question" | "metric" | "symbol";
}

export interface CalQuestion {
  id: string;
  ref: string;
  title: string;
  thesis_id: string | null;
  status: string;
  /** What will be read from this event for that question. */
  reads: string;
}

export type CalRef =
  | { type: "note"; id: string; thesis_id: string; status: string; impact: string | null }
  | {
      type: "question_date";
      id: string;
      ref: string;
      note: CalNote;
      metrics: CalMetric[];
      questions: CalQuestion[];
    }
  | { type: "metric"; id: string; ref: string; thesis_id: string | null }
  | { type: "loan"; id: string };

/** One figure a release printed on its day, as first published that day: a FRED release
 * (backend/fred_release_dates.py HEADLINES, from the FRED vintage in force on the date), or
 * an FOMC meeting (backend/fomc_decisions.py — `FOMC:RANGE` = the target range set, `SEP:<col>`
 * = the dot-plot median of a year / "Longer run"). */
export interface CalActual {
  series: string;
  label: string;
  /** Scaled as `text` shows it; null when it cannot be worked out (`text` = "n/a"). */
  value: number | null;
  text: string;
  prev_text: string | null;
  /** Reference period: "Q3 2026" · "Oct 2026" · "week of 2026-11-20". FOMC: the move and vote,
   *  or a column's dot count, range and how many dots sit above / at / below the rate set. */
  period: string;
  /** `SEP:<col>` only — every dot of the column: [rate %, participants], high to low. */
  dots?: [number, number][];
}

/** What a figure was expected to print — the last estimate made before the day, by a Fed Bank's
 *  model (backend/macro_forecasts.py): Atlanta Fed GDPNow, Cleveland Fed nowcast. Not a consensus. */
export interface CalForecast {
  series: string;
  label: string;
  value: number;
  text: string;
  prev_text: string | null;
  /** The period it is about: "Q4 2026" · "Dec 2026". */
  period: string;
  /** Day the estimate was made, YYYY-MM-DD. */
  as_of: string;
  source: string;
  source_url: string;
  /** How far this source usually ends from the first print. */
  miss_text: string | null;
  /** Printed minus expected; null until it has printed. */
  surprise_text: string | null;
}

export interface CalEvent {
  id: string;
  /** YYYY-MM-DD */
  date: string;
  category: CalCategory;
  /** FOMC · CPI · FEDSPEAK · TESTIMONY · BEIGE · … | EARNINGS · DIVIDEND · SPLIT | NOTE · QDATE · TRACK | EXPIRY · REVIEW · RENEWAL · LOAN */
  kind: string;
  title: string;
  symbol: string | null;
  impact: "high" | "medium" | "low" | null;
  /** The date is a window, a rule or an inference — nobody announced this day. */
  estimated: boolean;
  source: string;
  source_url: string;
  detail: string;
  /** Already happened / resolved — kept on its day, shown dim. */
  done: boolean;
  /** Its day has come and something of a thesis still waits to be read. */
  due: boolean;
  theses: CalThesis[];
  ref: CalRef | null;
  /** MACRO from FRED once its day has come: what it printed ([] = not on FRED yet). null elsewhere. */
  actual?: CalActual[] | null;
  /** GDP · CPI · PCE only; [] = no number, `forecast_note` says why. */
  forecast?: CalForecast[] | null;
  /** revision = the period is already out · not_started = nobody estimates it yet. */
  forecast_note?: "revision" | "not_started" | null;
  /** Sub-kind: a note's kind (CATALYST…), a question date's kind (FILING…), a Fed speaker's surname. */
  tag: string | null;
  /** An earnings day the company has reported on: its release told in Thai (US filers). */
  brief?: EarningsBrief;
  /** An earnings day still ahead: the company's own guidance for that quarter. */
  guided?: CompanyGuided;
  /** Why a reported day has no brief: being written · no release on EDGAR yet · the last try failed · switched off. */
  brief_state?: "pending" | "waiting" | "failed" | "off";
  days_until: number;
}

export interface CalSources {
  macro?: {
    ok: boolean;
    releases_ok?: boolean;
    fomc_through?: string;
    fomc_missing?: boolean;
    /** Fed Board speakers / testimony / Beige Book (backend/fed_board_calendar.py). */
    fed_speakers_ok?: boolean;
    fed_speakers_error?: string | null;
    /** The first pull is still out — no speaker on screen means "loading". */
    fed_speakers_pending?: boolean;
    /** Last day the Board lists an appearance (it announces 1–3 weeks ahead). */
    fed_speakers_through?: string | null;
    /** The window runs past `fed_speakers_through`. */
    fed_speakers_missing?: boolean;
    fed_speakers_pulled?: string | null;
    /** FRED releases on the calendar (every one the backend reads a series from). */
    fred_releases?: number;
    /** "<release id>:<year>" still being pulled from FRED behind the request. */
    pending?: string[];
    /** Pulls that failed; the last good dates stay on screen meanwhile. */
    failed?: Record<string, string>;
  };
  company?: {
    ok: boolean;
    symbols: number;
    loaded: number;
    pending: string[];
    failed: Record<string, Record<string, string>>;
    oldest_pull: string | null;
  };
  /** Earnings briefs (backend/earnings_briefs.py): symbols being written behind the request. */
  briefs?: { ok: boolean; on?: boolean; pending?: string[]; error?: string };
  notes?: { ok: boolean; count?: number; error?: string };
  dates?: { ok: boolean; count?: number; error?: string };
  port?: { ok: boolean; count?: number; error?: string };
}

export interface CalPayload {
  as_of: string;
  start: string;
  end: string;
  events: CalEvent[];
  sources: CalSources;
  theses: CalThesis[];
}
