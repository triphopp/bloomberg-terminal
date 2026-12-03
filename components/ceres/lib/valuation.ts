/**
 * Valuation on the chart's own bars — the arithmetic behind the P/E button.
 *
 * The backend (`backend/valuation_history.py`, `GET /api/stock/pe-history`)
 * sends what changes only when a company reports: TTM EPS steps (valid from the
 * report date, with YoY growth), FCF per share steps (valid from the report that
 * published them) and the weekly US 10Y. Every bar on screen is then valued
 * with ITS OWN close against what was known that day — so the pane has exactly
 * the chart's bars, on any interval, and lines up with the candles above it.
 *
 * Modes (one pane, switchable):
 *   pe   P/E = close ÷ TTM EPS                     bands p10 / median / p90 of its own history
 *   peg  P/E ÷ TTM EPS growth %                    guides 1 and 2
 *   erp  earnings yield − 10Y (the "Fed model")    0 line + its own median
 *   fcf  FCF yield beside earnings yield and 10Y   is the profit backed by cash?
 *
 * A value that is not meaningful (EPS ≤ 0, growth ≤ 0, no FCF yet) is NaN — a
 * gap, never a zero. Nothing here says buy or sell; the readings say what the
 * numbers mean.
 */

export type ValuationMode = "pe" | "peg" | "erp" | "fcf";

export const VALUATION_MODES: { id: ValuationMode; label: string; title: string }[] = [
  { id: "pe", label: "P/E", title: "Price ÷ trailing 12-month EPS, against its own history" },
  {
    id: "peg",
    label: "PEG",
    title: "P/E ÷ TTM EPS growth % (YoY). <1 growth pays for the multiple",
  },
  {
    id: "erp",
    label: "EY−10Y",
    title: "Earnings yield (1 ÷ P/E) minus the US 10Y — what the stock pays over bonds",
  },
  {
    id: "fcf",
    label: "FCF",
    title: "Free-cash-flow yield beside earnings yield and the 10Y — is the profit cash?",
  },
];

export interface ValuationDist {
  current: number;
  min: number;
  max: number;
  median: number;
  p10: number;
  p90: number;
  currentPct: number;
}

export interface EpsStep {
  date: string;
  ttmEps: number;
  growth: number | null;
}

export interface FcfStep {
  date: string;
  periodEnd?: string;
  basis?: "FY" | "TTM";
  fcfPs: number;
  fcfTtm?: number;
}

export interface ValuationData {
  history: Array<{ time: string; pe: number | null; eps?: number; close?: number }>;
  stats: ValuationDist | null;
  steps?: EpsStep[];
  fcf?: FcfStep[];
  rates?: Array<{ time: string; y10: number }>;
  rateLabel?: string;
  bands?: Partial<Record<"pe" | "peg" | "erp" | "fcfYield", ValuationDist | null>>;
}

/** "YYYY-MM-DD" of a bar time (UNIX seconds for intraday bars). */
export function barDate(t: string | number): string {
  return typeof t === "number" ? new Date(t * 1000).toISOString().slice(0, 10) : t.slice(0, 10);
}

/** EPS steps — from the response, or rebuilt from the weekly rows of an older response. */
export function epsStepsOf(data: ValuationData): EpsStep[] {
  if (data.steps && data.steps.length > 0) return data.steps;
  const out: EpsStep[] = [];
  let last: number | undefined;
  for (const h of data.history) {
    if (h.eps == null || h.eps === last) continue;
    last = h.eps;
    out.push({ date: h.time, ttmEps: h.eps, growth: null });
  }
  return out;
}

export interface ValuationColumns {
  pe: Float64Array;
  peg: Float64Array;
  /** Earnings yield, %. */
  ey: Float64Array;
  y10: Float64Array;
  /** ey − y10, percentage points. */
  erp: Float64Array;
  fcfYield: Float64Array;
  eps: Float64Array;
  growth: Float64Array;
}

const RATE_STALE_DAYS = 21;
const FCF_STALE_DAYS = 500;
const DAY_MS = 86_400_000;

function dayDiff(a: string, b: string): number {
  return (Date.parse(a) - Date.parse(b)) / DAY_MS;
}

/**
 * One value per bar for every metric. `times` ascending (the chart's order);
 * each step list ascending by date. Linear in bars + steps.
 */
