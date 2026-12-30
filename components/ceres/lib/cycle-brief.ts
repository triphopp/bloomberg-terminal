/**
 * BUSINESS CYCLE brief — the four questions the TAIL panel answers first
 * (2026-11-30: fifteen rows in seven boxes read as "a lot, and nothing to use").
 *
 *   1. NOW      has a recession started?          4 real-time rules, the closest to its line
 *   2. AHEAD    is one signalled for 12 months?   yield-curve probit + OECD CLI phase
 *   3. PRICES   inflation against the Fed's goal  PCE vs 2% + policy rate vs longer-run
 *   4. MONEY    financial conditions               NFCI vs 0
 *
 * Each answer is read off the publishers' own lines (backend/cycle.py), never
 * a score of ours, plus how the number moved over three months and whether
 * that move is toward the line. The full rows stay one click away.
 *
 * Pure: payload in, brief out — tested with `node --test`.
 */

export type Tone = "good" | "watch" | "bad" | "neutral" | "unknown";

export interface Point {
  date: string;
  value: number;
}

export interface BriefIndicator {
  id: string;
  label: string;
  value: number | null;
  unit?: string;
  as_of?: string;
  state: string | null;
  tone: Tone;
  on?: boolean;
  detail?: string;
  probability_12m?: number;
  history?: Point[];
  probability_history?: Point[];
}

export interface BriefInput {
  groups: { indicators: BriefIndicator[] }[];
}

/** A recession rule, how close it stands to its own line (0 = far, 1 = on it). */
interface RuleDistance {
  id: string;
  label: string;
  value: number;
  line: number;
  /** Share of the way from "nothing" to the line, clamped 0..1. */
  progress: number;
  on: boolean;
}

/** The line and the "nothing" end of each recession rule (backend/cycle.py). */
const RULE_LINES: Record<string, { line: number; calm: number; text: string }> = {
  sahm: { line: 0.5, calm: 0, text: "≥ 0.50pp" },
  chauvet_piger: { line: 80, calm: 0, text: "> 80%" },
  cfnai_ma3: { line: -0.7, calm: 0, text: "< −0.70" },
  hamilton: { line: 67, calm: 0, text: "> 67%" },
};

/** +1 = a rise is toward trouble, −1 = a fall is. */
const BAD_DIRECTION: Record<string, 1 | -1> = {
  sahm: 1,
  chauvet_piger: 1,
  cfnai_ma3: -1,
  hamilton: 1,
  yield_curve_prob: 1,
  pce: 1,
  nfci: 1,
};

export type Drift = "toward" | "away" | "flat" | "unknown";

export interface Move {
  /** Change over ~3 months, in the series' unit. */
  delta: number | null;
  drift: Drift;
}

/** Points per month of each history: weekly NFCI has ~4.3. */
const STEPS_3M: Record<string, number> = { nfci: 13, hamilton: 1 };

export function move(id: string, history: Point[] | undefined, flatBelow = 0): Move {
  const steps = STEPS_3M[id] ?? 3;
  if (!history || history.length <= steps) return { delta: null, drift: "unknown" };
  const now = history[history.length - 1].value;
  const then = history[history.length - 1 - steps].value;
  const delta = now - then;
  const sign = BAD_DIRECTION[id] ?? 1;
  if (Math.abs(delta) <= flatBelow) return { delta, drift: "flat" };
  return { delta, drift: delta * sign > 0 ? "toward" : "away" };
}

export interface Card {
  key: "now" | "ahead" | "prices" | "money";
  question: string;
  answer: string;
  tone: Tone;
  /** The one number the answer stands on, with its line. */
  figure: string;
  /** Second line: what else sits behind the answer. */
  note: string;
  move: Move;
  /** What the move is in words, e.g. "+0.10pp in 3 months". */
  moveText: string;
  spark: Point[];
  /** What the spark draws. */
  sparkLabel: string;
  /** Spark reference line, in the spark's unit. */
  sparkLine: number | null;
  as_of: string;
  dots?: { label: string; on: boolean; progress: number }[];
}

const byId = (data: BriefInput) => {
  const m = new Map<string, BriefIndicator>();
  for (const g of data.groups) for (const i of g.indicators) m.set(i.id, i);
  return m;
};

const sgn = (v: number, dp: number, unit = "") => `${v > 0 ? "+" : ""}${v.toFixed(dp)}${unit}`;

function moveWords(m: Move, dp: number, unit: string): string {
  if (m.delta == null) return "";
  return `${sgn(m.delta, dp, unit)} in 3 months`;
}

export function ruleDistances(ids: Map<string, BriefIndicator>): RuleDistance[] {
  const out: RuleDistance[] = [];
  for (const [id, spec] of Object.entries(RULE_LINES)) {
    const ind = ids.get(id);
    if (!ind || ind.value == null) continue;
    const span = spec.line - spec.calm;
    const progress = Math.min(1, Math.max(0, (ind.value - spec.calm) / span));
    out.push({ id, label: ind.label, value: ind.value, line: spec.line, progress, on: !!ind.on });
  }
  return out;
}

