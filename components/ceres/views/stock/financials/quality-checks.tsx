"use client";

/**
 * EARNINGS QUALITY — three published checks, each read by its own rule.
 *
 * Until 2026-12-29 they were mixed into one 0–100 "overall quality score" with weights of our
 * own and a coloured verdict. The weights had no source, so the score is gone; the backend still
 * sends it (the MCP reads it) and this page does not show it.
 */

import { useStockQuality } from "../../../hooks/useMarketQuality";
import { LedgerRow } from "../../portfolio/ui/Section";
import { Part, type TabProps } from "../pieces";

const PIOTROSKI: [string, string][] = [
  ["F1_ROA", "Profit above zero"],
  ["F2_CFO", "Operating cash flow above zero"],
  ["F3_dROA", "Return on assets rose"],
  ["F4_Accrual", "Cash flow above profit"],
  ["F5_Leverage", "Long-term debt ÷ assets fell"],
  ["F6_Liquidity", "Current ratio rose"],
  ["F7_Dilution", "No new shares issued"],
  ["F8_GrossMargin", "Gross margin rose"],
  ["F9_AssetTurn", "Sales ÷ assets rose"],
];

function Check({
  name,
  figure,
  reads,
  source,
  children,
}: {
  name: string;
  figure: string;
  reads: string;
  source: string;
  children?: React.ReactNode;
}) {
  return (
    <div>
      <p className="text-[9px] font-bold tracking-widest text-bb-text-sec">{name}</p>
      <p className="py-1 text-[18px] font-bold">{figure}</p>
      <p className="text-[11px] leading-relaxed">{reads}</p>
      {children}
      <p className="pt-2 text-[9px] text-bb-text-sec">{source}</p>
    </div>
  );
}

export function QualityChecks({ symbol, colors }: TabProps) {
  const query = useStockQuality(symbol);
  return (
    <Part
      what="The checks"
      query={query}
      empty={{ when: () => false, say: `No statements to check for ${symbol}.` }}
    >
      {({ accrual, beneish, piotroski, as_of }) => {
        const known = PIOTROSKI.filter(([key]) => piotroski.signals[key] != null).length;
        // The formula adds the inputs up: one that is missing counts as zero and one below zero
        // (an asset split that does not add up) swings it, so the sum is shown only when whole.
        const unusable = Object.entries(beneish.variables).filter(
          ([name, v]) => v == null || (name !== "tata" && v <= 0)
        ).length;
        const m = unusable > 0 ? null : beneish.m_score;
        return (
          <>
            <div className="grid grid-cols-1 gap-x-12 gap-y-7 md:grid-cols-3">
              <Check
                name="SLOAN ACCRUALS"
                figure={accrual.ratio == null ? "—" : `${accrual.ratio.toFixed(1)}%`}
                reads="The part of profit that has not arrived as cash, against total assets. Near zero, profit and cash agree; above +10%, profit rests on estimates; below −10%, cash runs ahead of profit."
                source="Sloan (1996)"
              />
              <Check
                name="PIOTROSKI"
                figure={`${piotroski.f_score} of ${known || 9} passed`}
                reads="Nine yes-or-no questions on the last two years."
                source="Piotroski (2000), written for cheap stocks: a young company that invests fails several."
              >
                <div className="pt-1">
                  {PIOTROSKI.map(([key, label]) => {
                    const answer = piotroski.signals[key];
                    return (
                      <LedgerRow
                        key={key}
                        colors={colors}
                        label={label}
                        value={
                          <span
                            className={
                              answer == null
                                ? "text-bb-text-sec"
                                : answer
                                  ? "text-bb-up-soft"
                                  : "text-bb-down-soft"
                            }
                          >
                            {answer == null ? "not known" : answer ? "yes" : "no"}
                          </span>
                        }
                      />
                    );
                  })}
                </div>
              </Check>
              <Check
                name="BENEISH M-SCORE"
                figure={m == null ? "—" : m.toFixed(2)}
                reads={
                  m == null
                    ? `Not worked out: ${unusable} of its eight inputs cannot be read from the statements. A bank, for one, has no gross margin.`
                    : `${m > -1.78 ? "Above" : "Below"} the study's line of −1.78. Above it, the accounts move the way they did at companies later found to have altered them. Fast growth alone does that too, so it is a reason to read the notes, not a finding.`
                }
                source="Beneish (1999), eight ratios of two years"
              />
            </div>
            <p className="pt-5 text-[9px] text-bb-text-sec">
              Annual statements from Yahoo · read {as_of.slice(0, 10)}
            </p>
          </>
        );
      }}
    </Part>
  );
}