export function valuationColumns(
  times: readonly (string | number)[],
  closes: ArrayLike<number>,
  data: ValuationData
): ValuationColumns {
  const n = times.length;
  const mk = () => new Float64Array(n).fill(Number.NaN);
  const out: ValuationColumns = {
    pe: mk(),
    peg: mk(),
    ey: mk(),
    y10: mk(),
    erp: mk(),
    fcfYield: mk(),
    eps: mk(),
    growth: mk(),
  };
  const steps = epsStepsOf(data);
  const fcf = data.fcf ?? [];
  const rates = data.rates ?? [];
  let e = -1;
  let f = -1;
  let r = -1;
  for (let i = 0; i < n; i++) {
    const d = barDate(times[i]);
    while (e + 1 < steps.length && steps[e + 1].date <= d) e++;
    while (f + 1 < fcf.length && fcf[f + 1].date <= d) f++;
    while (r + 1 < rates.length && rates[r + 1].time <= d) r++;
    const close = closes[i];
    if (!(close > 0)) continue;

    if (r >= 0 && dayDiff(d, rates[r].time) <= RATE_STALE_DAYS) out.y10[i] = rates[r].y10;
    if (f >= 0 && dayDiff(d, fcf[f].date) <= FCF_STALE_DAYS) {
      out.fcfYield[i] = (fcf[f].fcfPs / close) * 100;
    }
    if (e < 0) continue;
    const { ttmEps, growth } = steps[e];
    out.eps[i] = ttmEps;
    if (growth != null) out.growth[i] = growth;
    if (!(ttmEps > 0)) continue;
    const pe = close / ttmEps;
    out.pe[i] = pe;
    out.ey[i] = 100 / pe;
    if (growth != null && growth > 0) out.peg[i] = pe / growth;
    const y = out.y10[i];
    // biome-ignore lint/suspicious/noSelfCompare: NaN test
    if (y === y) out.erp[i] = out.ey[i] - y;
  }
  return out;
}

/** Last slot with a finite value, or -1. */
export function lastFinite(a: ArrayLike<number>): number {
  for (let i = a.length - 1; i >= 0; i--) if (Number.isFinite(a[i])) return i;
  return -1;
}

/** First slot with a finite value, or -1. */
export function firstFinite(a: ArrayLike<number>): number {
  for (let i = 0; i < a.length; i++) if (Number.isFinite(a[i])) return i;
  return -1;
}

export interface MoveDecomposition {
  /** % change of the price over the span. */
  price: number;
  /** % change of TTM EPS — the part earnings explain. */
  eps: number;
  /** % change of P/E — re-rating (positive) or de-rating (negative). */
  multiple: number;
  /** Share of the log price move that came from the multiple, 0–1 (null when the move is ~0). */
  multipleShare: number | null;
}

/**
 * Price = EPS × P/E, so (1+price) = (1+eps) × (1+multiple) exactly. The share is
 * taken in logs so the two parts add up.
 */
export function decomposeMove(
  closeA: number,
  epsA: number,
  closeB: number,
  epsB: number
): MoveDecomposition | null {
  if (!(closeA > 0 && closeB > 0 && epsA > 0 && epsB > 0)) return null;
  const peA = closeA / epsA;
  const peB = closeB / epsB;
  const lp = Math.log(closeB / closeA);
  const lm = Math.log(peB / peA);
  return {
    price: (closeB / closeA - 1) * 100,
    eps: (epsB / epsA - 1) * 100,
    multiple: (peB / peA - 1) * 100,
    multipleShare: Math.abs(lp) < 0.01 ? null : lm / lp,
  };
}

export type ReadingTone = "pos" | "neg" | "warn" | "neutral";
export interface ValuationReading {
  tone: ReadingTone;
  text: string;
}

export interface ValuationSnapshot {
  pe: number | null;
  pePct: number | null;
  peg: number | null;
  growth: number | null;
  ey: number | null;
  y10: number | null;
  erp: number | null;
  erpMedian: number | null;
  fcfYield: number | null;
}

/**
 * What the current numbers mean taken together — each line one combination a
 * single ratio cannot say on its own. Plain readings, never a call.
 */