function cardNow(ids: Map<string, BriefIndicator>): Card | null {
  const rules = ruleDistances(ids);
  if (!rules.length) return null;
  const on = rules.filter((r) => r.on).length;
  const nearest = [...rules].sort((a, b) => b.progress - a.progress)[0];
  const ind = ids.get(nearest.id) as BriefIndicator;
  const unit = ind.unit ?? "";
  const dp = nearest.id === "chauvet_piger" || nearest.id === "hamilton" ? 1 : 2;
  const m = move(nearest.id, ind.history, nearest.id === "sahm" ? 0.02 : 0);
  return {
    key: "now",
    question: "Has a recession started?",
    answer: on === 0 ? "No sign of one" : on >= 2 ? `${on} rules say yes` : "One rule says yes",
    tone: on === 0 ? (nearest.progress >= 0.6 ? "watch" : "good") : "bad",
    figure: `Nearest to its line: ${nearest.label} ${sgn(nearest.value, dp, unit)} (line ${RULE_LINES[nearest.id].text})`,
    note: `${on}/${rules.length} real-time rules on · ${Math.round(nearest.progress * 100)}% of the way to the line`,
    move: m,
    moveText: moveWords(m, dp, unit),
    spark: (ind.history ?? []).slice(-24),
    sparkLabel: `${nearest.label} · line ${RULE_LINES[nearest.id].text}`,
    sparkLine: RULE_LINES[nearest.id].line,
    as_of: ind.as_of ?? "",
    dots: rules.map((r) => ({ label: r.label, on: r.on, progress: r.progress })),
  };
}

function cardAhead(ids: Map<string, BriefIndicator>): Card | null {
  const curve = ids.get("yield_curve");
  const cli = ids.get("oecd_cli");
  if (!curve && !cli) return null;
  const p = curve?.probability_12m ?? null;
  const m = move("yield_curve_prob", curve?.probability_history, 1);
  const inverted = curve?.on === true;
  const cliBad = cli?.state === "SLOWDOWN" || cli?.state === "DOWNTURN";
  const tone: Tone =
    inverted || (p ?? 0) >= 30 ? "bad" : cliBad || (p ?? 0) >= 20 ? "watch" : "good";
  const answer =
    p == null
      ? (cli?.state ?? "NO DATA")
      : p >= 30
        ? "High risk"
        : p >= 20
          ? "Rising risk"
          : "Low risk";
  return {
    key: "ahead",
    question: "Is one coming within 12 months?",
    answer,
    tone,
    figure:
      p == null
        ? "yield curve —"
        : `Chance ${p.toFixed(0)}% · 10Y−3M ${curve?.value == null ? "—" : sgn(curve.value, 2, "pp")}`,
    note: `${inverted ? "Curve inverted" : "Curve not inverted"} · OECD CLI ${cli?.state ?? "—"}${cli?.detail ? ` (${cli.detail})` : ""}`,
    move: m,
    moveText: m.delta == null ? "" : `${sgn(m.delta, 0, "pt")} in 3 months`,
    spark: (curve?.probability_history ?? []).slice(-24),
    sparkLabel: "Chance, 24 months · line 30%",
    sparkLine: 30,
    as_of: curve?.as_of ?? cli?.as_of ?? "",
  };
}

function cardPrices(ids: Map<string, BriefIndicator>): Card | null {
  const pce = ids.get("pce");
  const policy = ids.get("policy_rate");
  if (!pce || pce.value == null) return null;
  const gap = pce.value - 2;
  const m = move("pce", pce.history, 0.05);
  const tone: Tone = gap >= 1 ? "bad" : gap > 0.3 ? "watch" : "good";
  const fed =
    policy?.value == null
      ? ""
      : policy.value > 0
        ? `Policy rate ${sgn(policy.value, 2, "pp")} above the FOMC's longer-run level`
        : `Policy rate not above the FOMC's longer-run level (${sgn(policy.value, 2, "pp")})`;
  return {
    key: "prices",
    question: "Is inflation at the Fed's goal?",
    answer: gap > 0.3 ? `Above by ${gap.toFixed(2)}pp` : gap < -0.3 ? "Below goal" : "Near goal",
    tone,
    figure: `PCE ${pce.value.toFixed(2)}% (goal 2%)${pce.detail?.includes("core") ? ` · ${pce.detail.split("· ")[1] ?? ""}` : ""}`,
    note: fed,
    move: m,
    moveText: moveWords(m, 2, "pp"),
    spark: (pce.history ?? []).slice(-24),
    sparkLabel: "PCE y/y, 24 months · line 2%",
    sparkLine: 2,
    as_of: pce.as_of ?? "",
  };
}

function cardMoney(ids: Map<string, BriefIndicator>): Card | null {
  const nfci = ids.get("nfci");
  if (!nfci || nfci.value == null) return null;
  const m = move("nfci", nfci.history, 0.02);
  return {
    key: "money",
    question: "Is money tight?",
    answer: nfci.value > 0 ? "Tighter than usual" : "Looser than usual",
    tone: nfci.value > 0 ? "bad" : m.drift === "toward" && nfci.value > -0.2 ? "watch" : "good",
    figure: `NFCI ${sgn(nfci.value, 2)} (0 = average, plus = tight)`,
    note: "Credit, money and capital markets in one figure (Chicago Fed)",
    move: m,
    moveText: moveWords(m, 2, ""),
    spark: (nfci.history ?? []).slice(-52),
    sparkLabel: "NFCI, 52 weeks · line 0",
    sparkLine: 0,
    as_of: nfci.as_of ?? "",
  };
}

export function cycleBrief(data: BriefInput): { cards: Card[]; summary: string } {
  const ids = byId(data);
  const cards = [cardNow(ids), cardAhead(ids), cardPrices(ids), cardMoney(ids)].filter(
    (c): c is Card => c != null
  );
  const summary = cards.map((c) => `${c.question} ${c.answer}`).join(" · ");
  return { cards, summary };
}