export function valuationReadings(s: ValuationSnapshot): ValuationReading[] {
  const out: ValuationReading[] = [];
  const { pe, pePct, peg, growth, ey, y10, erp, erpMedian, fcfYield } = s;

  if (pe == null) {
    out.push({ tone: "warn", text: "กำไร 12 เดือนติดลบ — P/E ไม่มีความหมาย ใช้ FCF / ยอดขายแทน" });
  } else if (pePct != null) {
    const rich = pePct >= 80;
    const cheap = pePct <= 20;
    if (rich && peg != null && peg > 2)
      out.push({ tone: "neg", text: "แพงทั้งเทียบอดีตตัวเองและเทียบการเติบโต (PEG > 2)" });
    else if (rich && peg != null && peg < 1)
      out.push({ tone: "warn", text: "P/E สูงเทียบอดีต แต่กำไรโตเร็วพอรองรับ (PEG < 1) — ต้องโตต่อ" });
    else if (cheap && growth != null && growth < 0)
      out.push({ tone: "warn", text: "P/E ต่ำเพราะตลาดไม่เชื่อว่ากำไรจะกลับ — เช็คว่าเป็น value trap ไหม" });
    else if (cheap && peg != null && peg < 1)
      out.push({ tone: "pos", text: "ถูกทั้งเทียบอดีตและเทียบการเติบโต (PEG < 1)" });
    else if (rich)
      out.push({ tone: "neg", text: `P/E อยู่โซนแพงของตัวเอง (เปอร์เซ็นไทล์ ${pePct.toFixed(0)})` });
    else if (cheap)
      out.push({ tone: "pos", text: `P/E อยู่โซนถูกของตัวเอง (เปอร์เซ็นไทล์ ${pePct.toFixed(0)})` });
  }

  if (growth != null && growth <= 0 && pe != null)
    out.push({ tone: "warn", text: `กำไร TTM หดตัว ${growth.toFixed(0)}% YoY — PEG ไม่นิยาม` });

  if (erp != null && y10 != null && ey != null) {
    if (erp < 0)
      out.push({
        tone: "neg",
        text: `Earnings yield ${ey.toFixed(1)}% ต่ำกว่า 10Y ${y10.toFixed(2)}% — ราคาพึ่งการเติบโตในอนาคตทั้งหมด`,
      });
    else if (erpMedian != null && erp < erpMedian - 1)
      out.push({ tone: "warn", text: "ส่วนชดเชยเหนือพันธบัตรแคบกว่าปกติของตัวเอง — อ่อนไหวต่อดอกเบี้ยขึ้น" });
    else if (erpMedian != null && erp > erpMedian + 1)
      out.push({ tone: "pos", text: "ส่วนชดเชยเหนือพันธบัตรกว้างกว่าปกติของตัวเอง" });
  }

  if (fcfYield != null && ey != null && ey > 0) {
    const conv = fcfYield / ey;
    if (fcfYield <= 0) out.push({ tone: "neg", text: "FCF ติดลบ — กำไรยังไม่กลายเป็นเงินสด" });
    else if (conv < 0.7)
      out.push({
        tone: "warn",
        text: `FCF yield ${fcfYield.toFixed(1)}% ต่ำกว่า EY ${ey.toFixed(1)}% — กำไรเป็นเงินสดแค่ ${(conv * 100).toFixed(0)}%`,
      });
    else if (conv > 1.2)
      out.push({ tone: "pos", text: `เงินสดมากกว่ากำไรบัญชี (FCF/กำไร ${(conv * 100).toFixed(0)}%)` });
  }
  if (fcfYield != null && y10 != null && fcfYield > y10)
    out.push({
      tone: "pos",
      text: `FCF yield ${fcfYield.toFixed(1)}% สูงกว่า 10Y — ได้เงินสดมากกว่าพันธบัตร`,
    });

  return out;
}

/** Display ceiling so one early spike (a 700× P/E) cannot flatten the pane. */
export function displayCap(mode: ValuationMode, d: ValuationDist | null | undefined): number {
  if (mode === "pe") {
    if (!d) return Number.POSITIVE_INFINITY;
    return Math.max(d.p90 * 1.4, d.current * 1.5, d.median * 1.2);
  }
  if (mode === "peg") return Math.max(4, d ? d.p90 * 1.3 : 0);
  return Number.POSITIVE_INFINITY;
}
